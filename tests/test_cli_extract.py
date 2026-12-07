"""The ``extract`` command reports per-document failures and exits non-zero on them.

``extract()`` never raises for a broken report; it parks the failure in the
frame's ``attrs``. The CLI is the last place that can turn that into something
a shell script notices, so it must, the same way ``fetch`` does.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

import pandas as pd
import pytest

from esrsdata import cli
from esrsdata.corpus import Document, documents_frame

REPORT = b"<html><body><p>Gross Scope 1 GHG emissions: 12 tCO2e</p></body></html>"


def _manifest(
    tmp_path: Path, document_builder: Callable[..., Document], *, with_missing: bool
) -> Path:
    report = tmp_path / "report.xhtml"
    report.write_bytes(REPORT)
    digest = hashlib.sha256(REPORT).hexdigest()
    documents = [document_builder(sha256=digest, path=report)]
    if with_missing:
        documents.append(
            document_builder(
                filing_id="example:2",
                entity_identifier=None,
                entity_name=None,
                country=None,
                source_url="https://example.invalid/missing.xhtml",
                sha256="b" * 64,
                verified=False,
                path=tmp_path / "missing.xhtml",
            )
        )
    manifest = tmp_path / "documents.parquet"
    documents_frame(documents).to_parquet(manifest, index=False)
    return manifest


def test_extract_reports_progress_and_writes_facts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], document_builder: Callable[..., Document]
) -> None:
    manifest = _manifest(tmp_path, document_builder, with_missing=False)
    out = tmp_path / "facts.parquet"
    rc = cli.main(["extract", "-i", str(manifest), "-o", str(out)])
    assert rc == 0
    facts = pd.read_parquet(out)
    assert facts.loc[0, "value"] == 12
    err = capsys.readouterr().err
    assert "extracted 1 / 1" in err
    assert "1 facts extracted, 0 failures" in err


def test_extract_surfaces_failures_and_exits_non_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], document_builder: Callable[..., Document]
) -> None:
    manifest = _manifest(tmp_path, document_builder, with_missing=True)
    out = tmp_path / "facts.csv"
    rc = cli.main(["extract", "-i", str(manifest), "-q", "-o", str(out)])
    assert rc == 1
    # The good document's facts are still written; the failure is not hidden.
    assert len(pd.read_csv(out)) == 1
    err = capsys.readouterr().err
    assert "1 facts extracted, 1 failures" in err
    assert "FAILED https://example.invalid/missing.xhtml" in err


def test_extract_rejects_non_positive_limit(
    tmp_path: Path, document_builder: Callable[..., Document]
) -> None:
    manifest = _manifest(tmp_path, document_builder, with_missing=False)
    with pytest.raises(SystemExit):
        cli.main(["extract", "-i", str(manifest), "--limit", "0"])
