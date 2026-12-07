"""Make the gold set a human task instead of a forensic one.

The worksheet asks an annotator for six things per present fact, and two of them
cannot be produced by hand:

* ``xpath`` must be an absolute path that addresses a parsed text block, and
  :func:`evaluate_gold.verify_provenance` looks it up in the parsed document;
* ``snippet`` must appear verbatim at that path, and must contain
  ``value_reported`` as a literal substring.

Nobody can write ``/html/body/div[3]/div[17]/table[2]/tr[5]/td[3]`` correctly
fifty times from a rendered page. So the human supplies the judgement - *which*
number is the reported figure, or that there is none - and this tool supplies
the mechanics, reading the anchor straight off the block the human pointed at.

**On not contaminating the labels.** A gold set produced with help from the
system under test measures the system against itself. Two rules keep that from
happening here, and both are load-bearing:

* Candidates are shown in **document order only**. Nothing is ranked, scored,
  filtered or highlighted by the extractor's rules, and the tool never indicates
  which block the extractor would choose.
* The tool never proposes a *label*. It proposes a canonical decimal for a
  string the human already typed, which is arithmetic rather than judgement, and
  even that must be confirmed.

Searching with ``/scope 1`` is the annotator using Ctrl-F, not the extractor
voting. What the extractor actually decides - whether a number in that
neighbourhood is a reported figure or a 2030 target - is exactly what the tool
declines to touch. Table structure comes from a local reading of the XPaths
rather than from `extract.tables`, and no header rule is applied at all.

**One shared component, named rather than hidden.** `scale_proposal` calls
`normalise.units.normalise_unit`, and `extract.rules` calls `find_units` from
that same module. So the power-of-ten table that turns ``kt CO2e`` into tonnes
is common to the gold set and to the system the gold set exists to measure. A
bug in it would be encoded on both sides and the extractor would score correct
on a shared mistake.

The channel is narrow and checkpointed rather than closed: it only bites where a
printed unit is not already the canonical one, the scaling is printed in full
before it is accepted (``kt CO2e is 10^3 tCO2e: 12.3 -> 12300``), and the
annotator can type a different figure. It is left shared because a second
implementation would have to be maintained and could diverge silently, which is
a worse failure than a disclosed dependency. It belongs in the limitations of
anything published from this gold set.

**A known limit of the format.** An anchor is one block. In markup filings a
block is a whole cell, so the snippet carries its own context. In PDF-derived
filings a number is frequently its own block, so the snippet is the bare figure
and the surrounding line survives only in ``notes``. That is a weakness of the
one-xpath contract rather than of the annotation, and it is recorded rather than
hidden.

Usage:

    python scripts/annotate_gold.py data/evaluation/fy2024_2025_gold_working.csv \
        --documents data/documents.parquet --annotator "Your Name"

Progress is written after every decision, so quitting and resuming is safe.
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import sys
import unicodedata
import zipfile
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TextIO

from esrsdata.documents import Block, parse_report
from esrsdata.normalise.units import UnitFamily, normalise_unit

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.evaluate_gold import (
    CANONICAL_UNITS,
    GOLD_COLUMNS,
    TARGET_CONCEPTS,
    GoldEvaluationError,
    document_records,
    read_csv_rows,
    read_report,
    validate_gold_rows,
    verify_provenance,
)

#: Rows shown per screen. Small enough to read in one glance on a laptop.
PAGE = 24

#: What filings put between digit groups: space, no-break space, figure
#: space, narrow no-break space, thin space, and the three apostrophes.
#: Written as code points because four of these are indistinguishable from a
#: plain space in a source listing, and a reader has to see which are here.
_GROUPING = (0x20, 0xA0, 0x2007, 0x202F, 0x2009, 0x27, 0x2019, 0x60)
_SPACES = "".join(chr(code) for code in _GROUPING)

#: Hyphen-minus, true minus, en dash. Filings use all three for a negative.
_MINUS = "".join(chr(code) for code in (0x2D, 0x2212, 0x2013))

#: Typed alone at any prompt inside an anchor, abandons it and writes
#: nothing. Before this the only escape past the value prompt was Ctrl-C,
#: which ends the whole session - and an empty line at the canonical prompt
#: *accepts* rather than cancels, so there was no way back at all.
ABORT = "!"

_DIGITS = re.compile(r"\d")
_WHITESPACE = re.compile(r"\s+")


def flatten(text: str) -> str:
    """Collapse every run of whitespace to one space.

    Load-bearing, not cosmetic. Glaston writes ``Scope`` and its digit either
    side of a newline - all 68 occurrences - so a literal search for
    ``scope 1`` finds nothing in a filing that reports it on every page. An
    annotator would read that as "not disclosed", and the gold set would record
    the tool's blind spot as ground truth, inflating recall on exactly the
    filings the extractor also finds hardest.

    A newline also breaks the pager: a block containing one spills onto a second
    screen line and the ordinals stop matching what the reader is counting.
    """
    return _WHITESPACE.sub(" ", text).strip()


def fold(text: str) -> str:
    """Text as a *search* should see it: compatibility-normalised, then flattened.

    Separate from :func:`flatten`, and it has to stay separate. Five of the ten
    gold-set filings carry glyphs a PDF converter substituted for ordinary
    characters, and the two kinds must be told apart.

    *Ligatures are decodable.* AB "KN Energies" writes ``fi`` as U+FB01 in 43
    blocks and ``fl`` as U+FB02 in 15; SKAGI writes ``ff`` as U+FB00. A literal
    search for a word containing one finds nothing in a filing that prints it on
    the page - the same failure as Glaston's newline, and it ends the same way,
    with an annotator recording "not disclosed" about text that is there. NFKC
    maps them back to their letters, which is what this adds over `flatten`.

    *Private-use glyphs are not decodable.* Bunker Holding's section headings
    write their ``1`` as U+E61F, whose meaning lives in the embedded font's cmap
    and nowhere else; SKAGI and Petrol use others. NFKC leaves them untouched,
    which is correct - inferring a digit from a private codepoint would be
    inventing text. :func:`undecodable` counts them instead, so the tool can say
    the search cannot reach that text rather than let it read as absent.

    **Never fold where character positions matter.** NFKC changes length: one
    U+FB01 becomes two characters. Folding inside :func:`locate_reported` would
    slide the index map and store a ``value_reported`` that is not the substring
    the annotator pointed at, while every downstream check still passed. That is
    why the flattening and the folding are two functions and not one.
    """
    return flatten(unicodedata.normalize("NFKC", text))


def undecodable(text: str) -> int:
    """How many private-use characters the text carries.

    Unicode category ``Co`` is exactly the three private-use ranges. These are
    what a converter emits when it maps text onto an embedded font's own
    encoding: they render as boxes or question marks, no search can match them,
    and nothing in the document recovers what they meant.
    """
    return sum(1 for character in text if unicodedata.category(character) == "Co")


def undecodable_blocks(blocks: list[Block]) -> tuple[int, int]:
    """How many blocks carry private-use glyphs, and how many glyphs in total."""
    counts = [undecodable(block.text) for block in blocks]
    return sum(1 for count in counts if count), sum(counts)


def _flat_index(raw: str) -> tuple[str, list[int]]:
    """Flattened text, plus the index in ``raw`` of each flattened character."""
    out: list[str] = []
    positions: list[int] = []
    previous_space = False
    for index, character in enumerate(raw):
        if character.isspace():
            if previous_space or not out:
                continue
            out.append(" ")
            positions.append(index)
            previous_space = True
        else:
            out.append(character)
            positions.append(index)
            previous_space = False
    while out and out[-1] == " ":
        out.pop()
        positions.pop()
    return "".join(out), positions


def locate_reported(typed: str, block_text: str) -> str | None:
    """The exact substring of the block the annotator meant, or ``None``.

    ``value_reported`` has to be a *literal* substring of the snippet, and the
    snippet is the block text with its newlines intact - `normalise_text`
    preserves them deliberately, as separator information. So a figure a reader
    sees as ``12 345`` may have to be stored as ``12\\n345``. Asking the
    annotator to reproduce that is absurd; deriving it is mechanical.
    """
    if typed in block_text:
        return typed
    flat, positions = _flat_index(block_text)
    wanted = flatten(typed)
    if not wanted:
        return None
    at = flat.lower().find(wanted.lower())
    if at < 0:
        return None
    return block_text[positions[at] : positions[at + len(wanted) - 1] + 1]


#: How each concept names itself, for locating candidates and for auditing an
#: absence. Deliberately vocabulary about the *concept*, never about which
#: figure is the reported one: finding where Scope 1 is discussed is Ctrl-F,
#: while deciding which number in that table is the answer is the judgement the
#: gold set exists to record.
#:
#: **The scopes are translated.** Floridienne's E1-6 table reads "Émissions
#: brutes de GES du champ d'application 1" and its heading says "périmètres 1,
#: 2, 3"; a pattern that only knows the English word finds the methodology
#: paragraphs and misses the table. Worse, `audit_gold`'s absence check would
#: then confirm a wrong "not disclosed" instead of catching it. These are the
#: forms seen or expected across the corpus languages; a miss is still only a
#: miss, never a verdict.
#: Both apostrophes are matched deliberately: French filings use U+0027 and
#: U+2019 interchangeably, sometimes in the same table. The curly one is what
#: RUF001 flags below, and it is required rather than accidental.
#: **The plural was missing and the French plural was not.** `périmètres?` has
#: carried its optional `s` since the translation fix; `scope` never did, so
#: "Gross Scopes 1, 2, 3" - an ordinary way to head an E1-6 table - matched
#: nothing. Found 2026-08-08 on Cabka, whose disclosure index heads exactly that
#: way. Measured before changing it: the plural form appears in 50 blocks across
#: the ten climate regions that the singular pattern cannot reach (ALSTOM 35,
#: PETROL 8, Bunker Holding, Glaston and SKAGI 2 each, AT&S 1), and adding it
#: moves **no** `audit_gold` absence verdict - 48 FLAG / 2 PASS either way over
#: all fifty rows claimed absent. So it is recall for the annotator's candidate
#: list, bought without disturbing the measurement.
#:
#: **What it does not buy**: an enumerated heading names three scopes and is
#: reachable through one. "Gross Scopes 1, 2, 3" puts the block in `scope1`'s
#: candidate list and in neither of the others', because the later numbers are
#: not adjacent to the word and no pattern of this shape can reach them.
_SCOPE = (
    r"scopes?[\s\-]*{n}"
    r"|champ\s+d['’]application\s*{n}"
    r"|p[ée]rim[èe]tres?\s*{n}"
    r"|[àa]mbito\s*{n}|alcance\s*{n}|bereik\s*{n}|omfang\s*{n}"
)

CONCEPT_MARKERS = {
    "scope1": re.compile(_SCOPE.format(n=1), re.IGNORECASE),
    "scope2_location": re.compile(
        r"standort|location|localis|ubicaci|lokaci|sijainti", re.IGNORECASE
    ),
    "scope2_market": re.compile(r"markt|market|march[ée]|mercat|mercad|rink", re.IGNORECASE),
    "scope3": re.compile(_SCOPE.format(n=3), re.IGNORECASE),
    "energy_total": re.compile(
        r"gesamtenergie|total.*energ|energ.*total|consumo.*energ|energia"
        r"|consommation\s+totale\s+d['’]?[ée]nergie",
        re.IGNORECASE,
    ),
}


#: The same concepts, but worded so a match means the *emissions basis* rather
#: than any commercial use of the word.
#:
#: Two jobs pull in opposite directions and one pattern cannot serve both.
#: Locating wants recall: an extra place to look costs a keystroke. Auditing an
#: absence wants precision: every loose match is a FLAG on a row the annotator
#: got right, and enough of those teach a reader to ignore flags.
#:
#: Measured on SKAGI, where ``market`` alone matched ``marketing``,
#: ``marketplace`` and ``the financial market`` before it reached the sentence
#: that matters - "renewable energy on a market-based basis, thereby reducing
#: Scope 2 emissions". The loose pattern did not merely add noise, it buried
#: the signal under it.
#:
#: Concepts absent here fall back to `CONCEPT_MARKERS`: ``scope 1`` and
#: ``champ d'application 3`` are already specific enough to mean what they say.
ABSENCE_MARKERS = {
    "scope2_location": re.compile(
        r"location[\s\-]*based|standortbezogen|basé?e?s?\s+sur\s+la\s+localisation"
        r"|localizaci[óo]n|basat[ao]\s+sulla\s+localizzazione|location\s+based",
        re.IGNORECASE,
    ),
    "scope2_market": re.compile(
        r"market[\s\-]*based|marktbezogen|basé?e?s?\s+sur\s+le\s+march[ée]"
        r"|basat[ao]\s+sul\s+mercato|market\s+based",
        re.IGNORECASE,
    ),
}


def absence_marker(concept: str) -> re.Pattern[str] | None:
    """The pattern to use when checking whether a concept is really absent."""
    return ABSENCE_MARKERS.get(concept) or CONCEPT_MARKERS.get(concept)


@dataclass(frozen=True)
class Decision:
    """What the human concluded about one (filing, concept) row."""

    status: str
    value: str = ""
    unit: str = ""
    value_reported: str = ""
    unit_reported: str = ""
    xpath: str = ""
    snippet: str = ""
    notes: str = ""


def propose_canonical(reported: str) -> str | None:
    """Turn a printed figure into an ungrouped decimal, or give up.

    Locale is guessed from shape, never from the filing's country: the rule is
    that whichever of ``.`` and ``,`` appears last is the decimal separator, and
    a lone separator followed by exactly three digits is a thousands group. The
    guess is a *proposal* - the caller must have a human confirm it - because
    ``1.234`` is genuinely ambiguous and no rule resolves it.

    Returns ``None`` when the string holds no digits or does not parse; the
    caller then asks the human to type the canonical form directly.
    """
    text = flatten(reported)
    negative = (text.startswith("(") and text.endswith(")")) or text.startswith(tuple(_MINUS))
    for character in _SPACES + "()%+":
        text = text.replace(character, "")
    text = text.lstrip(_MINUS).strip()
    if not _DIGITS.search(text):
        return None
    # Keep only the numeric core; a trailing unit is not part of the figure.
    match = re.match(r"^[\d.,]+", text)
    if match is None:
        return None
    text = match.group(0)

    last_dot, last_comma = text.rfind("."), text.rfind(",")
    if last_dot >= 0 and last_comma >= 0:
        decimal_separator = "." if last_dot > last_comma else ","
        grouping = "," if decimal_separator == "." else "."
        text = text.replace(grouping, "").replace(decimal_separator, ".")
    elif last_dot >= 0 or last_comma >= 0:
        separator = "." if last_dot >= 0 else ","
        head, _, tail = text.rpartition(separator)
        if len(tail) == 3 and head.replace(separator, "").isdigit():
            # Ambiguous by construction: 1,234 is a thousands group far more
            # often than a three-decimal figure, but the human confirms.
            text = head.replace(separator, "") + tail
        else:
            text = head.replace(separator, "") + "." + tail

    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    if negative:
        number = -number
    return _render(number)


def _render(number: Decimal) -> str:
    """Format without an exponent or trailing zeros, as the contract requires."""
    rendered = format(number, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered or "0"


#: Which unit family each concept is measured in, for `normalise_unit`.
_FAMILY: dict[str, UnitFamily] = {
    "scope1": "ghg_emissions",
    "scope2_location": "ghg_emissions",
    "scope2_market": "ghg_emissions",
    "scope3": "ghg_emissions",
    "energy_total": "energy",
}

#: The gold contract and `normalise.units` spell the same unit differently.
_LIBRARY_UNIT = {"tCO2e": "t_CO2e", "MWh": "MWh"}


def scale_proposal(
    base: str | None,
    unit_reported: str,
    concept: str,
) -> tuple[str | None, str]:
    """Apply the printed unit's power of ten, or refuse and say why.

    The trap this exists to close: a table headed ``kt CO2e`` printing ``12,3``
    reports 12,300 tonnes, and the gold set records tonnes. An annotator reading
    the figure off the page has no reason to convert it, and nothing downstream
    would ever catch the error - the number is plausible, the provenance checks
    out, and the extractor would be scored as wrong for being right.

    Returns ``(proposal, note)``. A ``None`` proposal means the conversion is
    not a power of ten - joules to watt-hours - and only a human can do it.
    """
    required = CANONICAL_UNITS[concept]
    family = _FAMILY[concept]
    match = normalise_unit(unit_reported, family)
    if match is None:
        # A unit from the *other* family is not an unknown unit, it is a
        # mis-anchored row: MWh under a Scope concept means the annotator is
        # reading the energy table while the worksheet is asking for emissions.
        # Saying "not recognised" buries the one fact that would stop them.
        other: UnitFamily = "energy" if family == "ghg_emissions" else "ghg_emissions"
        if normalise_unit(unit_reported, other) is not None:
            return None, (
                f"{unit_reported.strip()} measures {other.replace('_', ' ')}, and this "
                f"row wants {required}. Check you are on the concept the worksheet is "
                f"asking for before entering anything."
            )
        return base, (
            f"unit {unit_reported!r} not recognised - the figure is being taken as "
            f"already in {required}, so convert it yourself if it is not"
        )
    if match.canonical_unit != _LIBRARY_UNIT[required]:
        return None, (
            f"{unit_reported!r} is {match.canonical_unit} and the gold set requires "
            f"{required}; that is not a power of ten, so type the converted figure"
        )
    if match.scale == 0 or base is None:
        return base, ""
    scaled = _render(Decimal(base) * Decimal(10) ** match.scale)
    return scaled, f"{unit_reported.strip()} is 10^{match.scale} {required}: {base} -> {scaled}"


def render(blocks: list[Block], first: int, size: int = PAGE, width: int = 96) -> str:
    """One screen of blocks in document order, numbered from one."""
    lines = []
    for ordinal in range(first, min(first + size, len(blocks))):
        text = flatten(blocks[ordinal].text)
        if len(text) > width:
            text = text[: width - 1] + "…"
        mark = "#" if _DIGITS.search(blocks[ordinal].text) else " "
        lines.append(f"{ordinal + 1:>5} {mark} {text}")
    lines.append(
        f"      -- {first + 1}-{min(first + size, len(blocks))} of {len(blocks)} blocks --"
    )
    return "\n".join(lines)


def find_from(blocks: list[Block], needle: str, start: int) -> int | None:
    """Index of the next block containing ``needle``, wrapping once.

    Matching is whitespace-insensitive and compatibility-folded; see
    :func:`flatten` and :func:`fold` for why both are correctness properties
    rather than conveniences. It still only finds a needle that lies inside a
    *single* block - a label split across two blocks is not found, which does
    not occur in the ten gold-set filings but would need cross-block matching if
    it did. Nor can it find text written in private-use glyphs, which is not
    fixable here and is reported instead; see :func:`undecodable`.
    """
    lowered = fold(needle).lower()
    order = list(range(start, len(blocks))) + list(range(0, start))
    for index in order:
        if lowered in fold(blocks[index].text).lower():
            return index
    return None


def _neighbourhood(blocks: list[Block], index: int, span: int = 3) -> str:
    """The blocks around an anchor, joined - context for a bare-number anchor."""
    low = max(0, index - span)
    high = min(len(blocks), index + span + 1)
    return flatten(" ".join(blocks[position].text for position in range(low, high)))


#: A cell's place in its table, straight from the XPath lxml produced.
_CELL = re.compile(
    r"^(?P<table>.*?/table(?:\[\d+\])?)"
    r"(?:/(?:thead|tbody|tfoot)(?:\[\d+\])?)?"
    r"/tr(?:\[(?P<row>\d+)\])?"
    r"/t[dh](?:\[(?P<cell>\d+)\])?"
)


@dataclass(frozen=True)
class TablePlace:
    """Where an anchor sits in its table, as the markup declares it.

    Purely structural: ``rows`` maps a ``tr`` ordinal to its cells by ``td``
    ordinal. No row is called a header and no cell is called a value - that
    reading belongs to whoever is looking, which is the whole point.
    """

    table: str
    row: int
    cell: int
    rows: dict[int, dict[int, str]]


def table_place(blocks: list[Block], index: int) -> TablePlace | None:
    """Recover the anchor's table from the XPaths, or ``None`` outside one."""
    anchor = _CELL.match(blocks[index].xpath)
    if anchor is None:
        return None
    table = anchor.group("table")
    rows: dict[int, dict[int, str]] = {}
    for block in blocks:
        match = _CELL.match(block.xpath)
        if match is None or match.group("table") != table:
            continue
        cells = rows.setdefault(int(match.group("row") or 1), {})
        position = int(match.group("cell") or 1)
        cells[position] = (cells.get(position, "") + " " + flatten(block.text)).strip()
    return TablePlace(
        table=table,
        row=int(anchor.group("row") or 1),
        cell=int(anchor.group("cell") or 1),
        rows=rows,
    )


def table_context(blocks: list[Block], index: int, rows_shown: int = 3) -> str:
    """The anchor's table as the *markup* declares it, with cell positions.

    Counting visible values to work out which column a figure sits in is
    guesswork, and it fails precisely where it matters: AT&S leaves two columns
    of its emissions table empty, so five printed figures sit under seven
    headings and naive position-matching slides by two. The document already
    knows - the anchor's own XPath ends ``td[9]`` - so the honest move is to
    show it rather than make the annotator infer it.

    This is deliberately *not* `extract.headers`. It applies no rule about which
    row is a header and makes no claim about which figure is reported: it prints
    the table's opening rows and the anchor's row with their cell numbers, and
    the reading stays the annotator's. Depending on the extractor's judgement
    here would make the gold set measure the extractor against itself.

    Empty on a filing with no table markup, which is most of the PDF-derived
    half of the corpus.
    """
    place = table_place(blocks, index)
    if place is None:
        return ""
    wanted = sorted(place.rows)[:rows_shown]
    if place.row not in wanted:
        wanted.append(place.row)
    lines = [
        f"  table {place.table.rsplit('/', 1)[-1]}, cell positions as the markup declares them:"
    ]
    for row in wanted:
        cells = " ".join(
            f"[{position}]{'*' if row == place.row and position == place.cell else ''} {text[:26]}"
            for position, text in sorted(place.rows[row].items())
        )
        lines.append(f"    tr[{row}] {cells}"[:200])
    return "\n".join(lines)


#: How many jump points to offer. Twelve rather than six because the tables
#: come after the prose: AT&S names market-based Scope 2 in six paragraphs
#: before the table that reports it, so a shorter list hides the useful entry.
CANDIDATES = 12

#: Two marker hits closer together than this are the same place.
_SAME_PLACE = 8


def candidates(blocks: list[Block], concept: str) -> list[tuple[int, str]]:
    """Where this concept is named, in document order, with nothing ranked.

    This is the ``/scope 1`` the annotator would type, run for them. It is the
    one piece of automation that can be handed to a gold set without harming it,
    because locating a discussion is not choosing a figure: which number in the
    table is the reported one, and whether any of them is, stays untouched.

    **A found list is not an exhaustive list.** The markers are vocabulary and a
    filing may name a concept in a way they miss, so an empty result means only
    that nothing matched - never that the figure is absent. The caller says so
    out loud, the whole region stays browsable, and `audit_gold`'s absence check
    is the backstop for the case where this was believed anyway.
    """
    pattern = CONCEPT_MARKERS.get(concept)
    if pattern is None:
        return []
    found: list[tuple[int, str]] = []
    for index, block in enumerate(blocks):
        # Match folded, show flattened. The fold is what lets a marker reach a
        # ligature; the display stays what the document actually prints, so the
        # annotator is never shown text the page does not contain.
        if not pattern.search(fold(block.text)):
            continue
        if found and index - found[-1][0] < _SAME_PLACE:
            continue
        found.append((index, flatten(block.text)))
    return found


def has_figures_near(blocks: list[Block], index: int, span: int = 3) -> bool:
    """Whether any block within ``span`` is a bare figure."""
    low, high = max(0, index - span), min(len(blocks), index + span + 1)
    return any(
        _DIGITS.search(flatten(blocks[position].text))
        and propose_canonical(flatten(blocks[position].text)) is not None
        for position in range(low, high)
    )


def show_candidates(blocks: list[Block], concept: str) -> None:
    """List the marker hits, in document order, marking the numeric ones.

    Marking rather than reordering, deliberately. Most hits are prose - AT&S
    names market-based Scope 2 in six paragraphs before the table that reports
    it - so an unmarked list buries the useful entry, but sorting by
    promisingness would teach the annotator where a machine expects to find
    figures. A ``#`` says "there are numbers around here" and leaves the reading
    order exactly as the document has it.
    """
    found = candidates(blocks, concept)
    if not found:
        print(f"  no block names {concept}. That is not an absence - the markers are")
        print("  vocabulary and this filing may word it differently. Browse the region.")
        carriers, _ = undecodable_blocks(blocks)
        if carriers:
            print(f"  {carriers} block(s) also carry glyphs no marker can match.")
        return

    numeric = [(index, text) for index, text in found if has_figures_near(blocks, index)]
    prose = len(found) - len(numeric)

    # Show the ones with figures around them, in document order. Truncating the
    # full list by position hides the table: AT&S names Scope 3 in a dozen
    # "Kategorie N" sub-headings before the row that totals it, so the first
    # twelve entries were all prose. Selecting on "has numbers nearby" is a
    # property of the document, not the extractor's rule for choosing a value,
    # and everything filtered out is still one /text away.
    shown = numeric if numeric else found
    print(
        f"  {len(found)} place(s) name {concept}. Showing the {len(shown)} with figures "
        f"nearby, in document order, nothing ranked:"
        if numeric
        else f"  {len(found)} place(s) name {concept}, none with figures nearby:"
    )
    for index, text in shown[:CANDIDATES]:
        print(f"    g{index + 1:<7} {text[:64]}")
    hidden = max(0, len(shown) - CANDIDATES)
    if hidden or prose:
        parts = []
        if hidden:
            parts.append(f"{hidden} more with figures")
        if prose:
            parts.append(f"{prose} naming it in prose")
        print(f"    ({', '.join(parts)}; /text searches all of them)")


#: A unit printed inside the row label, as ESRS tables almost always do:
#: "Scope-1-THG-Bruttoemissionen (t CO2e)". Offering it saves typing the same
#: string fifty times; it is still shown and still has to be accepted, exactly
#: like the canonical proposal.
_BRACKETED = re.compile(r"\(([^()]{1,24})\)")


def unit_from_label(place: TablePlace | None) -> str | None:
    """The unit the anchor's own row label prints in brackets, if any.

    Two traps, both met in the corpus. A unit contains a digit - ``t CO2e`` -
    so rejecting bracketed text on digits rejects the commonest unit there is.
    And a label can carry more than one bracket, in both directions: AT&S writes
    ``Gesamtenergieverbrauch (MWh) (Summe der Zeilen 6, 7 und 11)`` where the
    unit comes first, and ``Gesamte indirekte (Scope-3-) THG-Bruttoemissionen
    (t CO2e)`` where it comes last.

    The rule is shape, then position: a unit is a short run of at most three
    tokens containing a letter, and of the brackets that fit, the **last** one
    wins. That is right for all five AT&S rows; taking the first returns
    ``Scope-3-``.
    """
    if place is None:
        return None
    cells = place.rows.get(place.row, {})
    if not cells:
        return None
    fitting = [
        match.group(1).strip()
        for match in _BRACKETED.finditer(flatten(cells[min(cells)]))
        if 1 <= len(match.group(1).split()) <= 3
        and any(character.isalpha() for character in match.group(1))
    ]
    return fitting[-1] if fitting else None


def _ask(stream: TextIO, prompt: str) -> str | None:
    """Read one line, or ``None`` at end of input."""
    print(prompt, end="", flush=True)
    line = stream.readline()
    if not line:
        print()
        return None
    return line.strip()


def _anchor(
    blocks: list[Block],
    index: int,
    concept: str,
    stream: TextIO,
) -> Decision | None:
    """Turn a chosen block into a complete present-fact decision."""
    block = blocks[index]
    # Repeat the concept here, not only in the header. By the time an anchor is
    # chosen the header has scrolled away, and the whole failure mode is
    # answering a different question from the one the worksheet asked.
    print(f"\n  labelling {concept} ({CANONICAL_UNITS[concept]})")
    print(f"  block {index + 1}")
    print(f"  xpath  {block.xpath}")
    print(f"  text   {block.text.strip()!r}")
    print(f"  around {_neighbourhood(blocks, index)!r}")
    place = table_place(blocks, index)
    context = table_context(blocks, index)
    if context:
        print(context)

    typed = _ask(stream, f"  value exactly as printed (empty or {ABORT} to go back)> ")
    if not typed or typed == ABORT:
        return None
    reported = locate_reported(typed, block.text)
    if reported is None:
        print("  not found in this block; the snippet contract would fail")
        return None
    if reported != typed:
        print(f"  the block breaks it across a line; storing {reported!r}")

    # The unit is asked before the canonical value, not after, because it
    # changes the answer. A table headed "kt CO2e" printing 12,3 means 12300
    # tonnes, and asking afterwards invites the annotator to have already
    # accepted 12.3.
    # Re-ask rather than accept nothing. An empty unit passes silently through
    # here and then fails `validate_gold_rows`, which requires every fact column
    # on a present row - so the session ends looking complete and the worksheet
    # is invalid.
    offered = unit_from_label(place)
    prompt = (
        f"  unit exactly as printed - Enter for {offered!r} ({ABORT} to go back)> "
        if offered
        else f"  unit exactly as printed ({ABORT} to go back)> "
    )
    unit_reported = ""
    while not unit_reported:
        answered = _ask(stream, prompt)
        if answered is None or answered == ABORT:
            return None
        unit_reported = (answered.strip() or (offered or "")).strip()
        if not unit_reported:
            print("  a present fact needs its printed unit; the worksheet is rejected without one")

    proposal, note = scale_proposal(propose_canonical(reported), unit_reported, concept)
    if note:
        print(f"  {note}")
    if proposal is not None:
        answer = _ask(
            stream,
            f"  canonical {proposal} - accept, type the correct one, or {ABORT} to go back> ",
        )
        if answer is None or answer == ABORT:
            return None
        canonical = answer or proposal
    else:
        answer = _ask(
            stream,
            f"  canonical decimal in {CANONICAL_UNITS[concept]}, ungrouped ({ABORT} to go back)> ",
        )
        if not answer or answer == ABORT:
            return None
        canonical = answer

    notes = _ask(stream, "  notes (optional)> ") or ""
    if len(block.text.strip()) < 24 and not notes:
        notes = f"line context: {_neighbourhood(blocks, index)}"

    return Decision(
        status="present",
        value=canonical,
        unit=CANONICAL_UNITS[concept],
        value_reported=reported,
        unit_reported=unit_reported,
        xpath=block.xpath,
        snippet=block.text,
        notes=notes,
    )


def annotate_row(
    row: dict[str, str],
    blocks: list[Block],
    position: str,
    stream: TextIO,
) -> Decision | None:
    """Run the pager for one row. ``None`` means skip; quitting raises EOF."""
    concept = row["concept_key"]
    print(f"\n{'=' * 78}")
    print(f"{position}  {row['entity_name']}  {row['country']}  FY{row['fiscal_year']}")
    print(
        f"concept {concept}   canonical unit {CANONICAL_UNITS[concept]}   "
        f"period_end {row['period_end']}"
    )
    print(f"climate region {row['region_start']}..{row['region_end']}, {len(blocks)} blocks")
    carriers, glyphs = undecodable_blocks(blocks)
    if carriers:
        # Said once, up front, rather than only when a search happens to fail:
        # by then the annotator is already reasoning about why a word is not
        # there, and the answer is that the search could never have found it.
        print(
            f"{glyphs} private-use glyph(s) in {carriers} block(s): a converter wrote them "
            "for real characters and no search reaches them"
        )
    print(f"{'=' * 78}")
    show_candidates(blocks, concept)

    cursor = 0
    print(render(blocks, cursor))
    while True:
        command = _ask(
            stream,
            "[Enter]=more  p=back  g<n>=go  /text=find  <n>=anchor  "
            "a=absent  s=skip  c=clear  q=quit> ",
        )
        if command is None or command == "q":
            raise EOFError
        if command == "":
            cursor = min(cursor + PAGE, max(0, len(blocks) - PAGE))
            print(render(blocks, cursor))
        elif command == "p":
            cursor = max(0, cursor - PAGE)
            print(render(blocks, cursor))
        elif command == "s":
            return None
        elif command == "a":
            notes = _ask(stream, "  why absent (optional)> ") or ""
            return Decision(status="absent", notes=notes)
        elif command == "c":
            confirm = _ask(stream, "  are you sure you want to clear this row? (y/N)> ")
            if confirm and confirm.lower() == "y":
                return Decision(status="cleared", notes="")
            else:
                print("  clear cancelled")
        elif command.startswith("/"):
            hit = find_from(blocks, command[1:], cursor + 1)
            if hit is None:
                print("  no match in this region")
                carriers, glyphs = undecodable_blocks(blocks)
                if carriers:
                    print(
                        f"  {glyphs} private-use glyph(s) sit in {carriers} block(s) and no "
                        "search can match them. A miss here is not an absence."
                    )
            else:
                cursor = hit
                print(render(blocks, cursor))
        elif command[:1] == "g" and command[1:].isdigit():
            # Moving and anchoring have to be separate. A bare number commits to
            # a block, so without this there is no way to say "show me around
            # 978" other than paging there, and the only key that looks like it
            # would do it is the one that cannot be taken back.
            cursor = min(max(int(command[1:]) - 1, 0), max(0, len(blocks) - 1))
            print(render(blocks, cursor))
        elif command.isdigit() and 1 <= int(command) <= len(blocks):
            decision = _anchor(blocks, int(command) - 1, concept, stream)
            if decision is not None:
                return decision
            # Say so. Backing out re-renders a page that looks like the one
            # already on screen, so without this the annotator keeps typing the
            # value and the unit into the list prompt without seeing why they
            # bounce.
            print("  back to the list, nothing written")
            print(render(blocks, cursor))
        else:
            # Echo what arrived. A bare "unrecognised" hides the usual cause,
            # which is a stray character picked up when the command was pasted.
            print(f"  unrecognised: {command!r}")
            if command.isdigit():
                print(f"  block numbers run 1 to {len(blocks)} in this region")
            elif propose_canonical(command) is not None:
                print("  that looks like a figure, and this is the list prompt.")
                print("  anchor the block first by typing its number on its own.")
            else:
                print("  search is /text with no space; anchor is the bare block number")


def _blocks_for(row: dict[str, str], record: dict[str, object]) -> list[Block]:
    report_bytes, _ = read_report(record)
    parsed = parse_report(report_bytes)
    return list(parsed.blocks_in(int(row["region_start"]), int(row["region_end"])))


def write_rows(path: Path, rows: list[dict[str, str]]) -> None:
    """Replace the worksheet atomically, so an interrupt cannot truncate it."""
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(GOLD_COLUMNS))
            writer.writeheader()
            writer.writerows(rows)
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


#: Everything this tool is allowed to write. Anything outside it - the filing's
#: identity, its hashes, its climate-region offsets - is worksheet metadata and
#: is never touched, so a bug here cannot silently move a row onto a different
#: document.
WRITABLE = (
    "label_status",
    "value",
    "unit",
    "value_reported",
    "unit_reported",
    "xpath",
    "snippet",
    "annotator",
    "review_status",
    "reviewer",
    "notes",
)


def blank(row: dict[str, str]) -> None:
    """Return a row to unlabelled. The only write this tool makes on its own."""
    for column in WRITABLE:
        row[column] = ""


def check_row(
    rows: list[dict[str, str]],
    index: int,
    documents_path: Path,
) -> tuple[list[str], list[str]]:
    """Validate a freshly written row. Returns ``(its own faults, others')``.

    Two checks, both the ones that decide whether the finished worksheet is
    usable, run against the row the annotator just entered:

    * `validate_gold_rows` with ``allow_incomplete``, which is the whole
      contract - canonical decimal, canonical unit, absolute XPath, the snippet
      containing the reported value, absent rows carrying no provenance;
    * `verify_provenance` against the cached report bytes, which resolves the
      XPath in the real document and finds the snippet at it.

    Running them per row rather than at the end is the point. An invalid row
    discovered at row 50 costs 50 rows of doubt, because nothing distinguishes
    the one that is wrong from the forty-nine that are not.

    Faults in *other* rows are returned separately and never cause a revert:
    this tool refuses to act on a row the annotator is not currently working on.
    """
    own: list[str] = []
    others: list[str] = []
    # CSV line numbers, which is how evaluate_gold reports positions: header is
    # line 1, so the row at list index 0 is line 2.
    prefix = f"row {index + 2}:"

    try:
        validate_gold_rows(rows, allow_incomplete=True)
    except GoldEvaluationError as exc:
        for message in exc.messages:
            (own if message.startswith(prefix) else others).append(message)

    if rows[index]["label_status"].strip() == "present":
        try:
            # One row, not the sheet: verifying all of them would reparse every
            # filing, about five seconds, and this runs after every decision.
            verify_provenance([rows[index]], documents_path, gold_rows=True)
        except GoldEvaluationError as exc:
            # `verify_provenance` numbers by position in the list it was given,
            # so a single-row call always says "row 2". Left alone it names the
            # wrong line at the exact moment the annotator needs the right one.
            own.extend(re.sub(r"^row \d+:", prefix, message) for message in exc.messages)
        except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
            own.append(f"{prefix} provenance could not be verified: {exc}")

    return own, others


def apply(row: dict[str, str], decision: Decision, annotator: str) -> None:
    row["label_status"] = decision.status
    row["value"] = decision.value
    row["unit"] = decision.unit
    row["value_reported"] = decision.value_reported
    row["unit_reported"] = decision.unit_reported
    row["xpath"] = decision.xpath
    row["snippet"] = decision.snippet
    row["notes"] = decision.notes
    row["annotator"] = annotator
    # A single pass by one person. `evaluate_gold --require-independent-review`
    # refuses to score this: a second reader has to exist before any accuracy
    # figure is published as independently reviewed.
    row["review_status"] = "single"


def selected(row: dict[str, str], only: str | None) -> bool:
    """Whether ``--only`` names this row.

    Written because revisiting one row was otherwise impossible: ``--redo``
    re-offers all fifty, which is not what anyone wants after the audit points
    at a single one. The filter accepts a filer, a concept, or ``filer:concept``
    - all case-insensitive substrings, because nobody should have to type
    "PETROL, Slovenska energetska družba, d.d., Ljubljana" exactly.
    """
    if not only:
        return True
    name, _, concept = only.partition(":")
    if concept and concept.strip().lower() not in row["concept_key"].lower():
        return False
    wanted = name.strip().lower()
    if not wanted:
        return True
    return (
        wanted in row["entity_name"].lower()
        or wanted in row["concept_key"].lower()
        or wanted in row["filing_id"].lower()
    )


def main() -> int:
    # The corpus is German, Lithuanian and Slovenian, and a Windows console
    # defaults to a codepage that cannot encode it. Without this the pager dies
    # on the first umlaut it prints - mid-session, with the row unlabelled.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("worksheet", type=Path)
    parser.add_argument("--documents", type=Path, default=Path("data/documents.parquet"))
    parser.add_argument("--annotator", help="recorded in every row you label")
    parser.add_argument("--status", action="store_true", help="report progress and exit")
    parser.add_argument("--redo", action="store_true", help="revisit rows already labelled")
    parser.add_argument(
        "--only",
        help=(
            "restrict to matching rows, case-insensitively: a filer's name, a "
            "concept, or 'name:concept'. Implies --redo, because the point of "
            "naming a row is usually to look at it again."
        ),
    )
    args = parser.parse_args()

    try:
        rows = read_csv_rows(args.worksheet, GOLD_COLUMNS)
        records = document_records(args.documents)
    except (GoldEvaluationError, OSError, csv.Error) as exc:
        parser.exit(2, f"annotation error: {exc}\n")

    done = sum(1 for row in rows if row["label_status"].strip())
    if args.status:
        present = sum(1 for row in rows if row["label_status"].strip() == "present")
        print(f"{done}/{len(rows)} labelled ({present} present, {done - present} absent)")
        for concept in TARGET_CONCEPTS:
            subset = [r for r in rows if r["concept_key"] == concept]
            labelled = sum(1 for r in subset if r["label_status"].strip())
            print(f"  {concept:<16} {labelled}/{len(subset)}")
        return 0

    if not args.annotator:
        parser.exit(2, "annotation error: --annotator is required to label rows\n")

    redo = args.redo or bool(args.only)
    pending = [
        index
        for index, row in enumerate(rows)
        if (redo or not row["label_status"].strip()) and selected(row, args.only)
    ]
    if not pending:
        if args.only:
            print(f"nothing matches {args.only!r}")
            return 2
        print("nothing left to label")
        return 0
    if args.only:
        print(f"{len(pending)} row(s) match {args.only!r}. An existing label is kept")
        print("unless you enter a new one; s or ! leaves it exactly as it is.")
    print(f"{len(pending)} rows to go, {done} already labelled. Ctrl-C or q saves and exits.")

    cache: dict[str, list[Block]] = {}
    position = 0
    interrupted = False
    while position < len(pending):
        index = pending[position]
        row = rows[index]
        filing_id = row["filing_id"]
        record = records.get(filing_id)
        if record is None:
            print(f"skipping {filing_id}: absent from {args.documents}")
            position += 1
            continue
        if filing_id not in cache:
            try:
                cache[filing_id] = _blocks_for(row, record)
            except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
                print(f"skipping {filing_id}: cannot parse: {exc}")
                position += 1
                continue
        try:
            decision = annotate_row(
                row, cache[filing_id], f"[{position + 1}/{len(pending)}]", sys.stdin
            )
        except (EOFError, KeyboardInterrupt):
            interrupted = True
            print("\nsaved.")
            break
        if decision is None:
            position += 1
            continue

        if decision.status == "cleared":
            blank(row)
            write_rows(args.worksheet, rows)
            print("  the row has been cleared.")
            position += 1
            continue

        apply(row, decision, args.annotator)
        own, others = check_row(rows, index, args.documents)
        for message in others:
            print(f"  warning, in another row: {message}")
        if own:
            # Revert rather than keep. A worksheet that always validates is
            # worth more than a record of a mistake, and the annotator is still
            # here to redo the row while the table is in front of them.
            print("  REJECTED - the row was not kept:")
            for message in own:
                print(f"    {message}")
            blank(row)
            write_rows(args.worksheet, rows)
            print("  the row is blank again; try it once more, or s to skip")
            continue

        write_rows(args.worksheet, rows)
        verified = " and verified against the report bytes" if decision.status == "present" else ""
        print(f"  recorded {decision.status}{verified}.")
        position += 1

    labelled = sum(1 for row in rows if row["label_status"].strip())
    print(f"\n{labelled}/{len(rows)} labelled.")
    _report_final(rows, args.worksheet, args.documents, interrupted=interrupted)
    return 0


def _report_final(
    rows: list[dict[str, str]],
    worksheet: Path,
    documents: Path,
    *,
    interrupted: bool,
) -> None:
    """Re-run the whole contract at the end, over every labelled row.

    Per-row checking already ran, so this should be silent. It exists because
    "should be" is not "is": a whole-set rule - the concept universe, the
    filing count, a duplicate key - can be broken by a row that was individually
    fine, and only a pass over everything sees it.
    """
    labelled = [row for row in rows if row["label_status"].strip()]
    if not labelled:
        return
    problems: list[str] = []
    try:
        validate_gold_rows(rows, allow_incomplete=True)
    except GoldEvaluationError as exc:
        problems.extend(exc.messages)
    try:
        # The whole sheet, not just the labelled rows: `verify_provenance` skips
        # rows that are not present, and passing everything keeps its "row N"
        # numbers on the CSV lines an annotator can actually go and look at.
        verify_provenance(rows, documents, gold_rows=True)
    except (GoldEvaluationError, OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        problems.extend(getattr(exc, "messages", [str(exc)]))

    if problems:
        print("THE WORKSHEET DOES NOT VALIDATE:")
        for message in problems:
            print(f"  {message}")
        print("Nothing above was fixed automatically; every one needs a human.")
        return

    print(f"every labelled row validates, and all {len(labelled)} resolve in the cached reports.")
    if not interrupted and len(labelled) == len(rows):
        print("review_status is 'single' on every row: scoring accepts that by default, but")
        print("`--require-independent-review` refuses it until a second reader has checked.")


if __name__ == "__main__":
    raise SystemExit(main())
