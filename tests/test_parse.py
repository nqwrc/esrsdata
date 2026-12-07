"""Tests for parser utilities."""

from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

from esrsdata._parse import parse_date, parse_datetime, parse_int, parse_str


class TestParseStr:
    def test_valid_strings(self) -> None:
        assert parse_str("hello") == "hello"
        assert parse_str("  whitespace  ") == "  whitespace  "
        assert parse_str("🚀 unicode") == "🚀 unicode"

    def test_empty_string(self) -> None:
        assert parse_str("") is None

    def test_non_strings(self) -> None:
        assert parse_str(None) is None
        assert parse_str(123) is None
        assert parse_str(12.3) is None
        assert parse_str(True) is None
        assert parse_str(["hello"]) is None
        assert parse_str({"hello": "world"}) is None


class TestParseInt:
    def test_valid_ints(self) -> None:
        assert parse_int(42) == 42
        assert parse_int(-1) == -1
        assert parse_int(0) == 0

    def test_castable_values(self) -> None:
        assert parse_int("42") == 42
        assert parse_int("-1") == -1
        assert parse_int(42.0) == 42
        assert parse_int(42.9) == 42  # int() truncates

    def test_nulls(self) -> None:
        assert parse_int(None) is None
        assert parse_int(pd.NA) is None
        assert parse_int(pd.NaT) is None
        assert parse_int(np.nan) is None
        assert parse_int(float("nan")) is None

    def test_invalid_types_raise(self) -> None:
        with pytest.raises(ValueError):
            parse_int("not an int")
        with pytest.raises(ValueError):
            parse_int("")


class TestParseDate:
    def test_valid_dates(self) -> None:
        dt = date(2023, 1, 1)
        assert parse_date(dt) == dt

    def test_valid_iso_strings(self) -> None:
        assert parse_date("2023-01-01") == date(2023, 1, 1)
        assert parse_date("2023-01-01T12:30:00") == date(2023, 1, 1)
        assert parse_date("2023-01-01T12:30:00Z") == date(2023, 1, 1)

    def test_pandas_timestamps(self) -> None:
        # pd.Timestamp is a subclass of datetime, which is a subclass of date.
        # parse_date returns the object itself if isinstance(value, date) and not a string.
        # This means parse_date(pd.Timestamp) returns the pd.Timestamp.
        ts = pd.Timestamp("2023-01-01")
        assert parse_date(ts) is ts

    def test_python_datetime(self) -> None:
        dt = datetime(2023, 1, 1, 12, 0)
        assert parse_date(dt) is dt

    def test_nulls_and_empty(self) -> None:
        assert parse_date(None) is None
        assert parse_date(pd.NA) is None
        assert parse_date(pd.NaT) is None
        assert parse_date(np.nan) is None
        assert parse_date("") is None

    def test_invalid_strings_return_none(self) -> None:
        assert parse_date("not a date") is None
        assert parse_date("2023-13-01") is None
        assert (
            parse_date("2023") is None
        )  # pd.Timestamp parses this, but string check catches it first in _parse.py and [:10] is "2023" which is invalid isoformat for date


class TestParseDatetime:
    def test_valid_iso_strings(self) -> None:
        expected = datetime(2023, 1, 1, 12, 30)
        assert parse_datetime("2023-01-01T12:30:00") == expected
        assert parse_datetime("2023-01-01 12:30:00") == expected

    def test_nulls_and_empty(self) -> None:
        assert parse_datetime(None) is None
        assert parse_datetime("") is None

    def test_non_string_returns_none(self) -> None:
        assert parse_datetime(date(2023, 1, 1)) is None
        assert parse_datetime(datetime(2023, 1, 1)) is None
        assert parse_datetime(pd.Timestamp("2023-01-01")) is None
        assert parse_datetime(1672531200) is None

    def test_invalid_strings_return_none(self) -> None:
        assert parse_datetime("not a datetime") is None
        assert parse_datetime("2023-13-01T12:00:00") is None

    def test_pandas_timestamps_fallback(self) -> None:
        assert parse_date(1672531200000000000) == pd.Timestamp(1672531200000000000).date()
