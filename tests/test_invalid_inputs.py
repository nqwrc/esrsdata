from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import MagicMock

import pandas as pd
import pytest

from esrsdata import extract, fetch, search
from esrsdata.corpus.store import CorpusStore
from esrsdata.extract.base import ExtractedFact, ExtractionSource, Provenance


def test_search_invalid() -> None:
    with pytest.raises(ValueError, match="limit must be positive"):
        search(limit=0)
    with pytest.raises(ValueError, match="limit must be positive"):
        search(limit=-1)

    with pytest.raises(ValueError, match="1899 is not a valid fiscal year"):
        search(fiscal_year=1899)
    with pytest.raises(ValueError, match="2201 is not a valid fiscal year"):
        search(fiscal_year=2201)

    with pytest.raises(ValueError, match="'I' is not a valid ISO 3166-1 alpha-2 country code"):
        search(country="I")
    with pytest.raises(ValueError, match="'12' is not a valid ISO 3166-1 alpha-2 country code"):
        search(country="12")

    with pytest.raises(ValueError, match="'invalid_lei' is not a valid LEI"):
        search(lei="invalid_lei")

    with pytest.raises(ValueError, match="unknown source 'invalid'"):
        search(source="invalid")


def test_fetch_invalid() -> None:
    with pytest.raises(ValueError, match="max_workers must be positive"):
        fetch(pd.DataFrame(), max_workers=0)
    with pytest.raises(ValueError, match="max_workers must be positive"):
        fetch(pd.DataFrame(), max_workers=-1)


def test_extract_invalid() -> None:
    with pytest.raises(ValueError, match=r"min_confidence must be between 0\.0 and 1\.0"):
        extract([], min_confidence=-0.1)
    with pytest.raises(ValueError, match=r"min_confidence must be between 0\.0 and 1\.0"):
        extract([], min_confidence=1.1)

    with pytest.raises(ValueError, match="only the deterministic 'rules' backend is implemented"):
        extract([], backend="invalid")

    with pytest.raises(
        ValueError, match="model is only valid for an LLM backend, which is not implemented"
    ):
        extract([], model="gpt-4")


def test_extraction_source_invalid() -> None:
    with pytest.raises(
        ValueError, match="source_id must be a lowercase hexadecimal SHA-256 digest"
    ):
        ExtractionSource(
            source_id="invalid", report_sha256="invalid", source_url="url", reported_in_fy=2024
        )

    valid_sha256 = "a" * 64
    with pytest.raises(
        ValueError, match="report_sha256 must be a lowercase hexadecimal SHA-256 digest"
    ):
        ExtractionSource(
            source_id=valid_sha256, report_sha256="invalid", source_url="url", reported_in_fy=2024
        )

    with pytest.raises(ValueError, match="reported_in_fy is outside the supported range"):
        ExtractionSource(
            source_id=valid_sha256,
            report_sha256=valid_sha256,
            source_url="url",
            reported_in_fy=1899,
        )


def test_provenance_invalid() -> None:
    valid_sha256 = "a" * 64
    with pytest.raises(ValueError, match="xpath must be absolute"):
        Provenance(
            source_id=valid_sha256,
            report_sha256=valid_sha256,
            source_url="url",
            source_kind="kind",
            xpath="relative/path",
            char_start=0,
            char_end=10,
            snippet="test",
            snippet_start=0,
            snippet_end=10,
        )

    with pytest.raises(ValueError, match="value and snippet character offsets are inconsistent"):
        Provenance(
            source_id=valid_sha256,
            report_sha256=valid_sha256,
            source_url="url",
            source_kind="kind",
            xpath="/absolute/path",
            snippet="test",
            snippet_start=5,
            snippet_end=10,
            char_start=2,
            char_end=10,
        )

    with pytest.raises(ValueError, match="snippet length does not match its character offsets"):
        Provenance(
            source_id=valid_sha256,
            report_sha256=valid_sha256,
            source_url="url",
            source_kind="kind",
            xpath="/absolute/path",
            snippet="tes",  # length 3, not 10
            snippet_start=0,
            snippet_end=10,
            char_start=0,
            char_end=10,
        )


def test_extracted_fact_invalid() -> None:
    valid_date = datetime(2023, 1, 1, tzinfo=UTC)
    mock_prov = MagicMock()

    with pytest.raises(ValueError, match="fact value must be finite"):
        ExtractedFact(
            concept="c",
            concept_label="l",
            value=float("inf"),
            value_raw="1",
            unit="u",
            unit_raw="u",
            scale=0,
            basis="unknown",
            fiscal_year=2023,
            reported_in_fy=2023,
            period_start=None,
            period_end=None,
            provenance=mock_prov,
            extraction_method="regex",
            confidence=1.0,
            corroboration_count=1,
            extractor_version="v",
            extracted_at=valid_date,
            dimensions=(),
        )

    with pytest.raises(ValueError, match="confidence must be between zero and one"):
        ExtractedFact(
            concept="c",
            concept_label="l",
            value=1.0,
            value_raw="1",
            unit="u",
            unit_raw="u",
            scale=0,
            basis="unknown",
            fiscal_year=2023,
            reported_in_fy=2023,
            period_start=None,
            period_end=None,
            provenance=mock_prov,
            extraction_method="regex",
            confidence=2.0,
            corroboration_count=1,
            extractor_version="v",
            extracted_at=valid_date,
            dimensions=(),
        )

    with pytest.raises(ValueError, match="corroboration_count must be positive"):
        ExtractedFact(
            concept="c",
            concept_label="l",
            value=1.0,
            value_raw="1",
            unit="u",
            unit_raw="u",
            scale=0,
            basis="unknown",
            fiscal_year=2023,
            reported_in_fy=2023,
            period_start=None,
            period_end=None,
            provenance=mock_prov,
            extraction_method="regex",
            confidence=1.0,
            corroboration_count=0,
            extractor_version="v",
            extracted_at=valid_date,
            dimensions=(),
        )

    with pytest.raises(ValueError, match="extracted_at must be timezone-aware"):
        ExtractedFact(
            concept="c",
            concept_label="l",
            value=1.0,
            value_raw="1",
            unit="u",
            unit_raw="u",
            scale=0,
            basis="unknown",
            fiscal_year=2023,
            reported_in_fy=2023,
            period_start=None,
            period_end=None,
            provenance=mock_prov,
            extraction_method="regex",
            confidence=1.0,
            corroboration_count=1,
            extractor_version="v",
            extracted_at=datetime(2023, 1, 1),
            dimensions=(),
        )

    with pytest.raises(ValueError, match="dimensions must be sorted for stable de-duplication"):
        ExtractedFact(
            concept="c",
            concept_label="l",
            value=1.0,
            value_raw="1",
            unit="u",
            unit_raw="u",
            scale=0,
            basis="unknown",
            fiscal_year=2023,
            reported_in_fy=2023,
            period_start=None,
            period_end=None,
            provenance=mock_prov,
            extraction_method="regex",
            confidence=1.0,
            corroboration_count=1,
            extractor_version="v",
            extracted_at=valid_date,
            dimensions=(("b", "2"), ("a", "1")),
        )


def test_corpus_store_invalid() -> None:
    store = CorpusStore()

    with pytest.raises(ValueError, match="digest must be a string, not int"):
        # The rejection of a non-string digest is the behaviour under test, so
        # the wrong type is passed on purpose.
        store.path_for(123)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="digest must be at least 4 characters long"):
        store.path_for("123")

    with pytest.raises(ValueError, match="digest is too long"):
        store.path_for("a" * 129)
