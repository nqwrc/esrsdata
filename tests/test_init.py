from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import pandas as pd
import pytest

import esrsdata
from esrsdata.corpus.fetch import Document, FetchFailure
from esrsdata.sources import SOURCES, RegisteredSource


class _FakeAdapter:
    # name and licence are part of the SourceAdapter protocol, not decoration: a
    # stand-in missing them is not the thing it stands in for, and mypy said so
    # once the tests entered the gate.
    name = "fake"
    licence = "test"

    def __init__(self, frame: pd.DataFrame) -> None:
        self._frame = frame

    def index(
        self,
        *,
        country: str | list[str] | None = None,
        limit: int | None = None,
        progress: Callable[[int, int], None] | None = None,
        cancel: Callable[[], bool] | None = None,
    ) -> pd.DataFrame:
        frame = self._frame.copy()
        if country is not None:
            countries = [country] if isinstance(country, str) else country
            frame = frame[frame["country"].isin(countries)]
        if limit is not None:
            frame = frame.head(limit)
        return frame


@pytest.fixture
def fake_source(monkeypatch: pytest.MonkeyPatch) -> pd.DataFrame:
    frame = pd.DataFrame(
        {
            "entity_identifier": [
                "529900M2F7D5795HEM97",
                "529900M2F7D5795HEM97",
                "984500E52DF5AC1A0616",
                "984500E52DF5AC1A0616",
            ],
            "entity_name": ["Acme Plc", "Acme Plc", "Beta (Holdings) AG", "Beta (Holdings) AG"],
            "country": ["GB", "GB", "CH", "CH"],
            "fiscal_year": [2024, 2023, 2024, 2023],
        }
    )
    monkeypatch.setitem(
        SOURCES,
        "fake",
        RegisteredSource("fake", "test", lambda **kwargs: _FakeAdapter(frame)),
    )
    return frame


# --- search tests ---


def test_search_limit_validation() -> None:
    with pytest.raises(ValueError, match="limit must be positive"):
        esrsdata.search(limit=0)
    with pytest.raises(ValueError, match="limit must be positive"):
        esrsdata.search(limit=-1)


def test_search_fiscal_year_validation() -> None:
    with pytest.raises(ValueError, match="not a valid fiscal year"):
        esrsdata.search(fiscal_year=1899)
    with pytest.raises(ValueError, match="not a valid fiscal year"):
        esrsdata.search(fiscal_year=2201)
    with pytest.raises(ValueError, match="not a valid fiscal year"):
        esrsdata.search(fiscal_year=[2024, 1899])


def test_search_country_validation() -> None:
    with pytest.raises(ValueError, match="not a valid ISO 3166-1 alpha-2"):
        esrsdata.search(country="USA")
    with pytest.raises(ValueError, match="not a valid ISO 3166-1 alpha-2"):
        esrsdata.search(country="U")
    with pytest.raises(ValueError, match="not a valid ISO 3166-1 alpha-2"):
        esrsdata.search(country="12")
    with pytest.raises(ValueError, match="not a valid ISO 3166-1 alpha-2"):
        esrsdata.search(country=["GB", "USA"])


def test_search_lei_validation() -> None:
    with pytest.raises(ValueError, match="not a valid LEI"):
        esrsdata.search(lei="INVALID_LEI")
    with pytest.raises(ValueError, match="not a valid LEI"):
        esrsdata.search(lei=["529900M2F7D5795HEM97", "INVALID_LEI"])


def test_search_source_validation() -> None:
    with pytest.raises(ValueError, match="unknown source 'unknown'"):
        esrsdata.search(source="unknown")


def test_search_filtering(fake_source: pd.DataFrame) -> None:
    # Test valid scalar arguments
    res = esrsdata.search(source="fake", country="GB", fiscal_year=2024, lei="529900M2F7D5795HEM97")
    assert len(res) == 1
    assert res.iloc[0]["entity_name"] == "Acme Plc"

    # Test lists and limit
    res2 = esrsdata.search(
        source="fake",
        fiscal_year=[2023, 2024],
        lei=["529900M2F7D5795HEM97", "984500E52DF5AC1A0616"],
        limit=3,
    )
    assert len(res2) == 3

    # Test entity_name filter
    res3 = esrsdata.search(source="fake", entity_name="Acme")
    assert len(res3) == 2


# --- fetch tests ---


def test_fetch_max_workers_validation() -> None:
    df = pd.DataFrame({"source": ["fake"], "url": ["http://example.com"]})
    with pytest.raises(ValueError, match="max_workers must be positive"):
        esrsdata.fetch(df, max_workers=0)
    with pytest.raises(ValueError, match="max_workers must be positive"):
        esrsdata.fetch(df, max_workers=-5)


def test_fetch_calls_underlying(monkeypatch: pytest.MonkeyPatch) -> None:
    df = pd.DataFrame({"source": ["fake"], "url": ["http://example.com"]})

    # The parameter names are the contract: esrsdata.fetch passes cache_dir,
    # max_workers, progress and cancel by keyword, so a rename in src must break
    # here rather than be swallowed by a **kwargs stand-in.
    def fake_fetch_documents(
        filings: pd.DataFrame,
        cache_dir: str | Path | None,
        max_workers: int,
        progress: Callable[[int, int], None] | None,
        cancel: Callable[[], bool] | None = None,
    ) -> tuple[list[Document], list[FetchFailure]]:
        return ([], [])

    monkeypatch.setattr(esrsdata, "fetch_documents", fake_fetch_documents)
    docs, failures = esrsdata.fetch(df, cache_dir="/tmp", max_workers=2)
    assert docs == []
    assert failures == []


# --- extract tests ---


def test_extract_min_confidence_validation() -> None:
    docs: list[Document] = []
    with pytest.raises(ValueError, match=r"min_confidence must be between 0\.0 and 1\.0"):
        esrsdata.extract(docs, min_confidence=-0.1)
    with pytest.raises(ValueError, match=r"min_confidence must be between 0\.0 and 1\.0"):
        esrsdata.extract(docs, min_confidence=1.1)


def test_extract_backend_validation() -> None:
    docs: list[Document] = []
    with pytest.raises(ValueError, match="only the deterministic 'rules' backend is implemented"):
        esrsdata.extract(docs, backend="llm")


def test_extract_model_validation() -> None:
    docs: list[Document] = []
    with pytest.raises(ValueError, match="model is only valid for an LLM backend"):
        esrsdata.extract(docs, model="gpt-4")


def test_extract_calls_underlying(monkeypatch: pytest.MonkeyPatch) -> None:
    docs: list[Document] = []

    class FakeResult:
        def frame(self) -> pd.DataFrame:
            return pd.DataFrame({"a": [1]})

    def fake_extract_documents(
        documents: Sequence[Document],
        indicators: Sequence[str],
        vocab_version: str,
        min_confidence: float,
        progress: Callable[[int, int], None] | None,
        cancel: Callable[[], bool] | None = None,
    ) -> FakeResult:
        return FakeResult()

    monkeypatch.setattr(esrsdata, "extract_documents", fake_extract_documents)
    res = esrsdata.extract(docs)
    assert len(res) == 1
    assert res.iloc[0]["a"] == 1


@pytest.mark.parametrize(
    "env_var, arg_workers, cli_args, expected",
    [
        (None, None, [], 4),
        ("2", None, [], 2),
        ("9", None, [], 4),
        (None, None, ["--workers", "32"], 4),
        (None, 32, [], 4),
    ],
)
def test_max_workers_resolution(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    env_var: str | None,
    arg_workers: int | None,
    cli_args: list[str],
    expected: int,
) -> None:
    if env_var is not None:
        monkeypatch.setenv("ESRSDATA_MAX_WORKERS", env_var)
    else:
        monkeypatch.delenv("ESRSDATA_MAX_WORKERS", raising=False)

    captured_workers = None

    def mock_fetch_documents(
        *args: object, max_workers: int, **kwargs: object
    ) -> tuple[list[Document], list[FetchFailure]]:
        nonlocal captured_workers
        captured_workers = max_workers
        return ([], [])

    monkeypatch.setattr(esrsdata, "fetch_documents", mock_fetch_documents)

    df = pd.DataFrame(
        [{"filing_id": "test", "package_url": "http://test", "sha256_reported": "hash"}]
    )

    if cli_args:
        from esrsdata.cli import main

        index_path = tmp_path / "index.parquet"
        df.to_parquet(index_path)
        main(["fetch", "-i", str(index_path), *cli_args])
    else:
        esrsdata.fetch(df, max_workers=arg_workers, cache_dir=str(tmp_path))

    assert captured_workers == expected
