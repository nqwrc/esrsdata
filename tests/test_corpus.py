"""Tests for the content-addressed store and the fetch targeting rule.

The theme running through these is that integrity checking must never switch
itself off quietly. A corpus that silently stopped verifying looks exactly like
one that verified everything, and the difference only surfaces when someone
challenges a published number.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import httpx
import pandas as pd
import pytest

from esrsdata.corpus.fetch import _target
from esrsdata.corpus.package import ReportNotFoundError, is_archive, open_package
from esrsdata.corpus.store import CorpusStore, IntegrityError

PAYLOAD = b"<html><body>a report</body></html>"
DIGEST = hashlib.sha256(PAYLOAD).hexdigest()


def client_serving(payload: bytes = PAYLOAD) -> httpx.Client:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=payload)

    return httpx.Client(transport=httpx.MockTransport(handler))


class TestStore:
    def test_stores_under_its_own_digest(self, tmp_path: Path) -> None:
        store = CorpusStore(tmp_path)
        with client_serving() as client:
            blob = store.fetch(client, "https://example.invalid/r.xhtml", expected_sha256=DIGEST)
        assert blob.sha256 == DIGEST
        assert blob.verified
        assert blob.path.read_bytes() == PAYLOAD
        assert DIGEST in str(blob.path)

    def test_rejects_a_mismatched_digest_and_keeps_nothing(self, tmp_path: Path) -> None:
        store = CorpusStore(tmp_path)
        wrong = "0" * 64
        with client_serving() as client, pytest.raises(IntegrityError):
            store.fetch(client, "https://example.invalid/r.xhtml", expected_sha256=wrong)
        # A rejected download must not be left behind as a partial file.
        assert list(store.blobs.rglob("*.part")) == []

    def test_unverified_when_no_digest_is_supplied(self, tmp_path: Path) -> None:
        store = CorpusStore(tmp_path)
        with client_serving() as client:
            blob = store.fetch(client, "https://example.invalid/r.xhtml")
        assert blob.sha256 == DIGEST
        assert not blob.verified

    def test_cache_hit_counts_as_verified(self, tmp_path: Path) -> None:
        """A blob found by its expected digest is verified by construction.

        The store only ever writes a file under a digest it computed from the
        bytes, so the path is a claim about the content. Reporting a cache hit
        as unverified would make every re-run of a corpus look unverifiable.
        """
        store = CorpusStore(tmp_path)
        with client_serving() as client:
            store.fetch(client, "https://example.invalid/r.xhtml")  # no digest: unverified

        def refuse(_request: httpx.Request) -> httpx.Response:
            raise AssertionError("cache hit must not touch the network")

        with httpx.Client(transport=httpx.MockTransport(refuse)) as offline:
            blob = store.fetch(offline, "https://example.invalid/r.xhtml", expected_sha256=DIGEST)
        assert blob.verified

    def test_rehash_detects_a_corrupted_cache(self, tmp_path: Path) -> None:
        store = CorpusStore(tmp_path)
        with client_serving() as client:
            blob = store.fetch(client, "https://example.invalid/r.xhtml", expected_sha256=DIGEST)
        blob.path.write_bytes(b"tampered")

        with client_serving() as client, pytest.raises(IntegrityError, match="drifted"):
            store.fetch(
                client,
                "https://example.invalid/r.xhtml",
                expected_sha256=DIGEST,
                rehash_cached=True,
            )

    def test_records_provenance_alongside_the_blob(self, tmp_path: Path) -> None:
        store = CorpusStore(tmp_path)
        url = "https://example.invalid/deep/path/r.xhtml"
        with client_serving() as client:
            blob = store.fetch(client, url, expected_sha256=DIGEST)
        assert blob.source_url == url
        # The hash alone cannot say where the bytes came from, so the sidecar must.
        assert store.get(DIGEST) is not None
        assert store.get(DIGEST).source_url == url  # type: ignore[union-attr]


class TestFetchTarget:
    """The digest covers the package when there is one, the report otherwise."""

    def test_prefers_the_package_and_its_digest(self) -> None:
        row = pd.Series(
            {
                "package_url": "https://example.invalid/f.zip",
                "report_url": "https://example.invalid/f.xhtml",
                "sha256_reported": DIGEST,
            }
        )
        assert _target(row) == ("https://example.invalid/f.zip", DIGEST, "esef_package")

    def test_falls_back_to_the_report_with_its_digest(self) -> None:
        row = pd.Series(
            {
                "package_url": None,
                "report_url": "https://example.invalid/f.html",
                "sha256_reported": DIGEST,
            }
        )
        assert _target(row) == ("https://example.invalid/f.html", DIGEST, "esef_report")

    def test_missing_coverage_column_does_not_disable_verification(self) -> None:
        """An index harvested before ``sha256_covers`` existed must still verify.

        This is the regression: reading coverage from the column instead of
        re-deriving it meant an older index silently downloaded 25 documents
        and checked none of them, while reporting success.
        """
        row = pd.Series(
            {
                "package_url": "https://example.invalid/f.zip",
                "report_url": "https://example.invalid/f.xhtml",
                "sha256_reported": DIGEST,
                # note: no sha256_covers key at all
            }
        )
        _url, expected, _kind = _target(row)
        assert expected == DIGEST

    def test_no_digest_means_no_verification_claim(self) -> None:
        row = pd.Series({"package_url": "https://example.invalid/f.zip", "sha256_reported": None})
        assert _target(row)[1] is None

    def test_filing_with_neither_url(self) -> None:
        assert _target(pd.Series({"package_url": None, "report_url": None})) == (
            None,
            None,
            "unknown",
        )


class TestPackage:
    def test_recognises_archive_suffixes(self) -> None:
        assert is_archive("x.zip")
        assert is_archive("x.xbri")  # newer Inline XBRL Report Packages
        assert not is_archive("x.xhtml")

    def test_prefers_reports_directory_and_skips_the_viewer(self, tmp_path: Path) -> None:
        import zipfile

        archive = tmp_path / "filing.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            # The viewer is larger than the report on purpose: picking by size
            # alone would choose the empty JavaScript shell.
            zf.writestr("pkg/reports/ixbrlviewer.html", b"x" * 5000)
            zf.writestr("pkg/reports/report.xhtml", b"y" * 1000)
            zf.writestr("pkg/META-INF/taxonomyPackage.xml", b"<taxonomyPackage/>")

        located = open_package(archive)
        assert located.member == "pkg/reports/report.xhtml"
        assert located.located_by == "reports/ directory"
        assert located.read_report() == b"y" * 1000

    def test_raises_rather_than_guessing_when_there_is_no_report(self, tmp_path: Path) -> None:
        import zipfile

        archive = tmp_path / "empty.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("pkg/META-INF/taxonomyPackage.xml", b"<taxonomyPackage/>")

        with pytest.raises(ReportNotFoundError):
            open_package(archive)
