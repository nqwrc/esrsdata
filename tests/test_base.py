"""Tests for the source-agnostic index schema and identifier handling."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from esrsdata.sources.base import (
    INDEX_SCHEMA,
    conform_index,
    empty_index,
    fiscal_year_of,
    identifier_scheme,
    is_valid_lei,
)

# Real LEIs observed in the filings.xbrl.org index. These are public identifiers
# of listed companies, and they are here to pin the ISO 7064 implementation
# against reality rather than against a hand-computed example.
REAL_LEIS = [
    "8156001A772766DCAA71",  # OVS SPA
    "81560052ACB913425086",  # Vincenzo Zucchi SpA
    "8156000B22320A2F5365",  # Beghelli SpA
]


class TestLeiValidation:
    @pytest.mark.parametrize("lei", REAL_LEIS)
    def test_is_valid_lei_with_known_good_leis_returns_true(self, lei: str) -> None:
        """Test that is_valid_lei returns True for known, valid Legal Entity Identifiers."""
        assert is_valid_lei(lei)

    def test_is_valid_lei_with_wrong_check_digits_returns_false(self) -> None:
        """Test that is_valid_lei returns False when the check digits are mathematically incorrect."""
        # Same code, check digits incremented: structurally a LEI, arithmetically not.
        assert not is_valid_lei("8156001A772766DCAA72")

    @pytest.mark.parametrize(
        "code",
        [
            "",
            "32033791",  # Ukrainian EDRPOU, which shares the field with LEIs
            "8156001A772766DCAA7",  # 19 chars
            "8156001A772766DCAA711",  # 21 chars
            "8156001a772766dcaa71",  # lowercase
            "8156001A772766DCAAAA",  # check digits must be numeric
        ],
    )
    def test_is_valid_lei_with_malformed_codes_returns_false(self, code: str) -> None:
        """Test that is_valid_lei returns False for codes of wrong length, empty strings, lowercase characters, or non-numeric check digits."""
        assert not is_valid_lei(code)

    def test_identifier_scheme_with_various_codes_returns_correct_scheme(self) -> None:
        """Test that identifier_scheme correctly classifies a LEI as 'lei', a non-LEI as 'other', and empty/None as 'none'."""
        assert identifier_scheme(REAL_LEIS[0]) == "lei"
        assert identifier_scheme("32033791") == "other"
        assert identifier_scheme(None) == "none"
        assert identifier_scheme("") == "none"


class TestFiscalYear:
    @pytest.mark.parametrize(
        ("period_end", "expected"),
        [
            (date(2025, 12, 31), 2025),  # the common case
            (date(2026, 3, 31), 2025),  # March year-end covers mostly 2025
            (date(2026, 6, 30), 2025),  # July-June year, mostly 2025
            (date(2025, 7, 31), 2025),  # August-July year, mostly 2025
            (date(2026, 1, 31), 2025),  # February-January year, mostly 2025
            (None, None),
        ],
    )
    def test_fiscal_year_of_with_various_period_ends_returns_year_with_most_months(
        self, period_end: date | None, expected: int | None
    ) -> None:
        """Test that fiscal_year_of returns the calendar year containing the majority of the fiscal period's months, or None if input is None."""
        assert fiscal_year_of(period_end) == expected

    def test_fiscal_year_of_with_june_and_july_period_ends_returns_previous_and_current_year_respectively(
        self,
    ) -> None:
        """Test that fiscal_year_of correctly handles the boundary condition where June 30 belongs to the previous year and July 1 belongs to the current year."""
        # Deliberately pinned: a period ending 30 June belongs to the previous
        # year, one ending 1 July to its own. Changing this silently would
        # misalign every cross-company comparison built on the output.
        assert fiscal_year_of(date(2026, 6, 30)) == 2025
        assert fiscal_year_of(date(2026, 7, 1)) == 2026


class TestIndexFrame:
    def test_empty_index_without_data_returns_empty_dataframe_with_full_schema(self) -> None:
        """Test that empty_index returns a DataFrame with 0 rows and columns matching the INDEX_SCHEMA."""
        frame = empty_index()
        assert list(frame.columns) == list(INDEX_SCHEMA)
        assert len(frame) == 0

    def test_conform_index_with_missing_columns_returns_dataframe_with_missing_columns_filled(
        self,
    ) -> None:
        """Test that conform_index fills in any columns from INDEX_SCHEMA that are missing in the input data."""
        frame = conform_index([{"filing_id": "x:1", "country": "IT"}])
        assert list(frame.columns) == list(INDEX_SCHEMA)
        assert frame.loc[0, "country"] == "IT"
        assert pd.isna(frame.loc[0, "entity_name"])

    def test_conform_index_with_unknown_columns_returns_dataframe_without_unknown_columns(
        self,
    ) -> None:
        """Test that conform_index drops any columns in the input data that are not defined in INDEX_SCHEMA."""
        frame = conform_index([{"filing_id": "x:1", "not_in_schema": 42}])
        assert "not_in_schema" not in frame.columns

    def test_conform_index_with_valid_data_returns_dataframe_with_correct_dtypes(self) -> None:
        """Test that conform_index casts all columns to the data types defined in INDEX_SCHEMA."""
        frame = conform_index(
            [
                {
                    "filing_id": "x:1",
                    "fiscal_period_end": date(2025, 12, 31),
                    "fiscal_year": 2025,
                    "error_count": 0,
                    "period_dates_agree": True,
                }
            ]
        )
        for column, dtype in INDEX_SCHEMA.items():
            assert frame[column].dtype == dtype, column
