"""Unit and power-of-ten normalisation for the v0 climate concepts."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

__all__ = ["UnitFamily", "UnitMatch", "find_units", "normalise_unit"]

UnitFamily = Literal["ghg_emissions", "energy"]

_CO2 = r"(?:CO(?:2|₂))"
_EQUIVALENT = (
    r"(?:e\b|eq(?:uivalent|uivalente|uivalenti|\.?)?\b|"
    r"equiv(?:alent|alente|\.?)?\b|äquivalent\b|aequivalent\b|ekv\b)"
)
_MASS = r"(?:t|tonnes?|tons?|metric\s+tons?|tonnellat[ae]|tonnen)"

# Prefixes on tonnes and the surrounding scale words are handled separately so
# the returned raw surface remains exactly what the report printed.
_GHG_FORWARD = re.compile(
    rf"""
    (?:(?P<scale_word>thousand|thousands|million|millions|mio\.?|migliaia|milioni)\s+)?
    (?P<prefix>[kKmMgG])?\s*
    {_MASS}
    (?:\s+(?:of|di|de))?\s*
    {_CO2}
    (?:\s*[-‐‑‒–—]?\s*{_EQUIVALENT})?
    """,
    re.IGNORECASE | re.VERBOSE,
)
_GHG_REVERSED = re.compile(
    rf"""
    (?:(?P<scale_word>thousand|thousands|million|millions|mio\.?|migliaia|milioni)\s+)?
    (?P<prefix>[kKmMgG])?\s*
    {_MASS}\s*
    (?:eq(?:uivalent|uivalente|\.?)?|équivalent|equivalente|äquivalent)\s*
    {_CO2}
    """,
    re.IGNORECASE | re.VERBOSE,
)

_ENERGY = re.compile(
    r"""
    (?:(?P<scale_word>thousand|thousands|million|millions|mio\.?|migliaia|milioni|[kK])\s+)?
    (?P<unit>[kKmMgGtT]?(?:Wh|J))\b
    """,
    re.IGNORECASE | re.VERBOSE,
)

_WORD_SCALES = {
    "k": 3,
    "thousand": 3,
    "thousands": 3,
    "migliaia": 3,
    "million": 6,
    "millions": 6,
    "milioni": 6,
    "mio": 6,
    "mio.": 6,
}
_TONNE_PREFIX_SCALES = {"": 0, "k": 3, "m": 6, "g": 9}
_ENERGY_UNITS: dict[str, tuple[str, int]] = {
    "wh": ("MWh", -6),
    "kwh": ("MWh", -3),
    "mwh": ("MWh", 0),
    "gwh": ("MWh", 3),
    "twh": ("MWh", 6),
    "j": ("GJ", -9),
    "kj": ("GJ", -6),
    "mj": ("GJ", -3),
    "gj": ("GJ", 0),
    "tj": ("GJ", 3),
}


@dataclass(frozen=True)
class UnitMatch:
    """One recognised surface form and its canonical conversion."""

    raw: str
    canonical_unit: str
    scale: int
    family: UnitFamily
    start: int
    end: int
    confidence: float

    @property
    def multiplier(self) -> float:
        return float(10**self.scale)

    def apply(self, value: float) -> float:
        return value * self.multiplier


def _word_scale(value: str | None) -> int:
    if value is None:
        return 0
    return _WORD_SCALES[value.lower()]


def _is_overlapping(start: int, end: int, occupied: list[tuple[int, int]]) -> bool:
    return any(start < o_end and end > o_start for o_start, o_end in occupied)


def _ghg_matches(text: str) -> list[UnitMatch]:
    found: list[UnitMatch] = []
    occupied: list[tuple[int, int]] = []
    for pattern in (_GHG_REVERSED, _GHG_FORWARD):
        for match in pattern.finditer(text):
            if _is_overlapping(match.start(), match.end(), occupied):
                continue
            prefix = (match.group("prefix") or "").lower()
            scale = _word_scale(match.group("scale_word")) + _TONNE_PREFIX_SCALES[prefix]
            raw = match.group()
            # Plain CO2 is sometimes used as shorthand in GHG tables.  It is
            # accepted, but less confidently than an explicit equivalent unit.
            confidence = 1.0 if re.search(_EQUIVALENT, raw, re.IGNORECASE) else 0.82
            found.append(
                UnitMatch(
                    raw=raw,
                    canonical_unit="t_CO2e",
                    scale=scale,
                    family="ghg_emissions",
                    start=match.start(),
                    end=match.end(),
                    confidence=confidence,
                )
            )
            occupied.append((match.start(), match.end()))
    return found


def _energy_matches(text: str) -> list[UnitMatch]:
    found: list[UnitMatch] = []
    for match in _ENERGY.finditer(text):
        raw_unit = match.group("unit").lower()
        canonical, prefix_scale = _ENERGY_UNITS[raw_unit]
        scale = prefix_scale + _word_scale(match.group("scale_word"))
        found.append(
            UnitMatch(
                raw=match.group(),
                canonical_unit=canonical,
                scale=scale,
                family="energy",
                start=match.start(),
                end=match.end(),
                confidence=1.0,
            )
        )
    return found


def find_units(text: str, family: UnitFamily | None = None) -> list[UnitMatch]:
    """Find supported units, ordered by their position in the source text."""
    found: list[UnitMatch] = []
    if family in (None, "ghg_emissions"):
        found.extend(_ghg_matches(text))
    if family in (None, "energy"):
        found.extend(_energy_matches(text))
    return sorted(found, key=lambda match: (match.start, -(match.end - match.start)))


def normalise_unit(text: str, family: UnitFamily | None = None) -> UnitMatch | None:
    """Return the first supported unit in ``text``, if any."""
    matches = find_units(text, family)
    return matches[0] if matches else None
