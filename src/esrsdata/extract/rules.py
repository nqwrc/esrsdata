"""Deterministic table and regex extraction for ESRS E1 climate facts.

This is intentionally conservative.  A candidate needs all three of:

* an unambiguous concept label in a row, paragraph, or immediately preceding
  table section;
* a number parsed under the convention inferred from the whole document; and
* a supported unit close enough to be part of the same disclosure.

Missing values are preferable to attractive but ungrounded numbers.  Scope 2
is never assigned a location- or market-based concept unless that basis is
printed in the evidence.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime

import pandas as pd

from esrsdata.corpus import Document
from esrsdata.documents import Block, ParsedDocument, Region, find_climate_region, parse_report
from esrsdata.extract.base import (
    DEFAULT_INDICATORS,
    UNKNOWN_SCOPE2_CONCEPT,
    Basis,
    ExtractedFact,
    ExtractionFailure,
    ExtractionSource,
    Provenance,
    facts_frame,
)
from esrsdata.extract.tables import Table, TableRow, detect_tables
from esrsdata.normalise import (
    NumberFormat,
    NumberParseError,
    UnitFamily,
    UnitMatch,
    find_numbers,
    find_units,
    infer_number_format,
    parse_number,
)
from esrsdata.vocab import DEFAULT_VERSION, Vocabulary, load


@dataclass(frozen=True)
class ExtractionContext:
    document: ParsedDocument
    source: ExtractionSource
    vocabulary: Vocabulary
    indicators: set[str]
    number_format: NumberFormat
    extractor_version: str
    extracted_at: datetime


logger = logging.getLogger(__name__)

__all__ = [
    "RULES_VERSION",
    "ExtractionBatch",
    "RulesExtractor",
    "extract_documents",
]

RULES_VERSION = "0.1.0"
_UNKNOWN_SCOPE2_LABEL = "Gross Scope 2 greenhouse gas emissions (basis not reported)"

_SCOPE_1 = re.compile(r"\bscope\s*1(?![\d.])", re.IGNORECASE)
_SCOPE_2 = re.compile(r"\bscope\s*2(?![\d.])", re.IGNORECASE)
_SCOPE_3 = re.compile(r"\bscope\s*3(?![\d.])", re.IGNORECASE)
_SCOPE_3_CATEGORY = re.compile(
    r"\bscope\s*3\s*(?:[.\-]\s*\d+|categor(?:y|ies)|cat[eé]gor)", re.IGNORECASE
)
_LOCATION = re.compile(r"\blocation[\s\u00ad‐‑‒–—-]*based\b", re.IGNORECASE)
_MARKET = re.compile(r"\bmarket[\s\u00ad‐‑‒–—-]*based\b", re.IGNORECASE)
_EMISSIONS = re.compile(
    r"\b(?:GHG|greenhouse\s+gas|emission\w*|[ée]missions?|CO(?:2|₂))\b",
    re.IGNORECASE,
)
_TOTAL_GHG = re.compile(
    r"\b(?:total|gross)\s+(?:greenhouse\s+gas|GHG)\s+emission\w*\b", re.IGNORECASE
)
_COMBINED_SCOPE = re.compile(r"\bscope\s*[12]\b.{0,30}\b(?:scope\s*)?[23]\b", re.IGNORECASE)
_TOTALISH = re.compile(r"\b(?:gross|total|overall|emission\w*|consumption|use)\b", re.IGNORECASE)
_INTENSITY = re.compile(
    r"(?:\b(?:intensit(?:y|é|e|ät|à)|intensidad|"
    r"per\s+(?:net\s+)?revenue|par\s+(?:chiffre|revenu)|"
    r"pro\s+umsatz|je\s+(?:netto)?einnahm|per\s+ricav|"
    r"in\s+relation\s+to\s+net\s+sales)\w*|"
    r"\bMWh\s*/\s*(?:€|EUR|million|mio\.?))",
    re.IGNORECASE,
)
_PERCENTAGE_DISCLOSURE = re.compile(
    r"(?:\b(?:share|percentage|percent|quota|pourcentage|part|anteil|"
    r"percentuale|proportion|repartition|répartition|represent\w*|"
    r"représent\w*)\b|\(\s*%\s*\)|\ben\s*%\b|\bin\s*%\b)",
    re.IGNORECASE,
)
_TARGET_CONTEXT = re.compile(
    r"(?:\b(?:target|goal|objective|objectif|cible|ziel|obiettiv\w*|"
    r"doelstell\w*|trajectory|trajectoire|projection|SBTi)\b|"
    r"\b(?:by|bis|d['’]ici|entro)\s+(?:FY\s*)?20\d{2})",
    re.IGNORECASE,
)
_CONSUMPTION = re.compile(
    r"\b(?:consum(?:ption|e|ed|ing|o|i|ata|ato)?|consommation|consommer|"
    r"verbrauch|konsum|use|usage|verbruik)\w*",
    re.IGNORECASE,
)
_PRODUCTION = re.compile(
    r"\b(?:production|produced|generation|generated|produzione|prodotta|"
    r"produktion|erzeugung|productie)\w*",
    re.IGNORECASE,
)
_NON_RENEWABLE = re.compile(
    r"\b(?:non[-\s]?renewable|non[-\s]?renouvelable|"
    r"non[-\s]?rinnovabil\w*|nicht[-\s]?erneuerbar\w*)\b",
    re.IGNORECASE,
)
_SCOPE_TOTAL = re.compile(
    r"\b(?:gross|total(?:e|i)?|overall|brut\w*|gesamt\w*|"
    r"direct(?:e|es|a|as|i|o|en)?|dirett\w*|direkt\w*)\b",
    re.IGNORECASE,
)
_SCOPE_1_SUBCOMPONENT = re.compile(
    r"\b(?:refrigerant\w*|gas\s+refrigerant\w*|fugitive|"
    r"stationary\s+combustion|mobile\s+combustion|combustione\s+(?:mobile|stazionaria)|"
    r"process\s+emissions?)\b",
    re.IGNORECASE,
)
_SCOPE_NUMBER = re.compile(r"\bscope\s*([123])(?![\d.])", re.IGNORECASE)

_ENERGY_WORD = r"(?:energy|energie|energía|energia|énergie)"
_ENERGY_TOTAL = re.compile(
    rf"(?:\btotal\b.{{0,35}}\b{_ENERGY_WORD}\b|\b{_ENERGY_WORD}\b.{{0,35}}"
    r"\b(?:consumption|use|verbrauch|consommation|consumo)\b.{0,45}\bown operations\b|"
    r"\benergy\s+consumption\s+related\s+to\s+own\s+operations\b|"
    r"\bgesamtenergieverbrauch\b)",
    re.IGNORECASE,
)
_ENERGY_FOSSIL = re.compile(
    rf"(?:\b{_ENERGY_WORD}\b.{{0,40}}\bfossil\w*\b|\bfossil\w*\b.{{0,40}}"
    rf"\b{_ENERGY_WORD}\b)",
    re.IGNORECASE,
)
_ENERGY_NUCLEAR = re.compile(
    rf"(?:\b{_ENERGY_WORD}\b.{{0,40}}\b(?:nuclear|nucl[ée]aire|nucleare)\w*\b|"
    rf"\b(?:nuclear|nucl[ée]aire|nucleare|kernenergie)\w*\b.{{0,40}}\b{_ENERGY_WORD}\b)",
    re.IGNORECASE,
)
_ENERGY_RENEWABLE = re.compile(
    rf"(?:\b{_ENERGY_WORD}\b.{{0,40}}\b(?:renewable|renouvelable|rinnovabil|"
    rf"erneuerbar)\w*\b|\b(?:renewable|renouvelable|rinnovabil|erneuerbar)\w*"
    rf"\b.{{0,40}}\b{_ENERGY_WORD}\b)",
    re.IGNORECASE,
)

_YEAR = re.compile(r"(?<!\d)(?:19|20|21)\d{2}(?!\d)")
_FRAGMENT = re.compile(r"[^;\n]+(?:;|$)")


@dataclass(frozen=True)
class _Label:
    """An internal representation of an identified taxonomy concept.

    :param concept: The ESRS QName of the concept.
    :param label: A human-readable label for the concept.
    :param basis: The measurement basis (location-based, market-based, na, or unknown).
    :param family: The unit family (e.g. 'ghg_emissions') the concept uses.
    """

    concept: str
    label: str
    basis: Basis
    family: UnitFamily


@dataclass(frozen=True)
class _ActiveLabel:
    """An active concept label being tracked across rows in a table.

    :param label: The :class:`_Label` representing the taxonomy concept.
    :param blocks: The text blocks in the document that provided evidence for this label.
    :param text: The concatenated text of the blocks.
    """

    label: _Label
    blocks: tuple[Block, ...]
    text: str


@dataclass(frozen=True)
class _NumberEvidence:
    """A located numeric string and its context before parsing.

    :param block: The parsed text block containing the number.
    :param start: The starting character offset of the number within the block's text.
    :param end: The ending character offset of the number within the block's text.
    :param raw: The raw substring containing the number.
    :param cell_index: The column index if found inside a table, otherwise None.
    """

    block: Block
    start: int
    end: int
    raw: str
    cell_index: int | None


@dataclass(frozen=True)
class ExtractionBatch:
    """Facts and failures from a corpus run; neither is silently discarded.

    :param facts: The successfully extracted :class:`ExtractedFact` instances.
    :param failures: The :class:`ExtractionFailure` instances for documents that could not be processed.
    """

    facts: tuple[ExtractedFact, ...]
    failures: tuple[ExtractionFailure, ...]

    def frame(self) -> pd.DataFrame:
        """Return a dataframe and retain failures in ``DataFrame.attrs``."""
        frame = facts_frame(self.facts)
        frame.attrs["failures"] = list(self.failures)
        return frame


def _basis(text: str) -> Basis:
    location = _LOCATION.search(text) is not None
    market = _MARKET.search(text) is not None
    if location and not market:
        return "location_based"
    if market and not location:
        return "market_based"
    return "unknown"


def _concept(vocabulary: Vocabulary, key: str, basis: Basis = "na") -> _Label:
    concept = vocabulary.by_key(key)
    return _Label(concept.qname, concept.label, basis, concept.unit_family)  # type: ignore[arg-type]


def _classify_energy(compact: str, vocabulary: Vocabulary) -> tuple[bool, _Label | None]:
    """Return ``(handled, label)``.

    ``handled`` is True whenever an energy phrase matched, even if the label is
    rejected: an energy label that names no consumption is a rejection, not an
    invitation to read the same text as a GHG label. Round-4 discipline: the
    energy branch decides, it never falls through.
    """
    if _ENERGY_FOSSIL.search(compact):
        label = _concept(vocabulary, "energy_fossil") if _CONSUMPTION.search(compact) else None
        return True, label
    if _ENERGY_NUCLEAR.search(compact):
        label = _concept(vocabulary, "energy_nuclear") if _CONSUMPTION.search(compact) else None
        return True, label
    if _ENERGY_RENEWABLE.search(compact):
        if _NON_RENEWABLE.search(compact) or not _CONSUMPTION.search(compact):
            return True, None
        return True, _concept(vocabulary, "energy_renewable")
    if _ENERGY_TOTAL.search(compact):
        return True, _concept(vocabulary, "energy_total")
    return False, None


def _classify_ghg(compact: str, vocabulary: Vocabulary) -> _Label | None:
    if _TOTAL_GHG.search(compact):
        reported_basis = _basis(compact)
        return _concept(
            vocabulary,
            "ghg_total",
            "unknown" if reported_basis == "unknown" else reported_basis,
        )
    if len(set(_SCOPE_NUMBER.findall(compact))) > 1:
        return None
    if _SCOPE_3.search(compact):
        if (
            _SCOPE_3_CATEGORY.search(compact)
            or not _EMISSIONS.search(compact)
            or not _SCOPE_TOTAL.search(compact)
        ):
            return None
        return _concept(vocabulary, "scope3")
    if _SCOPE_2.search(compact):
        if _COMBINED_SCOPE.search(compact) or not _EMISSIONS.search(compact):
            return None
        reported_basis = _basis(compact)
        dispatch = {
            "location_based": "scope2_location",
            "market_based": "scope2_market",
        }
        if reported_basis in dispatch:
            return _concept(vocabulary, dispatch[reported_basis], reported_basis)
        return _Label(
            UNKNOWN_SCOPE2_CONCEPT,
            _UNKNOWN_SCOPE2_LABEL,
            "unknown",
            "ghg_emissions",
        )
    if _SCOPE_1.search(compact):
        if (
            _COMBINED_SCOPE.search(compact)
            or not _EMISSIONS.search(compact)
            or not _SCOPE_TOTAL.search(compact)
            or _SCOPE_1_SUBCOMPONENT.search(compact)
        ):
            return None
        return _concept(vocabulary, "scope1")
    return None


def _classify(text: str, vocabulary: Vocabulary) -> _Label | None:
    """Classify a label without borrowing meaning from an unrelated number."""
    compact = re.sub(r"\s+", " ", text.replace("\N{SOFT HYPHEN}", "")).strip()
    if (
        not compact
        or _INTENSITY.search(compact)
        or _PERCENTAGE_DISCLOSURE.search(compact)
        or _TARGET_CONTEXT.search(compact)
    ):
        return None

    production_only = _PRODUCTION.search(compact) and not _CONSUMPTION.search(compact)
    if production_only:
        return None

    handled, energy = _classify_energy(compact, vocabulary)
    if handled:
        return energy
    return _classify_ghg(compact, vocabulary)


def _refine_active(active: _Label, row_label: str, vocabulary: Vocabulary) -> _Label:
    """Apply a child row's printed basis to a Scope 2 or total-GHG section."""
    reported_basis = _basis(row_label)
    if active.concept == UNKNOWN_SCOPE2_CONCEPT:
        dispatch = {
            "location_based": "scope2_location",
            "market_based": "scope2_market",
        }
        if reported_basis in dispatch:
            return _concept(vocabulary, dispatch[reported_basis], reported_basis)
    if active.concept == vocabulary.by_key("ghg_total").qname and reported_basis != "unknown":
        return replace(active, basis=reported_basis)
    return active


def _refine_scope2_from_context(
    label: _Label,
    blocks: Sequence[Block],
    block_index: int,
    vocabulary: Vocabulary,
) -> _Label:
    """Borrow an explicit Scope 2 basis only from the immediate local context.

    Narrative generators often split one disclosure across sibling paragraphs.
    Requiring the same parent, a short character gap, and an independently
    classifiable Scope 2 statement prevents a nearby, unrelated basis from
    being imputed. Conflicting adjacent statements deliberately remain unknown.
    """
    if label.concept != UNKNOWN_SCOPE2_CONCEPT:
        return label

    block = blocks[block_index]
    candidates = [block]
    parent_xpath = block.xpath.rsplit("/", 1)[0]
    for neighbour_index in (block_index - 1, block_index + 1):
        if not 0 <= neighbour_index < len(blocks):
            continue
        neighbour = blocks[neighbour_index]
        gap = max(block.start, neighbour.start) - min(block.end, neighbour.end)
        if (
            neighbour.xpath.rsplit("/", 1)[0] != parent_xpath
            or gap > 160
            or len(neighbour.text) > 600
        ):
            continue
        candidates.append(neighbour)

    bases: set[Basis] = set()
    scope2_concepts = {
        vocabulary.by_key("scope2_location").qname,
        vocabulary.by_key("scope2_market").qname,
    }
    for candidate in candidates:
        contextual = _classify(candidate.text, vocabulary)
        if contextual is not None and contextual.concept in scope2_concepts:
            bases.add(contextual.basis)
    dispatch = {
        "location_based": "scope2_location",
        "market_based": "scope2_market",
    }
    if len(bases) == 1:
        basis = next(iter(bases))
        if basis in dispatch:
            return _concept(vocabulary, dispatch[basis], basis)
    return label


def _row_blocks(row: TableRow) -> tuple[Block, ...]:
    return tuple(block for cell in row.cells for block in cell.blocks)


def _get_preceding_blocks(table: Table, row_index: int) -> tuple[Block, ...]:
    blocks: list[Block] = []
    for preceding in table.rows[max(0, row_index - 5) : row_index]:
        blocks.extend(_row_blocks(preceding))
    return tuple(blocks)


def _unit_in_blocks(blocks: Sequence[Block], family: UnitFamily) -> UnitMatch | None:
    for block in blocks:
        matches = find_units(block.text, family)
        if matches:
            return matches[0]
    return None


def _year_map(table: Table, reported_in_fy: int | None) -> dict[int, int]:
    """Map physical value columns to years using the strongest header row."""
    choices: list[dict[int, int]] = []
    for row in table.rows[:8]:
        mapping: dict[int, int] = {}
        for cell in row.cells:
            matches = _YEAR.findall(cell.text)
            if len(matches) == 1:
                mapping[cell.index] = int(matches[0])
        if len(set(mapping.values())) >= 2:
            choices.append(mapping)
    if not choices:
        return {}
    return max(
        choices,
        key=lambda mapping: (
            reported_in_fy in mapping.values() if reported_in_fy is not None else False,
            len(mapping),
        ),
    )


def _is_percentage(block: Block, end: int) -> bool:
    return block.text[end : end + 2].lstrip().startswith("%")


def _is_measure_number(block: Block, start: int, end: int, raw: str) -> bool:
    if _is_percentage(block, end):
        return False
    plain = raw.strip("()+-\N{MINUS SIGN}\N{EN DASH}")
    if plain.isdigit() and 1900 <= int(plain) <= 2199:
        return False
    prefix = block.text[max(0, start - 8) : start].lower()
    if re.search(r"(?:scope\s*|e1[-\s]*)$", prefix):
        return False
    return True


def _numbers_in_block(block: Block, cell_index: int | None) -> list[_NumberEvidence]:
    found: list[_NumberEvidence] = []
    for match in find_numbers(block.text):
        raw = match.group()
        if _is_measure_number(block, match.start(), match.end(), raw):
            found.append(
                _NumberEvidence(
                    block=block,
                    start=block.start + match.start(),
                    end=block.start + match.end(),
                    raw=raw,
                    cell_index=cell_index,
                )
            )
    return found


def _candidate_numbers(row: TableRow) -> list[_NumberEvidence]:
    found: list[_NumberEvidence] = []
    skip_label_cell = len(row.cells) > 1
    for position, cell in enumerate(row.cells):
        if skip_label_cell and position == 0:
            continue
        for block in cell.blocks:
            found.extend(_numbers_in_block(block, cell.index))
    return found


def _allowed(label: _Label, indicators: set[str]) -> bool:
    if label.concept in indicators:
        return True
    return label.concept == UNKNOWN_SCOPE2_CONCEPT and bool(
        {
            "esrs:GrossLocationBasedScope2GreenhouseGasEmissions",
            "esrs:GrossMarketBasedScope2GreenhouseGasEmissions",
        }
        & indicators
    )


def _locale_penalty(raw: str, number_format: NumberFormat) -> float:
    return 0.10 * (1.0 - number_format.confidence) if any(c in raw for c in ".,") else 0.0


def _make_fact(
    *,
    context: ExtractionContext,
    label: _Label,
    number: _NumberEvidence,
    unit: UnitMatch,
    fiscal_year: int | None,
    method: str,
    confidence: float,
) -> ExtractedFact | None:
    try:
        parsed = parse_number(number.raw, context.number_format)
    except NumberParseError:
        return None
    value = unit.apply(parsed)
    # These are gross emissions and consumption concepts, not reductions.
    # The broad upper gate catches parser catastrophes without pretending to
    # replace the later employee/revenue plausibility check.
    if not (0 <= value <= 1e15):
        return None

    # Keep the evidence entirely inside the element named by the XPath. The
    # XPath carries the semantic context; the snippet is the exact node text and
    # therefore always contains the reported value without borrowing siblings.
    snippet_start = number.block.start
    snippet_end = number.block.end
    snippet = context.document.slice(snippet_start, snippet_end)
    provenance = Provenance(
        source_id=context.source.source_id,
        report_sha256=context.source.report_sha256,
        source_url=context.source.source_url,
        source_kind=context.source.source_kind,
        xpath=number.block.xpath,
        char_start=number.start,
        char_end=number.end,
        snippet=snippet,
        snippet_start=snippet_start,
        snippet_end=snippet_end,
        member=context.source.member,
    )
    if not provenance.is_grounded(context.document, number.raw):
        return None

    adjusted = confidence
    adjusted -= _locale_penalty(number.raw, context.number_format)
    adjusted -= (1.0 - unit.confidence) * 0.15
    if label.concept == UNKNOWN_SCOPE2_CONCEPT:
        adjusted = min(adjusted, 0.68)

    period_end = (
        context.source.period_end
        if fiscal_year is not None and fiscal_year == context.source.reported_in_fy
        else None
    )
    return ExtractedFact(
        concept=label.concept,
        concept_label=label.label,
        value=value,
        value_raw=number.raw,
        unit=unit.canonical_unit,
        unit_raw=unit.raw,
        scale=unit.scale,
        basis=label.basis,
        fiscal_year=fiscal_year,
        reported_in_fy=context.source.reported_in_fy,
        period_start=None,
        period_end=period_end,
        dimensions=(),
        provenance=provenance,
        extraction_method="table" if method == "table" else "regex",
        confidence=round(max(0.0, min(1.0, adjusted)), 3),
        corroboration_count=1,
        extractor_version=context.extractor_version,
        extracted_at=context.extracted_at,
        entity_lei=context.source.entity_lei,
        entity_name=context.source.entity_name,
        country=context.source.country,
    )


def _table_facts(
    context: ExtractionContext,
    table: Table,
) -> list[ExtractedFact]:
    facts: list[ExtractedFact] = []
    years = _year_map(table, context.source.reported_in_fy)
    active: _ActiveLabel | None = None

    for row_index, row in enumerate(table.rows):
        label_cell = row.cells[0]
        row_label = label_cell.text
        direct = _classify(row_label if len(row.cells) > 1 else row.text, context.vocabulary)
        if direct is not None:
            active = _ActiveLabel(direct, label_cell.blocks, row_label)

        if direct is not None:
            label = direct
            label_blocks = label_cell.blocks
            inherited = False
        elif active is not None and active.label.concept in {
            UNKNOWN_SCOPE2_CONCEPT,
            context.vocabulary.by_key("ghg_total").qname,
        }:
            label = _refine_active(active.label, row_label, context.vocabulary)
            label_blocks = active.blocks
            inherited = True
        else:
            continue

        numbers = _candidate_numbers(row)
        if not numbers:
            continue
        if inherited and row_label and not _TOTALISH.search(row_label):
            # Subcategories such as "stationary combustion" are not Scope 1
            # totals merely because they follow the Scope 1 section heading.
            continue
        if not _allowed(label, context.indicators):
            continue

        row_blocks = _row_blocks(row)
        unit = _unit_in_blocks(row_blocks, label.family)
        if unit is None:
            unit = _unit_in_blocks(label_blocks, label.family)
        if unit is None:
            # A table-level unit is normally in one of the first rows.
            unit = _unit_in_blocks(
                _get_preceding_blocks(table, row_index),
                label.family,
            )
        if unit is None:
            continue

        selected: list[tuple[_NumberEvidence, int | None]] = []
        if years:
            for number in numbers:
                year = years.get(number.cell_index or -1)
                if year is None:
                    continue
                if (
                    context.source.reported_in_fy is not None
                    and year > context.source.reported_in_fy
                ):
                    continue  # a target column is not a reported fact
                selected.append((number, year))
        if not selected:
            # With no usable header, emit one value only.  Treating every number
            # in a row as the current year would turn targets and comparatives
            # into duplicate facts.
            selected = [(numbers[0], context.source.reported_in_fy)]

        base_confidence = 0.94 if direct is not None else 0.90
        if not years and len(numbers) > 1:
            base_confidence -= 0.08
        for number, year in selected:
            fact = _make_fact(
                context=context,
                label=label,
                number=number,
                unit=unit,
                fiscal_year=year,
                method="table",
                confidence=base_confidence,
            )
            if fact is not None:
                facts.append(fact)
    return facts


def _fragment_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for match in _FRAGMENT.finditer(text):
        start, end = match.span()
        while start < end and text[start].isspace():
            start += 1
        while end > start and (text[end - 1].isspace() or text[end - 1] == ";"):
            end -= 1
        if start < end:
            spans.append((start, end))
    return spans


def _nearest_measure(
    block: Block,
    fragment_start: int,
    fragment_end: int,
    unit: UnitMatch,
) -> _NumberEvidence | None:
    candidates: list[tuple[int, _NumberEvidence]] = []
    fragment = block.text[fragment_start:fragment_end]
    for match in find_numbers(fragment):
        local_start = fragment_start + match.start()
        local_end = fragment_start + match.end()
        if not _is_measure_number(block, local_start, local_end, match.group()):
            continue
        distance = min(abs(match.end() - unit.start), abs(match.start() - unit.end))
        if distance > 64:
            continue
        candidates.append(
            (
                distance,
                _NumberEvidence(
                    block=block,
                    start=block.start + local_start,
                    end=block.start + local_end,
                    raw=match.group(),
                    cell_index=None,
                ),
            )
        )
    return min(candidates, key=lambda entry: entry[0])[1] if candidates else None


def _regex_facts(
    context: ExtractionContext,
    blocks: Sequence[Block],
) -> list[ExtractedFact]:
    facts: list[ExtractedFact] = []
    non_table = [block for block in blocks if "/table" not in block.xpath]
    labels_with_direct_fact: set[int] = set()

    for block_index, block in enumerate(non_table):
        for fragment_start, fragment_end in _fragment_spans(block.text):
            fragment = block.text[fragment_start:fragment_end]
            label = _classify(fragment, context.vocabulary)
            if label is not None:
                label = _refine_scope2_from_context(
                    label, non_table, block_index, context.vocabulary
                )
            if label is None or not _allowed(label, context.indicators):
                continue
            units = find_units(fragment, label.family)
            if not units:
                continue
            unit = units[0]
            number = _nearest_measure(block, fragment_start, fragment_end, unit)
            if number is None:
                continue
            fact = _make_fact(
                context=context,
                label=label,
                number=number,
                unit=unit,
                fiscal_year=context.source.reported_in_fy,
                method="regex",
                confidence=0.84,
            )
            if fact is not None:
                facts.append(fact)
                labels_with_direct_fact.add(block_index)

    # Styled layout fallback: many ESEF generators emit a visual table as a run
    # of sibling divs.  The label, unit, year, and value then occupy adjacent
    # blocks without a semantic <table>.
    for block_index, label_block in enumerate(non_table):
        if block_index in labels_with_direct_fact:
            continue
        label = _classify(label_block.text, context.vocabulary)
        if label is not None:
            label = _refine_scope2_from_context(label, non_table, block_index, context.vocabulary)
        if label is None or not _allowed(label, context.indicators):
            continue
        window = non_table[block_index : block_index + 5]
        if not window or window[-1].end - label_block.start > 1_200:
            continue
        adjacent_unit = _unit_in_blocks(window, label.family)
        if adjacent_unit is None:
            continue
        numbers: list[_NumberEvidence] = []
        for value_block in window[1:]:
            numbers.extend(_numbers_in_block(value_block, None))
        if not numbers:
            continue
        fact = _make_fact(
            context=context,
            label=label,
            number=numbers[0],
            unit=adjacent_unit,
            fiscal_year=context.source.reported_in_fy,
            method="regex",
            confidence=0.76,
        )
        if fact is not None:
            facts.append(fact)
    return facts


def _deduplicate(facts: Sequence[ExtractedFact]) -> list[ExtractedFact]:
    # First remove multiple rule paths that rediscovered the exact same printed
    # occurrence.  They are not independent corroboration.
    occurrences: dict[tuple[object, ...], ExtractedFact] = {}
    for fact in facts:
        occurrence_key = (
            fact.concept,
            fact.basis,
            fact.fiscal_year,
            fact.value,
            fact.unit,
            fact.provenance.source_id,
            fact.provenance.char_start,
            fact.provenance.char_end,
        )
        current = occurrences.get(occurrence_key)
        if current is None or fact.confidence > current.confidence:
            occurrences[occurrence_key] = fact

    groups: dict[tuple[object, ...], list[ExtractedFact]] = {}
    for fact in occurrences.values():
        key = (
            fact.concept,
            fact.dimensions,
            fact.value,
            fact.unit,
            fact.basis,
            fact.fiscal_year,
        )
        groups.setdefault(key, []).append(fact)

    deduplicated: list[ExtractedFact] = []
    for corroborating in groups.values():
        best = max(
            corroborating,
            key=lambda fact: (fact.confidence, fact.extraction_method == "table"),
        )
        count = len(corroborating)
        deduplicated.append(
            replace(
                best,
                corroboration_count=count,
                confidence=min(0.99, round(best.confidence + 0.02 * (count - 1), 3)),
            )
        )
    return sorted(
        deduplicated,
        key=lambda fact: (
            fact.provenance.char_start,
            fact.concept,
            fact.fiscal_year or -1,
        ),
    )


class RulesExtractor:
    """Deterministic v0 extractor over a located XHTML climate region."""

    def __init__(self, vocab_version: str = DEFAULT_VERSION) -> None:
        self.vocabulary = load(vocab_version)
        self.extractor_version = f"rules/{RULES_VERSION};vocab/{self.vocabulary.version}"

    def extract(
        self,
        document: ParsedDocument,
        *,
        source: ExtractionSource,
        region: Region | None = None,
        indicators: Sequence[str] = DEFAULT_INDICATORS,
        min_confidence: float = 0.0,
        extracted_at: datetime | None = None,
    ) -> list[ExtractedFact]:
        """Extract, ground, and de-duplicate facts from one parsed document."""
        if not 0.0 <= min_confidence <= 1.0:
            raise ValueError("min_confidence must be between zero and one")
        selected_region = region if region is not None else find_climate_region(document)
        if selected_region is None:
            return []
        timestamp = extracted_at or datetime.now(UTC)
        if timestamp.tzinfo is None:
            raise ValueError("extracted_at must be timezone-aware")

        wanted = set(indicators)
        number_format = infer_number_format(document.text)
        blocks = document.blocks_in(selected_region.start, selected_region.end)

        context = ExtractionContext(
            document=document,
            source=source,
            vocabulary=self.vocabulary,
            indicators=wanted,
            number_format=number_format,
            extractor_version=self.extractor_version,
            extracted_at=timestamp,
        )

        candidates: list[ExtractedFact] = []

        tables_in_region = detect_tables(document, selected_region)
        for table in tables_in_region:
            table_facts = _table_facts(context, table)
            candidates.extend(table_facts)

        regex_facts = _regex_facts(context, blocks)
        candidates.extend(regex_facts)

        deduplicated_facts = _deduplicate(candidates)
        confident_facts = [fact for fact in deduplicated_facts if fact.confidence >= min_confidence]

        return confident_facts

    def extract_document(
        self,
        document: Document,
        *,
        indicators: Sequence[str] = DEFAULT_INDICATORS,
        min_confidence: float = 0.0,
        extracted_at: datetime | None = None,
    ) -> list[ExtractedFact]:
        """Read a fetched :class:`Document` and extract its located region."""
        report_bytes = document.read_report()
        report_sha256 = hashlib.sha256(report_bytes).hexdigest()
        parsed = parse_report(report_bytes)
        source = ExtractionSource(
            source_id=document.sha256,
            report_sha256=report_sha256,
            source_url=document.source_url,
            source_kind=document.kind,
            member=document.member,
            entity_lei=document.entity_identifier,
            entity_name=document.entity_name,
            country=document.country,
            reported_in_fy=document.fiscal_year,
            period_end=document.fiscal_period_end,
        )
        return self.extract(
            parsed,
            source=source,
            indicators=indicators,
            min_confidence=min_confidence,
            extracted_at=extracted_at,
        )


def extract_documents(
    documents: Sequence[Document],
    *,
    indicators: Sequence[str] = DEFAULT_INDICATORS,
    vocab_version: str = DEFAULT_VERSION,
    min_confidence: float = 0.0,
    extracted_at: datetime | None = None,
    progress: Callable[[int, int], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> ExtractionBatch:
    """Extract a corpus without aborting when one report is malformed."""
    if not documents or not indicators:
        return ExtractionBatch((), ())

    extractor = RulesExtractor(vocab_version)
    timestamp = extracted_at or datetime.now(UTC)
    facts: list[ExtractedFact] = []
    failures: list[ExtractionFailure] = []
    total = len(documents)
    for done, document in enumerate(documents, start=1):
        if cancel and cancel():
            raise InterruptedError("cancelled")
        try:
            document_facts = extractor.extract_document(
                document,
                indicators=indicators,
                min_confidence=min_confidence,
                extracted_at=timestamp,
            )
            facts.extend(document_facts)
        # This is the corpus isolation boundary: a broken package, parser bug,
        # or other per-document failure is data to report, not a batch abort.
        except Exception:
            logger.exception("Extraction failed for %s", document.source_url)
            failures.append(
                ExtractionFailure(
                    source_id=document.sha256,
                    source_url=document.source_url,
                    reason="an internal error occurred during extraction",
                )
            )
        if progress:
            progress(done, total)
    return ExtractionBatch(tuple(facts), tuple(failures))
