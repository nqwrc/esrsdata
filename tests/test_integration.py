"""Integration test for the most critical user flow.

The core pipeline of esrsdata is:
1. `search` a registry for available filings to build an index.
2. `fetch` documents for the filings listed in the index.
3. `extract` ESRS metrics from the downloaded documents.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

import httpx
import pandas as pd
import pytest

from esrsdata import cli
from esrsdata.sources import SOURCES, RegisteredSource
from esrsdata.sources.base import INDEX_SCHEMA

REPORT_CONTENT = b"<html><body><p>Gross Scope 1 GHG emissions: 12 tCO2e</p></body></html>"
REPORT_SHA256 = hashlib.sha256(REPORT_CONTENT).hexdigest()


class MockRegistryAdapter:
    # See _FakeAdapter in test_init.py: name and licence belong to the
    # SourceAdapter protocol this class stands in for.
    name = "mock"
    licence = "test"

    def index(
        self,
        *,
        country: str | list[str] | None = None,
        limit: int | None = None,
        progress: Callable[[int, int], None] | None = None,
        cancel: Callable[[], bool] | None = None,
    ) -> pd.DataFrame:
        row = {
            "filing_id": "mock:1",
            "source": "mock",
            "source_filing_key": "123",
            "entity_identifier": "529900T8BM49AURSDO55",
            "entity_id_scheme": "lei",
            "entity_name": "Integration Test SE",
            "country": "NL",
            "fiscal_period_end": pd.Timestamp("2024-12-31").date(),
            "fiscal_year": 2024,
            "period_source": "package",
            "period_end_reported": None,
            "period_end_package": None,
            "period_end_report": None,
            "period_dates_agree": True,
            "report_url": "https://registry.invalid/report.xhtml",
            "package_url": None,
            "json_url": None,
            "viewer_url": None,
            "sha256_reported": REPORT_SHA256,
            "sha256_covers": "report",
            "package_suffix": None,
            "error_count": 0,
            "warning_count": 0,
            "inconsistency_count": 0,
            "date_added": pd.Timestamp("2024-01-01T00:00:00"),
            "harvested_at": pd.Timestamp("2024-01-01T00:00:00", tz="UTC"),
        }

        # Build DataFrame with proper schema
        frame = pd.DataFrame([row])
        for name, dtype in INDEX_SCHEMA.items():
            if name not in frame.columns:
                frame[name] = pd.Series([None] * len(frame), dtype=dtype)
            else:
                frame[name] = frame[name].astype(dtype)
        return frame[list(INDEX_SCHEMA)]


@pytest.fixture
def mock_pipeline_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mock the registry source and the network fetches."""
    monkeypatch.setitem(
        SOURCES, "mock", RegisteredSource("mock", "test", lambda **kw: MockRegistryAdapter())
    )

    real_client = httpx.Client

    def serve(req: httpx.Request) -> httpx.Response:
        if str(req.url) == "https://registry.invalid/report.xhtml":
            return httpx.Response(200, content=REPORT_CONTENT)
        return httpx.Response(404, content=b"Not found")

    def mock_client(**_kwargs: object) -> httpx.Client:
        return real_client(transport=httpx.MockTransport(serve))

    # fetch_documents constructs its own httpx.Client, so the substitution has to
    # happen on the module every caller shares. monkeypatch undoes it.
    monkeypatch.setattr(httpx, "Client", mock_client)


def test_core_pipeline_search_fetch_extract(mock_pipeline_env: None, tmp_path: Path) -> None:
    index_path = tmp_path / "index.parquet"
    documents_path = tmp_path / "documents.parquet"
    facts_path = tmp_path / "facts.parquet"
    cache_dir = tmp_path / "cache"

    # Step 1: Search
    rc_search = cli.main(["search", "--source", "mock", "-o", str(index_path), "-q"])
    assert rc_search == 0
    assert index_path.exists()

    index_df = pd.read_parquet(index_path)
    assert len(index_df) == 1
    assert index_df.iloc[0]["filing_id"] == "mock:1"

    # Step 2: Fetch
    rc_fetch = cli.main(
        [
            "fetch",
            "-i",
            str(index_path),
            "-o",
            str(documents_path),
            "--cache-dir",
            str(cache_dir),
            "-q",
        ]
    )
    assert rc_fetch == 0
    assert documents_path.exists()

    docs_df = pd.read_parquet(documents_path)
    assert len(docs_df) == 1
    assert bool(docs_df.iloc[0]["verified"]) is True
    assert docs_df.iloc[0]["kind"] == "esef_report"

    # Step 3: Extract
    rc_extract = cli.main(["extract", "-i", str(documents_path), "-o", str(facts_path), "-q"])
    assert rc_extract == 0
    assert facts_path.exists()

    facts_df = pd.read_parquet(facts_path)
    assert not facts_df.empty

    # The report contains "Gross Scope 1 GHG emissions: 12 tCO2e"
    assert 12.0 in facts_df["value"].values

    row = facts_df[facts_df["value"] == 12.0].iloc[0]
    assert row["unit"] == "t_CO2e"
