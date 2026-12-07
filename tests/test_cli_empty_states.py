"""Empty result sets still honour ``--output``: a header-only file, not no file."""

from __future__ import annotations

import typing
from pathlib import Path

import pandas as pd
import pytest

import esrsdata.sources
from esrsdata import cli
from esrsdata.corpus import documents_frame
from esrsdata.sources import SOURCES, RegisteredSource
from esrsdata.sources.base import INDEX_SCHEMA


class _EmptyAdapter(esrsdata.sources.SourceAdapter):
    name: str = "test"
    licence: str = "test"

    def index(
        self,
        *,
        country: str | list[str] | None = None,
        limit: int | None = None,
        progress: typing.Callable[[int, int], None] | None = None,
        cancel: typing.Callable[[], bool] | None = None,
    ) -> pd.DataFrame:
        return pd.DataFrame(
            {name: pd.Series([], dtype=dtype) for name, dtype in INDEX_SCHEMA.items()}
        )


@pytest.fixture
def empty_source(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(
        SOURCES, "empty", RegisteredSource("empty", "test", lambda **_kw: _EmptyAdapter())
    )


@pytest.mark.parametrize("suffix", [".csv", ".parquet"])
def test_search_empty_result_still_writes_output(
    empty_source: None, tmp_path: Path, capsys: pytest.CaptureFixture[str], suffix: str
) -> None:
    out = tmp_path / f"index{suffix}"
    rc = cli.main(["search", "--source", "empty", "-q", "-o", str(out)])
    assert rc == 0
    assert out.exists()
    frame = pd.read_csv(out) if suffix == ".csv" else pd.read_parquet(out)
    assert frame.empty
    assert list(frame.columns) == list(INDEX_SCHEMA)
    captured = capsys.readouterr()
    assert "No filings found" in captured.err
    assert captured.out == ""


def test_search_empty_result_prints_nothing_on_stdout(
    empty_source: None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["search", "--source", "empty", "-q"]) == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "No filings found" in captured.err


def test_fetch_empty_index_still_writes_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    index = tmp_path / "index.parquet"
    _EmptyAdapter().index().to_parquet(index, index=False)
    import esrsdata.corpus.fetch

    monkeypatch.setattr(esrsdata.corpus.fetch, "fetch_documents", lambda filings, **kw: ([], []))
    out = tmp_path / "documents.csv"
    rc = cli.main(["fetch", "-i", str(index), "-q", "-o", str(out)])
    assert rc == 0
    assert out.exists()
    frame = pd.read_csv(out)
    assert frame.empty
    assert "filing_id" in frame.columns
    assert "No documents fetched" in capsys.readouterr().err


def test_documents_frame_empty_keeps_columns() -> None:
    frame = documents_frame([])
    assert frame.empty
    assert "sha256" in frame.columns
