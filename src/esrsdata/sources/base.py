"""Source adapters: the layer that turns a remote filing registry into a table.

An adapter has exactly one job: produce a *filing index*, one row per available
report, carrying stable identity plus the URLs needed to fetch the documents.
Extraction happens elsewhere. Keeping this boundary sharp is what lets ESAP be
added in 2027 without touching anything downstream.

Two conventions in this schema are deliberate and worth reading before use.

**Reported periods are recorded, not trusted.** A filing registry may expose a
period-end field that disagrees with the period encoded in the filenames it
serves. Rather than pick a winner in the abstract, every candidate date is kept
in its own column and ``period_dates_agree`` marks the rows where they diverge,
so the disagreement rate is a measurable property of the corpus rather than an
assumption baked into the loader.

**Fiscal year is the year the period mostly falls in, not the year it ends in.**
A period ending 2026-03-31 is labelled ``fiscal_year=2025``, because it covers
mostly calendar 2025. This matters for the whole point of the project: labelling
a March year-end filer by its end year would misalign it against the December
year-end filers it is being compared to. Use ``fiscal_period_end`` when the exact
boundary matters.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date
from typing import Protocol

import pandas as pd
import pyarrow as pa

__all__ = [
    "INDEX_SCHEMA",
    "SourceAdapter",
    "conform_index",
    "empty_index",
    "fiscal_year_of",
    "hash_covers",
    "identifier_scheme",
    "is_valid_lei",
]

_STR = pd.ArrowDtype(pa.string())
_DATE = pd.ArrowDtype(pa.date32())
_TS = pd.ArrowDtype(pa.timestamp("us"))
_TS_UTC = pd.ArrowDtype(pa.timestamp("us", tz="UTC"))
_I32 = pd.ArrowDtype(pa.int32())
_I16 = pd.ArrowDtype(pa.int16())
_BOOL = pd.ArrowDtype(pa.bool_())

#: The filing index schema. Column order is the presentation order.
INDEX_SCHEMA: dict[str, pd.ArrowDtype] = {
    # --- identity -------------------------------------------------------
    "filing_id": _STR,  # "<source>:<native id>", globally unique
    "source": _STR,
    "source_filing_key": _STR,  # the registry's own opaque key
    # --- entity ---------------------------------------------------------
    "entity_identifier": _STR,
    "entity_id_scheme": _STR,  # "lei" | "other"
    "entity_name": _STR,  # as the registry has it; NOT the GLEIF legal name
    "country": _STR,  # ISO 3166-1 alpha-2
    # --- period (see module docstring) ----------------------------------
    "fiscal_period_end": _DATE,
    "fiscal_year": _I16,
    "period_source": _STR,  # which candidate won: package | report | reported
    "period_end_reported": _DATE,
    "period_end_package": _DATE,
    "period_end_report": _DATE,
    "period_dates_agree": _BOOL,
    # --- documents ------------------------------------------------------
    "report_url": _STR,
    "package_url": _STR,
    "json_url": _STR,
    "viewer_url": _STR,
    "sha256_reported": _STR,
    "sha256_covers": _STR,  # "package" | "report" | "none" - which URL the hash checks
    "package_suffix": _STR,  # trailing token of the package name; see adapter
    # --- registry-side validation counters ------------------------------
    "error_count": _I32,
    "warning_count": _I32,
    "inconsistency_count": _I32,
    # --- bookkeeping ----------------------------------------------------
    "date_added": _TS,  # naive: registries rarely state a timezone
    "harvested_at": _TS_UTC,
}

_LEI_RE = re.compile(r"^[A-Z0-9]{18}[0-9]{2}$")


class SourceAdapter(Protocol):
    """A registry that can enumerate filings."""

    #: Short stable name, also used as the ``source`` column value.
    name: str
    #: Licence under which the registry publishes, or a note that it does not.
    licence: str

    def index(
        self,
        *,
        country: str | list[str] | None = None,
        limit: int | None = None,
        progress: Callable[[int, int], None] | None = None,
        cancel: Callable[[], bool] | None = None,
    ) -> pd.DataFrame:
        """Return a filing index conforming to :data:`INDEX_SCHEMA`."""
        ...


def is_valid_lei(code: str) -> bool:
    """Validate a Legal Entity Identifier (ISO 17442) by its ISO 7064 MOD 97-10 check.

    Filing registries mix LEIs with national company numbers in the same field.
    A checksum is the only cheap way to tell them apart reliably, and keying a
    cross-company dataset on a misidentified identifier is not a recoverable
    mistake.
    """
    if not _LEI_RE.match(code):
        return False
    return int("".join(str(int(char, 36)) for char in code)) % 97 == 1


def identifier_scheme(code: str | None) -> str:
    """Classify an entity identifier. Returns ``"lei"``, ``"other"`` or ``"none"``."""
    if not code:
        return "none"
    return "lei" if is_valid_lei(code) else "other"


def hash_covers(digest: object, package_url: str | None) -> str:
    """Which document a registry-declared digest actually checks.

    Established empirically against filings.xbrl.org on 2026-07-28, because the
    registry does not say. For a filing with a package the hash is of the
    package: the ESEF package for OVS SPA (20,865,862 bytes) hashes to the
    declared digest while its report XHTML (46,473,526 bytes) does not. For a
    filing without a package the hash is of the report, verified against a
    323,631-byte report that matched.

    This lives here, rather than only in the adapter that discovered it, so that
    consumers can re-derive it from a filing row instead of depending on a column
    being present. A missing column must never be able to switch integrity
    checking off quietly.
    """
    if not digest:
        return "none"
    return "package" if package_url else "report"


def fiscal_year_of(period_end: date | None) -> int | None:
    """Label a reporting period by the calendar year it mostly falls in.

    December year-ends keep their own year; a period ending in the first half of
    a year is labelled with the previous year, since that is where most of its
    twelve months sit.
    """
    if period_end is None:
        return None
    return period_end.year if period_end.month >= 7 else period_end.year - 1


def empty_index() -> pd.DataFrame:
    """An index with the right columns and dtypes but no rows."""
    return pd.DataFrame({name: pd.Series([], dtype=dt) for name, dt in INDEX_SCHEMA.items()})


def conform_index(rows: list[dict[str, object]]) -> pd.DataFrame:
    """Build an index frame from raw row dicts, casting to the declared dtypes.

    Unknown keys are dropped and missing keys are filled with nulls, so an
    adapter can emit whatever it naturally has without the schema drifting.
    """
    if not rows:
        return empty_index()
    frame = pd.DataFrame(rows)
    for name, dtype in INDEX_SCHEMA.items():
        if name not in frame.columns:
            frame[name] = pd.Series([None] * len(frame), dtype=dtype)
        else:
            frame[name] = frame[name].astype(dtype)
    return frame[list(INDEX_SCHEMA)]
