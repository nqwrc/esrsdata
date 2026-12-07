"""Recovering visual geometry from PDF-derived filings.

Measured on the corpus: twelve of nineteen filings that name a GHG Scope contain
no ``<table>`` markup at all. Their emissions figures sit in a flat run of
positioned ``<div>`` elements produced by a PDF-to-HTML converter, and the
apparent table a reader sees exists only visually. See `docs/corpus-structure.md`.

Those elements carry no inline coordinates. They carry class tokens whose values
live in the document's own stylesheet:

    class="t m0 xbd h34 y46c ff4 fs25 fc0 sc0 ls7d ws0"

    .xbd { left: 103.956150px }
    .y46c { bottom: 639.573450px }
    .h34 { height: 21.118400px }
    .fs25 { font-size: 26.800000px }

One filing in the sample defines 14,192 vertical position classes in a 931 KB
stylesheet, so this is the primary layout channel, not an edge case. Resolving it
is what makes rows and columns recoverable in that half of the corpus: cluster on
the vertical coordinate for rows, on the horizontal one for columns.

This module only *reads* geometry. It changes nothing about provenance - XPaths
and character offsets are produced exactly as before, and a block whose classes
do not resolve simply carries no layout.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

__all__ = ["Layout", "StyleRule", "StyleTable", "page_key", "parse_stylesheet", "resolve"]

#: A page container: the second nesting level under ``body`` in the converters
#: seen in this corpus, e.g. ``/html/body/div[1]/div[20]/...``.
_PAGE = re.compile(r"^(/html/body/\w+(?:\[\d+\])?/\w+(?:\[\d+\])?)")

#: One CSS rule with a single class selector. Converters emit one class per
#: property, minified, so anything more elaborate is not worth parsing.
_RULE = re.compile(r"\.(?P<name>[A-Za-z_][\w-]*)\s*\{(?P<body>[^}]*)\}")

_PROPERTIES = ("left", "right", "top", "bottom", "height", "font-size")
_DECLARATION = re.compile(
    rf"(?<![\w-])(?P<prop>{'|'.join(_PROPERTIES)})\s*:\s*(?P<value>-?[\d.]+)(?P<unit>px|pt|em|rem)?",
    re.IGNORECASE,
)

#: CSS points to pixels. Converters mix the two and a clustering step cannot
#: compare them, so everything is normalised to px at parse time.
_PT_TO_PX = 96.0 / 72.0


@dataclass(frozen=True)
class Layout:
    """Where a block sits on the rendered page, in CSS pixels.

    Every field is optional because a document may declare any subset. A block
    with no resolvable class carries no ``Layout`` at all rather than a hollow
    one, so ``block.layout is None`` distinguishes "no geometry in this document"
    from "geometry present but this property absent".
    """

    left: float | None = None
    top: float | None = None
    bottom: float | None = None
    height: float | None = None
    font_size: float | None = None

    @property
    def vertical(self) -> float | None:
        """A single scalar for row clustering.

        ``bottom`` is preferred because that is what the converters in this
        corpus emit; ``top`` is the fallback. Do not mix the two across
        documents - they run in opposite directions - but within one document
        the convention is consistent.
        """
        return self.bottom if self.bottom is not None else self.top

    @property
    def is_empty(self) -> bool:
        return all(
            value is None
            for value in (self.left, self.top, self.bottom, self.height, self.font_size)
        )


@dataclass(frozen=True)
class StyleRule:
    """One class's declarations, each tagged with where it appeared in the sheet.

    The ordinal is what makes the cascade work. An element carries many classes
    and any of them may set the same property; CSS resolves that by document
    order, not by the order the classes happen to appear in the attribute.
    """

    #: property name -> (value in px, definition ordinal)
    declarations: Mapping[str, tuple[float, int]]

    def _value(self, prop: str) -> float | None:
        found = self.declarations.get(prop)
        return found[0] if found else None

    @property
    def left(self) -> float | None:
        return self._value("left")

    @property
    def top(self) -> float | None:
        return self._value("top")

    @property
    def bottom(self) -> float | None:
        return self._value("bottom")

    @property
    def height(self) -> float | None:
        return self._value("height")

    @property
    def font_size(self) -> float | None:
        return self._value("font-size")


#: Class name -> its declarations.
StyleTable = dict[str, StyleRule]


def page_key(xpath: str) -> str:
    """The page a block belongs to, derived from its XPath.

    **Coordinates are page-relative, and this is not optional knowledge.** Each
    page is its own positioned container and ``bottom`` is measured inside it, so
    the same value recurs on every page. Clustering on the coordinate alone
    silently merges rows from unrelated pages - one document produced lines
    mixing an emissions table with a governance paragraph twelve pages away.
    Always group by ``(page_key, vertical)``.

    Returns ``""`` when the shape is unfamiliar, which callers should treat as a
    single page rather than as an error.
    """
    match = _PAGE.match(xpath)
    return match.group(1) if match else ""


def _to_px(value: float, unit: str | None) -> float:
    return value * _PT_TO_PX if unit and unit.lower() == "pt" else value


def parse_stylesheet(css: str) -> StyleTable:
    """Build a class-to-geometry table from a document's stylesheet text.

    Later definitions win, matching CSS cascade for rules of equal specificity.
    Properties other than position, size and font size are ignored: nothing else
    is needed to reconstruct rows, and parsing them would cost time on
    stylesheets approaching a megabyte.
    """
    table: StyleTable = {}
    for ordinal, rule in enumerate(_RULE.finditer(css)):
        found: dict[str, tuple[float, int]] = {}
        for declaration in _DECLARATION.finditer(rule.group("body")):
            try:
                value = float(declaration.group("value"))
            except ValueError:  # pragma: no cover - regex already constrains this
                continue
            found[declaration.group("prop").lower()] = (
                _to_px(value, declaration.group("unit")),
                ordinal,
            )
        if not found:
            continue
        name = rule.group("name")
        previous = table.get(name)
        merged = dict(previous.declarations) if previous else {}
        merged.update(found)
        table[name] = StyleRule(declarations=merged)
    return table


def resolve(class_attribute: str | None, table: StyleTable) -> Layout | None:
    """Merge the declarations of every class on an element, later rules winning.

    The cascade matters and an earlier version got it wrong. Converters emit
    class lists like ``t m0 x1 h2 y1 ff1 fs0`` where the leading utility class
    ``.t`` sets ``font-size: 1px`` and the trailing ``.fs0`` sets the real size.
    Taking the first class that mentions a property resolved **every** block in
    two filings to ``font_size = 1.0`` - 2,333 blocks and 1,476 blocks, one
    distinct value between them - which silently destroyed the field rather than
    leaving it absent. Resolving by definition order, as CSS does for rules of
    equal specificity, fixes it for every property at once.
    """
    if not (class_attribute and table):
        return None

    winners: dict[str, tuple[float, int]] = {}
    for token in class_attribute.split():
        rule = table.get(token)
        if rule is None:
            continue
        for prop, candidate in rule.declarations.items():
            current = winners.get(prop)
            if current is None or candidate[1] >= current[1]:
                winners[prop] = candidate

    if not winners:
        return None
    return Layout(
        left=winners["left"][0] if "left" in winners else None,
        top=winners["top"][0] if "top" in winners else None,
        bottom=winners["bottom"][0] if "bottom" in winners else None,
        height=winners["height"][0] if "height" in winners else None,
        font_size=winners["font-size"][0] if "font-size" in winners else None,
    )
