"""Typed contracts shared by narrative extraction backends.

The extractor deliberately returns immutable Python values before it returns a
dataframe.  That makes grounding and de-duplication testable without depending
on pandas' coercion rules, while :func:`facts_frame` remains the stable tabular
boundary exposed to users.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Literal, Protocol

import pandas as pd

from esrsdata.documents import ParsedDocument, Region

__all__ = [
    "DEFAULT_INDICATORS",
    "FACT_COLUMNS",
    "UNKNOWN_SCOPE2_CONCEPT",
    "Basis",
    "ExtractedFact",
    "ExtractionFailure",
    "ExtractionSource",
    "Extractor",
    "Method",
    "Provenance",
    "facts_frame",
]

Basis = Literal["location_based", "market_based", "na", "unknown"]
Method = Literal["regex", "table"]

UNKNOWN_SCOPE2_CONCEPT = "esrsdata:GrossScope2GreenhouseGasEmissions"
"""Project-local concept used only when a report does not state the Scope 2 basis.

The 2023 ESRS taxonomy has location- and market-based concepts but no truthful
QName for an unlabelled Scope 2 value.  Mapping an unlabelled number to either
taxonomy concept would silently impute a basis, so the rules backend emits this
explicit extension QName and lowers confidence instead.
"""

DEFAULT_INDICATORS: tuple[str, ...] = (
    "esrs:GrossScope1GreenhouseGasEmissions",
    "esrs:GrossLocationBasedScope2GreenhouseGasEmissions",
    "esrs:GrossMarketBasedScope2GreenhouseGasEmissions",
    "esrs:GrossScope3GreenhouseGasEmissions",
    "esrs:GrossGreenhouseGasEmissions",
    "esrs:EnergyConsumptionRelatedToOwnOperations",
    "esrs:EnergyConsumptionFromFossilSources",
    "esrs:EnergyConsumptionFromNuclearSources",
    "esrs:EnergyConsumptionFromRenewableSources",
)

FACT_COLUMNS: tuple[str, ...] = (
    "entity_lei",
    "entity_name",
    "country",
    "fiscal_year",
    "period_start",
    "period_end",
    "reported_in_fy",
    "concept",
    "concept_label",
    "dimensions",
    "value",
    "value_raw",
    "unit",
    "unit_raw",
    "scale",
    "basis",
    "restated",
    "source_id",
    "report_sha256",
    "source_url",
    "source_kind",
    "locator",
    "snippet",
    "extraction_method",
    "confidence",
    "corroboration_count",
    "extractor_version",
    "extracted_at",
)

_SHA256 = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class ExtractionSource:
    """Document-level identity copied onto every extracted fact.

    ``source_id`` identifies the bytes downloaded from the registry. For an
    ESEF package this is the package digest, while ``report_sha256`` identifies
    the exact report member that was parsed.

    :param source_id: The SHA-256 digest of the downloaded bytes (package or report).
    :param report_sha256: The SHA-256 digest of the specific report document parsed.
    :param source_url: The URL from which the filing was downloaded.
    :param source_kind: The format of the source document, typically "esef_xhtml".
    :param member: The specific file within the package that was extracted, if any.
    :param entity_lei: The Legal Entity Identifier (LEI) of the filing company.
    :param entity_name: The name of the filing company.
    :param country: The ISO 3166-1 alpha-2 country code of the filing company.
    :param reported_in_fy: The fiscal year this report covers.
    :param period_end: The exact end date of the reporting period.
    """

    source_id: str
    report_sha256: str
    source_url: str
    source_kind: str = "esef_xhtml"
    member: str | None = None
    entity_lei: str | None = None
    entity_name: str | None = None
    country: str | None = None
    reported_in_fy: int | None = None
    period_end: date | None = None

    def __post_init__(self) -> None:
        if not _SHA256.fullmatch(self.source_id):
            raise ValueError("source_id must be a lowercase hexadecimal SHA-256 digest")
        if not _SHA256.fullmatch(self.report_sha256):
            raise ValueError("report_sha256 must be a lowercase hexadecimal SHA-256 digest")
        if self.reported_in_fy is not None and not 1900 <= self.reported_in_fy <= 2200:
            raise ValueError("reported_in_fy is outside the supported range")


@dataclass(frozen=True)
class Provenance:
    """A locator whose snippet and value can be checked against parsed text.

    :param source_id: The SHA-256 digest of the downloaded bytes (package or report).
    :param report_sha256: The SHA-256 digest of the specific report document parsed.
    :param source_url: The URL from which the filing was downloaded.
    :param source_kind: The format of the source document, typically "esef_xhtml".
    :param xpath: The absolute XPath to the block element containing the fact.
    :param char_start: The starting character offset of the value within the document text.
    :param char_end: The ending character offset of the value within the document text.
    :param snippet: The verbatim text snippet surrounding the extracted value.
    :param snippet_start: The starting character offset of the snippet within the document text.
    :param snippet_end: The ending character offset of the snippet within the document text.
    :param member: The specific file within the package that was extracted, if any.
    """

    source_id: str
    report_sha256: str
    source_url: str
    source_kind: str
    xpath: str
    char_start: int
    char_end: int
    snippet: str
    snippet_start: int
    snippet_end: int
    member: str | None = None

    def __post_init__(self) -> None:
        if not _SHA256.fullmatch(self.source_id):
            raise ValueError("source_id must be a lowercase hexadecimal SHA-256 digest")
        if not _SHA256.fullmatch(self.report_sha256):
            raise ValueError("report_sha256 must be a lowercase hexadecimal SHA-256 digest")
        if not self.xpath.startswith("/"):
            raise ValueError("xpath must be absolute")
        if not (0 <= self.snippet_start <= self.char_start < self.char_end <= self.snippet_end):
            raise ValueError("value and snippet character offsets are inconsistent")
        if len(self.snippet) != self.snippet_end - self.snippet_start:
            raise ValueError("snippet length does not match its character offsets")

    @property
    def locator(self) -> str:
        """A compact, round-trippable member/XPath/character locator."""
        member = f"member={self.member};" if self.member else ""
        return (
            f"{member}xpath={self.xpath};chars={self.char_start}:{self.char_end};"
            f"snippet_chars={self.snippet_start}:{self.snippet_end}"
        )

    def is_grounded(self, document: ParsedDocument, value_raw: str) -> bool:
        """Whether every claimed part of this provenance resolves exactly."""
        anchored_blocks = [block for block in document.blocks if block.xpath == self.xpath]
        if len(anchored_blocks) != 1:
            return False
        block = anchored_blocks[0]
        return (
            self.snippet_end <= len(document.text)
            and block.start <= self.snippet_start
            and self.snippet_end <= block.end
            and document.slice(self.snippet_start, self.snippet_end) == self.snippet
            and document.slice(self.char_start, self.char_end) == value_raw
            and self.snippet.find(value_raw) >= 0
        )


@dataclass(frozen=True)
class ExtractedFact:
    """One normalised value with sufficient evidence to audit it.

    :param concept: The ESRS QName of the concept.
    :param concept_label: A human-readable label for the concept.
    :param value: The parsed numeric value of the fact.
    :param value_raw: The verbatim text from the document representing the value.
    :param unit: The normalised unit of measurement (e.g. 'tCO2eq').
    :param unit_raw: The verbatim text from the document representing the unit.
    :param scale: The power of 10 scale applied to the value (e.g., 6 for millions).
    :param basis: The measurement basis (location-based, market-based, na, or unknown).
    :param fiscal_year: The fiscal year to which this fact applies, if inferred.
    :param reported_in_fy: The fiscal year of the report from which this was extracted.
    :param period_start: The start date of the period this fact covers, if inferred.
    :param period_end: The end date of the period this fact covers, if inferred.
    :param dimensions: Any additional contextual dimensions.
    :param provenance: Detailed location of where this fact was found in the text.
    :param extraction_method: How this fact was found (e.g., 'table' or 'regex').
    :param confidence: The extractor's confidence in this fact (0.0 to 1.0).
    :param corroboration_count: The number of times this fact was found in the document.
    :param extractor_version: The version string of the extractor logic used.
    :param extracted_at: When the extraction occurred.
    :param entity_lei: The LEI of the reporting entity.
    :param entity_name: The name of the reporting entity.
    :param country: The ISO 3166-1 alpha-2 country code of the entity.
    :param restated: Whether this fact explicitly represents a restatement of a prior period.
    """

    concept: str
    concept_label: str
    value: float
    value_raw: str
    unit: str
    unit_raw: str
    scale: int
    basis: Basis
    fiscal_year: int | None
    reported_in_fy: int | None
    period_start: date | None
    period_end: date | None
    dimensions: tuple[tuple[str, str], ...]
    provenance: Provenance
    extraction_method: Method
    confidence: float
    corroboration_count: int
    extractor_version: str
    extracted_at: datetime
    entity_lei: str | None = None
    entity_name: str | None = None
    country: str | None = None
    restated: bool = False

    def __post_init__(self) -> None:
        if not math.isfinite(self.value):
            raise ValueError("fact value must be finite")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be between zero and one")
        if self.corroboration_count < 1:
            raise ValueError("corroboration_count must be positive")
        if self.extracted_at.tzinfo is None:
            raise ValueError("extracted_at must be timezone-aware")
        if tuple(sorted(self.dimensions)) != self.dimensions:
            raise ValueError("dimensions must be sorted for stable de-duplication")

    def as_record(self) -> dict[str, object]:
        """Flatten the immutable model to the public facts schema."""
        return {
            "entity_lei": self.entity_lei,
            "entity_name": self.entity_name,
            "country": self.country,
            "fiscal_year": self.fiscal_year,
            "period_start": self.period_start,
            "period_end": self.period_end,
            "reported_in_fy": self.reported_in_fy,
            "concept": self.concept,
            "concept_label": self.concept_label,
            "dimensions": json.dumps(dict(self.dimensions), sort_keys=True, separators=(",", ":")),
            "value": self.value,
            "value_raw": self.value_raw,
            "unit": self.unit,
            "unit_raw": self.unit_raw,
            "scale": self.scale,
            "basis": self.basis,
            "restated": self.restated,
            "source_id": self.provenance.source_id,
            "report_sha256": self.provenance.report_sha256,
            "source_url": self.provenance.source_url,
            "source_kind": self.provenance.source_kind,
            "locator": self.provenance.locator,
            "snippet": self.provenance.snippet,
            "extraction_method": self.extraction_method,
            "confidence": self.confidence,
            "corroboration_count": self.corroboration_count,
            "extractor_version": self.extractor_version,
            "extracted_at": self.extracted_at.astimezone(UTC),
        }


@dataclass(frozen=True)
class ExtractionFailure:
    """A document that could not be parsed or extracted, retained as a value.

    :param source_id: The SHA-256 digest of the downloaded bytes (package or report).
    :param source_url: The URL from which the failing document was downloaded.
    :param reason: A description of why the extraction failed.
    """

    source_id: str
    source_url: str
    reason: str


class Extractor(Protocol):
    """Backend contract: one parsed document in, grounded immutable facts out."""

    def extract(
        self,
        document: ParsedDocument,
        *,
        source: ExtractionSource,
        region: Region | None = None,
        indicators: Sequence[str] = DEFAULT_INDICATORS,
        min_confidence: float = 0.0,
        extracted_at: datetime | None = None,
    ) -> list[ExtractedFact]: ...


def facts_frame(facts: Sequence[ExtractedFact]) -> pd.DataFrame:
    """Create the tidy facts dataframe with stable nullable dtypes."""
    frame = pd.DataFrame.from_records(
        [fact.as_record() for fact in facts],
        columns=list(FACT_COLUMNS),
    )

    string_columns = (
        "entity_lei",
        "entity_name",
        "country",
        "concept",
        "concept_label",
        "dimensions",
        "value_raw",
        "unit",
        "unit_raw",
        "basis",
        "source_id",
        "report_sha256",
        "source_url",
        "source_kind",
        "locator",
        "snippet",
        "extraction_method",
        "extractor_version",
    )
    for column in string_columns:
        frame[column] = frame[column].astype("string[pyarrow]")
    frame["fiscal_year"] = frame["fiscal_year"].astype("Int16")
    frame["reported_in_fy"] = frame["reported_in_fy"].astype("Int16")
    frame["scale"] = frame["scale"].astype("Int8")
    frame["corroboration_count"] = frame["corroboration_count"].astype("Int16")
    frame["value"] = frame["value"].astype("float64")
    frame["confidence"] = frame["confidence"].astype("float32")
    frame["restated"] = frame["restated"].astype("boolean")
    frame["extracted_at"] = pd.to_datetime(frame["extracted_at"], utc=True)
    return frame
