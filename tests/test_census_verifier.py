"""Offline integrity checks for the census verifier."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd
import pytest
from scripts import verify_census as verifier

#: The built release lives in ``dist/``, which is not tracked: the ZIP and its
#: manifest are reproducible from `scripts/build_census_release.py` rather than
#: shipped, and the published copies are on Zenodo. So an exported tree has no
#: artifacts for the manifest test to check, and it is skipped there instead of
#: failing. Here, where the release is built, it runs.
RELEASE_BUILT = verifier.DEFAULT_MANIFEST.exists() and verifier.DEFAULT_ARCHIVE.exists()


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_release_manifest_validates_exact_membership_and_hashes(
    tmp_path: Path,
) -> None:
    names = (
        "CENSUS.md",
        "census.csv",
        "filings_snapshot.csv",
        "missing_json_scan.csv",
        "conversion_control.json",
        "release.zip",
    )
    artifacts: dict[str, Path] = {}
    manifest_lines: list[str] = []
    for index, name in enumerate(names):
        artifact = tmp_path / name
        payload = f"artifact-{index}".encode()
        artifact.write_bytes(payload)
        artifacts[name] = artifact
        manifest_lines.append(f"{_digest(payload)}  {name}\n")

    manifest = tmp_path / "SHA256SUMS.txt"
    manifest.write_bytes("".join(manifest_lines).encode("ascii"))
    valid, errors = verifier.validate_release_manifest(manifest, artifacts)

    assert valid is True
    assert errors == []

    artifacts["census.csv"].write_bytes(b"tampered")
    valid, errors = verifier.validate_release_manifest(manifest, artifacts)

    assert valid is False
    assert any("hash mismatch for census.csv" in error for error in errors)


def test_manifest_parser_rejects_crlf(tmp_path: Path) -> None:
    manifest = tmp_path / "SHA256SUMS.txt"
    manifest.write_bytes(f"{'0' * 64}  artifact.csv\r\n".encode("ascii"))

    valid, errors = verifier.validate_release_manifest(
        manifest,
        {f"artifact-{index}.csv": tmp_path / f"artifact-{index}.csv" for index in range(6)},
    )

    assert valid is False
    assert "manifest must use LF, not CRLF" in errors


@pytest.mark.skipif(
    not RELEASE_BUILT,
    reason="dist/ is untracked; build the release first with build_census_release.py",
)
def test_current_release_manifest_matches_all_six_artifacts() -> None:
    artifacts = {
        "CENSUS.md": Path("CENSUS.md"),
        "census.csv": Path("research/census/census.csv"),
        "filings_snapshot.csv": Path("research/census/filings_snapshot.csv"),
        "missing_json_scan.csv": Path("research/census/missing_json_scan.csv"),
        "conversion_control.json": Path("research/census/conversion_control.json"),
        verifier.DEFAULT_ARCHIVE.name: verifier.DEFAULT_ARCHIVE,
    }

    valid, errors = verifier.validate_release_manifest(
        verifier.DEFAULT_MANIFEST,
        artifacts,
    )

    assert valid is True, errors


def test_package_hashes_match_fetched_bytes_and_snapshot_independently() -> None:
    missing_scan = pd.DataFrame(
        {
            "filing_id": ["a", "b", "c"],
            "expected_sha256": ["a" * 64, "b" * 64, "d" * 64],
            "fetched_sha256": ["a" * 64, "b" * 64, "e" * 64],
        }
    )
    snapshot = pd.DataFrame(
        {
            "id": ["a", "b", "c"],
            "sha256_reported": ["a" * 64, "c" * 64, "d" * 64],
        }
    )

    registry_matches, fetched_matches = verifier.package_hash_matches(
        missing_scan,
        snapshot,
    )

    assert registry_matches.tolist() == [True, False, True]
    assert fetched_matches.tolist() == [True, True, False]
