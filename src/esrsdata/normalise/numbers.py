"""Document-level locale inference and strict parsing of report numbers.

European reports routinely mix languages but are internally consistent about
number formatting.  The important decision therefore happens once per
document, using every unambiguous separator pattern as evidence.  Individual
tokens are parsed against that decision; they do not get to reinterpret a
separator opportunistically and create a silent 1,000x error.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal

__all__ = [
    "NUMBER_PATTERN",
    "NumberFormat",
    "NumberParseError",
    "find_numbers",
    "infer_number_format",
    "parse_number",
]

DecimalSeparator = Literal[".", ","]

# A space or apostrophe is admitted only before a three-digit group.  This keeps
# "2024 2025" as two tokens while retaining "1 234 567" as one.
NUMBER_PATTERN = re.compile(
    r"(?<![\w])"
    r"[-+\N{MINUS SIGN}\N{EN DASH}]?"
    r"\(?"
    r"(?:"
    r"\d{1,3}(?:[ \N{NO-BREAK SPACE}\N{NARROW NO-BREAK SPACE}'’]\d{3})+"
    r"(?:[.,]\d+)?"
    r"|"
    r"\d+(?:[.,]\d+)*"
    r")"
    r"\)?"
    r"(?![\w])"
)

_SPACE_GROUPS = re.compile(r"^\d{1,3}(?:[ '’]\d{3})+(?:[.,]\d+)?$")
_SIGN = re.compile(r"^[-+\N{MINUS SIGN}\N{EN DASH}]")


class NumberParseError(ValueError):
    """A token cannot be interpreted safely under the document convention."""


@dataclass(frozen=True)
class NumberFormat:
    """The decimal convention inferred from all usable numbers in a document."""

    decimal_separator: DecimalSeparator
    confidence: float
    decimal_point_evidence: int
    decimal_comma_evidence: int

    @property
    def thousands_separator(self) -> str:
        return "," if self.decimal_separator == "." else "."


def find_numbers(text: str) -> list[re.Match[str]]:
    """Return number-like tokens with source-relative spans."""
    return list(NUMBER_PATTERN.finditer(text))


def _unsigned(token: str) -> str:
    cleaned = (
        token.strip().replace("\N{NO-BREAK SPACE}", " ").replace("\N{NARROW NO-BREAK SPACE}", " ")
    )
    cleaned = _SIGN.sub("", cleaned)
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = cleaned[1:-1]
    return cleaned


def _separator_evidence(token: str) -> tuple[int, int]:
    """Return ``(decimal-point, decimal-comma)`` evidence weights."""
    token = _unsigned(token).replace(" ", "").replace("'", "").replace("’", "")
    dots = token.count(".")
    commas = token.count(",")
    if not (dots or commas):
        return 0, 0

    # Mixed punctuation is decisive: the last separator is the decimal mark.
    if dots and commas:
        return (4, 0) if token.rfind(".") > token.rfind(",") else (0, 4)

    separator = "." if dots else ","
    parts = token.split(separator)
    count = dots or commas
    if count > 1:
        # Repeated three-digit groups are thousands separators and therefore
        # evidence for the opposite decimal convention.
        if all(len(part) == 3 for part in parts[1:]):
            return (0, 3) if separator == "." else (3, 0)
        return (2, 0) if separator == "." else (0, 2)

    digits_after = len(parts[1])
    if digits_after in (1, 2):
        return (2, 0) if separator == "." else (0, 2)
    if digits_after == 3 and 1 <= len(parts[0]) <= 3:
        return (0, 1) if separator == "." else (1, 0)
    return (1, 0) if separator == "." else (0, 1)


def infer_number_format(text: str) -> NumberFormat:
    """Infer the decimal convention from majority evidence in ``text``.

    Space-grouped integers are neutral because they work in both conventions.
    When the document supplies no punctuation evidence, decimal point is the
    deterministic fallback and confidence is zero; callers can lower extraction
    confidence accordingly.
    """
    point = 0
    comma = 0
    for match in find_numbers(text):
        point_delta, comma_delta = _separator_evidence(match.group())
        point += point_delta
        comma += comma_delta

    total = point + comma
    separator: DecimalSeparator = "," if comma > point else "."
    confidence = abs(point - comma) / total if total else 0.0
    return NumberFormat(
        decimal_separator=separator,
        confidence=confidence,
        decimal_point_evidence=point,
        decimal_comma_evidence=comma,
    )


def _validate_grouping(integer: str, separator: str) -> None:
    if separator not in integer:
        return
    groups = integer.split(separator)
    if not (1 <= len(groups[0]) <= 3 and all(len(group) == 3 for group in groups[1:])):
        raise NumberParseError(f"invalid thousands grouping in {integer!r}")


def parse_number(raw: str, number_format: NumberFormat) -> float:
    """Parse one printed number under a previously inferred convention.

    Parentheses and Unicode minus signs are supported.  Malformed or
    convention-incompatible groupings raise :class:`NumberParseError`; guessing
    would turn a visible extraction miss into an invisible magnitude error.
    """
    token = raw.strip().replace("\N{NO-BREAK SPACE}", " ").replace("\N{NARROW NO-BREAK SPACE}", " ")
    negative_parentheses = token.startswith("(") and token.endswith(")")
    if negative_parentheses:
        token = token[1:-1].strip()

    negative_sign = token.startswith(("-", "\N{MINUS SIGN}", "\N{EN DASH}"))
    if negative_sign or token.startswith("+"):
        token = token[1:].strip()
    if not (token and any(character.isdigit() for character in token)):
        raise NumberParseError(f"not a number: {raw!r}")

    token = token.replace("'", " ").replace("’", " ")
    if " " in token:
        if not _SPACE_GROUPS.fullmatch(token):
            raise NumberParseError(f"invalid space grouping in {raw!r}")
        token = token.replace(" ", "")

    decimal = number_format.decimal_separator
    thousands = number_format.thousands_separator
    if token.count(decimal) > 1:
        raise NumberParseError(f"multiple decimal separators in {raw!r} under decimal {decimal!r}")

    if decimal in token:
        integer, fraction = token.split(decimal)
    else:
        integer, fraction = token, None
    _validate_grouping(integer, thousands)
    integer = integer.replace(thousands, "")

    if fraction is not None:
        if thousands in fraction or not fraction.isdigit():
            raise NumberParseError(f"invalid fractional part in {raw!r}")
        canonical = f"{integer}.{fraction}"
    else:
        canonical = integer

    try:
        value = Decimal(canonical)
    except InvalidOperation as exc:
        raise NumberParseError(f"cannot parse {raw!r}") from exc
    if negative_parentheses or negative_sign:
        value = -value
    return float(value)
