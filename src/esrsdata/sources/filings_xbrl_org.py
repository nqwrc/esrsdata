"""Adapter for filings.xbrl.org, the pan-EEA ESEF filing registry.

This is the primary source for v0.1. It is the only registry with pan-European
coverage, stable LEI keys, per-package hashes and a real API. What it does *not*
have is an open licence, so this project consumes it and never redistributes the
documents it serves - only extracted numbers plus URL and hash pointers.

Four behaviours of this API are load-bearing and are handled here rather than
left as documentation:

1. **Operator filters fail silently.** ``filter[period_end][gt]=2025-01-01``
   returns ``meta.count: 0`` instead of an error, which reads exactly like "no
   such filings". Only equality filters are exposed by this adapter; everything
   else is filtered client-side after the index is built.

2. **The ``period_end`` attribute disagrees with the filenames** on some
   fraction of records. Both are captured; see :mod:`esrsdata.sources.base`.

3. **``package_url`` is null for some filings** - Ukrainian records in
   particular expose only a report URL - while ``sha256`` is populated
   regardless, so the hash cannot be assumed to cover the package.

4. **Newer filings are served as ``.xbri``** (Inline XBRL Report Package) rather
   than ``.zip``. Both are ZIP archives.

Coverage gaps to state loudly to any user: Germany and Ireland are absent
entirely, and the Swedish feed has been stalled since 2025-05-08.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urljoin

import httpx
import pandas as pd

from esrsdata._http import (
    DEFAULT_API_TIMEOUT,
    MAX_RETRIES,
    MAX_RETRY_WAIT,
    RETRY_STATUS,
    user_agent,
)
from esrsdata._parse import parse_date, parse_datetime
from esrsdata.sources.base import (
    conform_index,
    fiscal_year_of,
    hash_covers,
    identifier_scheme,
)

__all__ = ["SOURCE_NAME", "FilingsXbrlOrg"]

SOURCE_NAME = "filings.xbrl.org"
BASE_URL = os.environ.get("ESRSDATA_XBRL_ORG_URL", "https://filings.xbrl.org")
API_URL = f"{BASE_URL}/api"

#: The API accepts up to 1000; the full index is then ~26 requests.
MAX_PAGE_SIZE = 1000

_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
#: ``<lei>-<period end>-<suffix>.zip``. The trailing token is sometimes a
#: country code and sometimes a language code, so it is recorded, not
#: interpreted.
_SUFFIX_RE = re.compile(r"-\d{4}-\d{2}-\d{2}-([A-Za-z]{2,3})\.(?:zip|xbri)$")


def _basename(url: str | None) -> str:
    return url.rsplit("/", 1)[-1] if url else ""


def _date_in(text: str) -> date | None:
    found = _DATE_RE.search(text)
    return parse_date(found.group(1)) if found else None


def _absolute(url: object) -> str | None:
    """Registry URLs are site-relative paths; make them usable."""
    if not (isinstance(url, str) and url):
        return None
    return urljoin(BASE_URL, url)


class FilingsXbrlOrg:
    """Enumerate ESEF filings published by filings.xbrl.org."""

    name = SOURCE_NAME
    licence = (
        "No open licence. The site states 'there are no restrictions on the ways "
        "that the data can be used' but asserts copyright and reserves the right "
        "to rate-limit or withdraw access. Do not redistribute source documents."
    )

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        timeout: float = DEFAULT_API_TIMEOUT,
        max_retries: int = MAX_RETRIES,
        delay: float = 0.2,
    ) -> None:
        self._external_client = client
        self._timeout = timeout
        self._max_retries = max_retries
        self._delay = delay

    # -- HTTP ------------------------------------------------------------

    def _client(self) -> tuple[httpx.Client, bool]:
        if self._external_client is not None:
            return self._external_client, False
        client = httpx.Client(
            timeout=self._timeout,
            headers={"User-Agent": user_agent(), "Accept": "application/vnd.api+json"},
            follow_redirects=True,
        )
        return client, True

    def _get_json(
        self, client: httpx.Client, url: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """GET with backoff. Retries only on transient status codes."""
        last_error: Exception | None = None
        for attempt in range(self._max_retries):
            try:
                response = client.get(url, params=params, timeout=self._timeout)
                if response.status_code in RETRY_STATUS:
                    wait = float(response.headers.get("Retry-After") or 2**attempt)
                    time.sleep(min(wait, MAX_RETRY_WAIT))
                    continue
                response.raise_for_status()
                payload: dict[str, Any] = response.json()
                return payload
            except httpx.HTTPError as exc:
                last_error = exc
                time.sleep(min(float(2**attempt), MAX_RETRY_WAIT))
        raise RuntimeError(f"giving up on {url} after {self._max_retries} attempts") from last_error

    # -- public API ------------------------------------------------------

    def count(self, *, country: str | None = None) -> int:
        """Total filings the registry reports, optionally for one country."""
        client, owned = self._client()
        try:
            params: dict[str, Any] = {"page[size]": 1}
            if country:
                params["filter[country]"] = country
            payload = self._get_json(client, f"{API_URL}/filings", params)
            return int(payload.get("meta", {}).get("count", 0))
        finally:
            if owned:
                client.close()

    def index(
        self,
        *,
        country: str | list[str] | None = None,
        limit: int | None = None,
        page_size: int = MAX_PAGE_SIZE,
        progress: Callable[[int, int], None] | None = None,
        cancel: Callable[[], bool] | None = None,
    ) -> pd.DataFrame:
        """Harvest the filing index.

        ``country`` uses the registry's own equality filter, one request pass per
        country. Everything else must be filtered on the returned frame, because
        this API answers unsupported filters with an empty result set rather than
        an error.
        """
        countries = [country] if isinstance(country, str) else country
        rows: list[dict[str, object]] = []
        client, owned = self._client()
        try:
            if countries:
                for one in countries:
                    rows.extend(self._harvest(client, page_size, limit, one, progress, cancel))
                    if limit is not None and len(rows) >= limit:
                        break
            else:
                rows.extend(self._harvest(client, page_size, limit, None, progress, cancel))
        finally:
            if owned:
                client.close()

        if limit is not None:
            rows = rows[:limit]
        return conform_index(rows)

    # -- harvesting ------------------------------------------------------

    def _harvest(
        self,
        client: httpx.Client,
        page_size: int,
        limit: int | None,
        country: str | None,
        progress: Callable[[int, int], None] | None,
        cancel: Callable[[], bool] | None = None,
    ) -> list[dict[str, object]]:
        params: dict[str, Any] = {
            "page[size]": min(page_size, MAX_PAGE_SIZE),
            "include": "entity",
        }
        if country:
            params["filter[country]"] = country

        url: str | None = f"{API_URL}/filings"
        harvested_at = datetime.now(UTC)
        rows: list[dict[str, object]] = []
        total = 0
        query: dict[str, Any] | None = params

        while url:
            if cancel and cancel():
                raise InterruptedError("cancelled")
            payload = self._get_json(client, url, query)
            query = None  # subsequent pages carry their query in links.next
            total = int(payload.get("meta", {}).get("count", 0)) or total

            entities = {
                item["id"]: item.get("attributes", {})
                for item in payload.get("included", [])
                if item.get("type") == "entity"
            }
            page = payload.get("data", [])
            rows.extend(self._row(record, entities, harvested_at) for record in page)

            # The registry drops links.next on the last page, but a paginator
            # that only trusts that would loop forever the day it stops doing so.
            if not page:
                break

            if progress:
                progress(len(rows), total)
            if limit is not None and len(rows) >= limit:
                break

            next_link = payload.get("links", {}).get("next")
            url = next_link if isinstance(next_link, str) and next_link else None
            if url:
                time.sleep(self._delay)

        return rows

    @staticmethod
    def _row(
        record: dict[str, Any],
        entities: dict[str, dict[str, Any]],
        harvested_at: datetime,
    ) -> dict[str, object]:
        attrs: dict[str, Any] = record.get("attributes", {}) or {}
        entity_ref = (record.get("relationships", {}).get("entity", {}) or {}).get("data") or {}
        entity = entities.get(str(entity_ref.get("id")), {})

        package_url = _absolute(attrs.get("package_url"))
        report_url = _absolute(attrs.get("report_url"))

        # Three independent claims about the same period. Keep all three.
        reported = parse_date(attrs.get("period_end"))
        from_package = _date_in(_basename(package_url))
        from_report = _date_in(_basename(report_url))

        resolved: date | None
        if from_package is not None:
            resolved, period_source = from_package, "package"
        elif from_report is not None:
            resolved, period_source = from_report, "report"
        else:
            resolved, period_source = reported, "reported"

        candidates = {d for d in (reported, from_package, from_report) if d is not None}

        suffix_match = _SUFFIX_RE.search(_basename(package_url))
        identifier = entity.get("identifier")

        return {
            "filing_id": f"{SOURCE_NAME}:{record.get('id')}",
            "source": SOURCE_NAME,
            "source_filing_key": attrs.get("fxo_id"),
            "entity_identifier": identifier,
            "entity_id_scheme": identifier_scheme(identifier),
            "entity_name": entity.get("name"),
            "country": attrs.get("country"),
            "fiscal_period_end": resolved,
            "fiscal_year": fiscal_year_of(resolved),
            "period_source": period_source,
            "period_end_reported": reported,
            "period_end_package": from_package,
            "period_end_report": from_report,
            "period_dates_agree": len(candidates) <= 1,
            "report_url": report_url,
            "package_url": package_url,
            "json_url": _absolute(attrs.get("json_url")),
            "viewer_url": _absolute(attrs.get("viewer_url")),
            "sha256_reported": attrs.get("sha256"),
            "sha256_covers": hash_covers(attrs.get("sha256"), package_url),
            "package_suffix": suffix_match.group(1) if suffix_match else None,
            "error_count": attrs.get("error_count"),
            "warning_count": attrs.get("warning_count"),
            "inconsistency_count": attrs.get("inconsistency_count"),
            "date_added": parse_datetime(attrs.get("date_added")),
            "harvested_at": harvested_at,
        }
