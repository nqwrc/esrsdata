"""Magnitude, locale, and unit normalisation tests for the rules backend."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from esrsdata.normalise import (
    NumberFormat,
    NumberParseError,
    find_units,
    infer_number_format,
    normalise_unit,
    parse_number,
)
from esrsdata.normalise.numbers import NUMBER_PATTERN, _unsigned, find_numbers


class TestDocumentLocale:
    def test_infers_decimal_comma_from_repeated_dot_groups(self) -> None:
        inferred = infer_number_format(
            "Scope 1 1.234.567 tCO2e; Scope 2 12.345,6 tCO2e; margin 2,5"
        )
        assert inferred.decimal_separator == ","
        assert inferred.confidence > 0.5
        assert parse_number("1.234.567", inferred) == 1_234_567
        assert parse_number("1234,5", inferred) == 1234.5

    def test_infers_decimal_point_from_repeated_comma_groups(self) -> None:
        inferred = infer_number_format("Scope 1 1,234,567 tCO2e; Scope 2 12,345.6 tCO2e; ratio 2.5")
        assert inferred.decimal_separator == "."
        assert inferred.confidence > 0.5
        assert parse_number("1,234,567", inferred) == 1_234_567
        assert parse_number("1234.5", inferred) == 1234.5

    def test_spaces_and_apostrophes_are_locale_neutral_grouping(self) -> None:
        inferred = infer_number_format("1 234 567 and 2\u202f345\u202f678")
        assert inferred.confidence == 0
        assert parse_number("1 234 567", inferred) == 1_234_567
        assert parse_number("2’345’678", inferred) == 2_345_678

    def test_parentheses_and_unicode_minus_are_preserved(self) -> None:
        dot = NumberFormat(".", 1.0, 1, 0)
        assert parse_number("(1,234.5)", dot) == -1234.5
        assert parse_number("−42", dot) == -42

    def test_malformed_grouping_is_rejected_instead_of_guessed(self) -> None:
        dot = NumberFormat(".", 1.0, 1, 0)
        with pytest.raises(NumberParseError, match="grouping"):
            parse_number("12,34,567", dot)

    def test_the_same_ambiguous_token_obeys_the_document(self) -> None:
        decimal_comma = NumberFormat(",", 1.0, 0, 3)
        decimal_point = NumberFormat(".", 1.0, 3, 0)
        assert parse_number("1.234", decimal_comma) == 1234
        assert parse_number("1.234", decimal_point) == 1.234


@pytest.mark.parametrize(
    ("surface", "raw_value", "canonical", "scale", "normalised"),
    [
        ("1.23 MtCO2e", 1.23, "t_CO2e", 6, 1_230_000),
        ("1,234 kt CO2-eq", 1234.0, "t_CO2e", 3, 1_234_000),
        ("1234,5 t CO2-eq", 1234.5, "t_CO2e", 0, 1234.5),
        ("10 tonnellate di CO2 equivalente", 10.0, "t_CO2e", 0, 10),
        ("10 Tonnen CO2-Äquivalent", 10.0, "t_CO2e", 0, 10),
        ("10 teq CO2", 10.0, "t_CO2e", 0, 10),
        ("10 kWh", 10.0, "MWh", -3, 0.01),
        ("10 GWh", 10.0, "MWh", 3, 10_000),
        ("10 TJ", 10.0, "GJ", 3, 10_000),
        ("106k MWh", 106.0, "MWh", 3, 106_000),
    ],
)
def test_unit_and_scale_lexicon(
    surface: str,
    raw_value: float,
    canonical: str,
    scale: int,
    normalised: float,
) -> None:
    unit = normalise_unit(surface)
    assert unit is not None
    assert unit.canonical_unit == canonical
    assert unit.scale == scale
    assert unit.apply(raw_value) == normalised


def test_unit_family_filter_prevents_cross_family_matches() -> None:
    assert normalise_unit("100 MWh", "ghg_emissions") is None
    assert normalise_unit("100 tCO2e", "energy") is None


def test_find_units_returns_exact_reported_surface_and_offsets() -> None:
    text = "Reported in tonnellate di CO2 equivalente and MWh."
    units = find_units(text)
    assert [text[unit.start : unit.end] for unit in units] == [unit.raw for unit in units]


@given(st.text())
def test_find_numbers_does_not_crash(text: str) -> None:
    find_numbers(text)


@given(st.text())
def test_find_numbers_matches_pattern(text: str) -> None:
    matches = find_numbers(text)
    for match in matches:
        assert NUMBER_PATTERN.fullmatch(match.group())


@given(st.text())
def test_unsigned_removes_signs_and_parens(text: str) -> None:
    result = _unsigned(text)
    # If the text was cleanly wrapped in parentheses, it should be unwrapped once.
    if text.startswith("(") and text.endswith(")") and len(text) >= 2:
        assert not (result == text)
    # If the text started with a sign, that sign should be stripped.
    if text.startswith(("-", "+", "\N{MINUS SIGN}", "\N{EN DASH}")):
        assert len(result) < len(text) or text == result


@given(st.text(), st.sampled_from([".", ","]))
def test_parse_number_does_not_crash_or_raises_expected_errors(text: str, sep: str) -> None:
    fmt = NumberFormat(sep, 1.0, 1, 1)  # type: ignore[arg-type]
    try:
        val = parse_number(text, fmt)
        assert isinstance(val, float)
    except NumberParseError:
        pass


@given(st.text())
def test_normalise_unit_does_not_crash(text: str) -> None:
    normalise_unit(text)


@given(st.text())
def test_find_units_does_not_crash(text: str) -> None:
    find_units(text)
