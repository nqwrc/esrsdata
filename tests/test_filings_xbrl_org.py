"""Tests for the filings.xbrl.org adapter.

Everything that matters here is pure record shaping, so it is tested offline
against payloads copied verbatim from the live API. The one network test is
marked and is about the API's contract, not ours: run it with
``pytest -m network`` when you want to know whether the registry changed.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest

from esrsdata.sources.filings_xbrl_org import BASE_URL, FilingsXbrlOrg

HARVESTED_AT = datetime(2026, 7, 28, 12, 0, tzinfo=UTC)


def build_filing(
    filing_id: str = "12345",
    country: str = "IT",
    period_end: str = "2023-01-31",
    entity_id: str = "1",
    entity_identifier: str = "8156001A772766DCAA71",
    has_package: bool = True,
    package_url: str | None = None,
    report_url: str | None = None,
    sha256: str | None = "6b6b1fd281dda0b8baf1d7524488daa5bbd5b76d5778734f41252bcef829e0ce",
    date_added: str = "2023-05-16 14:46:33.125873",
    fxo_id: str | None = None,
    viewer_url: str | None = None,
    json_url: str | None = None,
    warning_count: int = 18,
) -> dict[str, Any]:
    if fxo_id is None:
        fxo_id = f"{entity_identifier}-{period_end}-ESEF-{country}-0"
    if viewer_url is None:
        viewer_url = f"/{entity_identifier}/{period_end}/ESEF/{country}/0/{entity_identifier}-{period_end}-{country}/reports/ixbrlviewer.html"
    if json_url is None:
        json_url = f"/{entity_identifier}/{period_end}/ESEF/{country}/0/{entity_identifier}-{period_end}-{country}.json"

    if package_url is None and has_package:
        package_url = f"/{entity_identifier}/{period_end}/ESEF/{country}/0/{entity_identifier}-{period_end}-{country}.zip"
    if report_url is None:
        report_url = f"/{entity_identifier}/{period_end}/ESEF/{country}/0/{entity_identifier}-{period_end}-{country}/reports/{entity_identifier}-{period_end}-{country}.xhtml"

    return {
        "id": filing_id,
        "attributes": {
            "processed": "2023-05-17 13:10:23.889862",
            "viewer_url": viewer_url,
            "report_url": report_url,
            "date_added": date_added,
            "period_end": period_end,
            "error_count": 0,
            "country": country,
            "fxo_id": fxo_id,
            "warning_count": warning_count,
            "json_url": json_url,
            "sha256": sha256,
            "package_url": package_url,
            "inconsistency_count": 0,
        },
        "relationships": {"entity": {"data": {"type": "entity", "id": entity_id}}},
    }


def build_entity(name: str = "OVS SPA", identifier: str = "8156001A772766DCAA71") -> dict[str, Any]:
    return {"name": name, "identifier": identifier}


def row(
    record: dict[str, Any], entities: dict[str, dict[str, Any]] | None = None
) -> dict[str, object]:
    if entities is None:
        entities = {
            "1": build_entity(),
            "2": build_entity(name='ТОВ "Добробуд - Інвест"', identifier="32033791"),
        }
    return FilingsXbrlOrg._row(record, entities, HARVESTED_AT)


def build_ukrainian_filing(period_end: str = "2020-12-31") -> dict[str, Any]:
    return build_filing(
        filing_id="9986",
        country="UA",
        period_end=period_end,
        entity_id="2",
        entity_identifier="EDRPOU-32033791",
        has_package=False,
        sha256="efd83933387621614d796dc9d7da2512a87ff6338c94c2105614f3cf1d9c1a9f",
        fxo_id="EDRPOU-32033791-2020-12-31-UAIFRS-UA-0",
        viewer_url="/EDRPOU-32033791/2020-12-31/UAIFRS/UA/0/ixbrlviewer.html",
        report_url="/EDRPOU-32033791/2020-12-31/UAIFRS/UA/0/32033791-2020-12-31.html",
        json_url="/EDRPOU-32033791/2020-12-31/UAIFRS/UA/0/32033791-2020-12-31.json",
        date_added="2023-11-09 18:26:01.957777",
        warning_count=0,
    )


class TestRowShaping:
    def test_urls_become_absolute(self) -> None:
        shaped = row(build_filing())
        assert shaped["package_url"] == (
            f"{BASE_URL}/8156001A772766DCAA71/2023-01-31/ESEF/IT/0/"
            "8156001A772766DCAA71-2023-01-31-IT.zip"
        )
        assert str(shaped["report_url"]).startswith(f"{BASE_URL}/")

    def test_filing_id_is_namespaced(self) -> None:
        assert row(build_filing())["filing_id"] == "filings.xbrl.org:12345"

    def test_entity_is_joined_and_classified(self) -> None:
        assert row(build_filing())["entity_id_scheme"] == "lei"
        assert row(build_ukrainian_filing())["entity_id_scheme"] == "other"
        assert row(build_ukrainian_filing())["entity_name"] == 'ТОВ "Добробуд - Інвест"'

    def test_missing_package_is_tolerated(self) -> None:
        shaped = row(build_ukrainian_filing())
        assert shaped["package_url"] is None
        assert shaped["package_suffix"] is None
        # The hash is populated even without a package, so it cannot be assumed
        # to cover one.
        assert shaped["sha256_reported"]

    def test_hash_coverage_follows_package_availability(self) -> None:
        # Verified against the live registry on 2026-07-28: with a package the
        # digest is of the package, without one it is of the report.
        assert row(build_filing())["sha256_covers"] == "package"
        assert row(build_ukrainian_filing())["sha256_covers"] == "report"

    def test_hash_coverage_is_none_when_no_digest(self) -> None:
        unhashed = build_filing(sha256=None)
        assert row(unhashed)["sha256_covers"] == "none"

    def test_package_suffix_is_captured_not_interpreted(self) -> None:
        assert row(build_filing())["package_suffix"] == "IT"

    def test_naive_timestamp_is_not_given_a_timezone(self) -> None:
        added = row(build_filing())["date_added"]
        assert isinstance(added, datetime)
        assert added.tzinfo is None


class TestPeriodResolution:
    def test_all_sources_agreeing(self) -> None:
        shaped = row(build_filing())
        assert shaped["fiscal_period_end"] == date(2023, 1, 31)
        assert shaped["period_source"] == "package"
        assert shaped["period_dates_agree"] is True
        assert shaped["fiscal_year"] == 2022  # Feb 2022 - Jan 2023

    def test_package_filename_wins_over_reported_attribute(self) -> None:
        # The registry's period_end attribute is known to disagree with the
        # filenames it serves. The filename is the authority; the disagreement
        # must still be visible in the row.
        disagreeing = build_filing(
            period_end="2024-12-31",
            package_url="/X/2023-12-31/ESEF/FI/0/X-2023-12-31-fi.zip",
            report_url="/X/2023-12-31/ESEF/FI/0/X-2023-12-31-fi/reports/X-2023-12-31-fi.xhtml",
        )
        shaped = row(disagreeing)
        assert shaped["fiscal_period_end"] == date(2023, 12, 31)
        assert shaped["period_source"] == "package"
        assert shaped["period_end_reported"] == date(2024, 12, 31)
        assert shaped["period_end_package"] == date(2023, 12, 31)
        assert shaped["period_dates_agree"] is False

    def test_falls_back_to_report_then_attribute(self) -> None:
        no_package = build_ukrainian_filing(period_end="2021-12-31")
        shaped = row(no_package)
        assert shaped["period_source"] == "report"
        assert shaped["fiscal_period_end"] == date(2020, 12, 31)
        assert shaped["period_dates_agree"] is False


class TestCountOffline:
    def test_count_reads_meta_count_and_passes_country_filter(self) -> None:
        seen_params: list[dict[str, str]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_params.append(dict(request.url.params))
            country = request.url.params.get("filter[country]")
            count = 874 if country == "IT" else 25_600
            return httpx.Response(200, json={"meta": {"count": count}})

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            adapter = FilingsXbrlOrg(client=client)
            assert adapter.count() == 25_600
            assert adapter.count(country="IT") == 874

        assert seen_params == [
            {"page[size]": "1"},
            {"page[size]": "1", "filter[country]": "IT"},
        ]


@pytest.mark.network
class TestLiveApi:
    def test_country_counts_match_expectations(self) -> None:
        """Pin the registry's own coverage claims, including the holes.

        Germany and Ireland at zero is not a bug in this library and users need
        to know it. If these ever become non-zero, that is news.
        """
        adapter = FilingsXbrlOrg()
        assert adapter.count() > 25_000
        # Baseline count observed during the 2026 census; the live registry grows over time.
        assert adapter.count(country="IT") >= 872
        assert adapter.count(country="DE") == 0
        assert adapter.count(country="IE") == 0

    def test_index_conforms_to_schema(self) -> None:
        from esrsdata.sources.base import INDEX_SCHEMA

        frame = FilingsXbrlOrg().index(country="LU", limit=10)
        assert list(frame.columns) == list(INDEX_SCHEMA)
        assert len(frame) == 10
        assert frame["source"].eq("filings.xbrl.org").all()
