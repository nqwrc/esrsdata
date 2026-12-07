"""Audit human gold-set labels against the document, without judging them.

`annotate_gold` already refuses to keep a row that breaks the contract, so
everything here is a *second* kind of check: not "is this row well formed" but
"does the document agree with where the annotator says this figure came from".

Five questions, all answerable from the markup and from arithmetic:

* **Column.** The anchor's ``td`` ordinal is declared by its XPath. Which
  heading sits at that same ordinal, and does the period it names contain
  ``period_end``? A figure taken from the prior-year column is the likeliest
  annotation error there is, and it leaves no other trace: the value is real,
  the snippet matches, the XPath resolves.
* **Row.** Does the label cell of the anchor's own ``tr`` mention the concept
  being labelled? Right column of the wrong row is the second likeliest.
* **Arithmetic.** Where the table prints a year-on-year change, the recorded
  value and its neighbour must reproduce it. That is the check a careful
  annotator does by hand; doing it for fifty rows is what a machine is for.
* **Round trip.** Does the canonical value still follow from the printed one
  and its printed unit?
* **Absence.** For a row labelled ``absent``, does the region name the concept
  anywhere near a figure? An absence is what an annotator records when they
  failed to find something, which is not the same as establishing it is not
  there - and the absences are what measure false positives, so an unchecked
  absence is an unmeasured half of the set.

**This never decides a label and never edits the worksheet.** Every outcome is
PASS, FLAG or SKIP. A FLAG says the document disagrees with the annotation and a
human should look again; it does not say what the answer is, because supplying
that would put this program's reading into the set that exists to measure it.
SKIP is honest rather than tidy - a table with no printed change cannot be
reconciled, and pretending otherwise would be worse than saying so.

    python scripts/audit_gold.py data/evaluation/fy2024_2025_gold_working.csv
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
import zipfile
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from esrsdata.documents import Block

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from esrsdata.documents.layout import page_key
from esrsdata.extract.tables import (
    LINE_TOLERANCE,
    TableCell,
    TableRow,
    _cluster,
    geometry_is_reliable,
)
from scripts.annotate_gold import (
    CONCEPT_MARKERS,
    TablePlace,
    _blocks_for,
    absence_marker,
    flatten,
    fold,
    propose_canonical,
    scale_proposal,
    table_place,
)
from scripts.evaluate_gold import (
    GOLD_COLUMNS,
    GoldEvaluationError,
    document_records,
    read_csv_rows,
)

#: How a heading names a year-on-year change, across the corpus languages.
_CHANGE = re.compile(
    r"%|ver[äa]nderung|variazione|variation|change|N/N-1|cambio|zmiana|muutos",
    re.IGNORECASE,
)

_YEAR = re.compile(r"(?:19|20)\d{2}")

#: Hyphen-minus, non-breaking hyphen, en dash. Written as code points because
#: the three are indistinguishable in a source listing and filings use all of
#: them to join a split fiscal year.
_DASHES = "".join(chr(code) for code in (0x2D, 0x2011, 0x2013))

#: A split fiscal year, ``2025/26``, whose second year has only two digits.
_SPLIT = re.compile(r"((?:19|20)\d{2})\s*[/" + _DASHES + r"]\s*(\d{2})\b")

#: Slack allowed on top of the printed figure's own rounding, in points. Covers
#: the operands being rounded too; the printed change's precision supplies the
#: rest.
_SLACK = Decimal("0.02")


def tolerance_for(printed: str) -> Decimal:
    """How far a reconstruction may sit from a printed change.

    Sized from the precision the filing actually used, not fixed. A flat 0.15
    was right for AT&S's ``3,7 %`` and wrong for OVS's ``(21) %``: rounding to
    a whole number can move the figure half a point, and the reconstruction
    -21.18% against a printed 21 was rejected by 0.03.
    """
    digits = re.search(r"[.,](\d+)", printed)
    places = len(digits.group(1)) if digits else 0
    return Decimal("0.5") * Decimal(10) ** -places + _SLACK


@dataclass(frozen=True)
class Outcome:
    check: str
    verdict: str
    evidence: str


@dataclass(frozen=True)
class Audit:
    filing: str
    concept: str
    outcomes: list[Outcome]
    #: What the annotator wrote in the worksheet's `notes` column, if anything.
    #: Carried so a flag can be read next to the reason the human already gave
    #: for it. SKAGI's market-based absence is flagged correctly - the filing
    #: does discuss the basis - and the note says why it is still an absence:
    #: "only location-based Scope 2 reported (footnote 4 on that row)". A
    #: reviewer who cannot see that has to redo work already done.
    notes: str = ""

    @property
    def flags(self) -> list[Outcome]:
        return [outcome for outcome in self.outcomes if outcome.verdict == "FLAG"]


def years_named(text: str) -> set[int]:
    """Every year a heading implies, expanding ``2025/26`` into both."""
    years = {int(match.group()) for match in _YEAR.finditer(text)}
    for match in _SPLIT.finditer(text):
        head, tail = int(match.group(1)), int(match.group(2))
        candidate = head - head % 100 + tail
        years.add(candidate if candidate >= head else candidate + 100)
    return years


def _decimal(text: str) -> Decimal | None:
    canonical = propose_canonical(text)
    if canonical is None:
        return None
    try:
        return Decimal(canonical)
    except InvalidOperation:
        return None


def _headings_above(place: TablePlace) -> list[tuple[int, dict[int, str]]]:
    return [
        (ordinal, cells) for ordinal, cells in sorted(place.rows.items()) if ordinal < place.row
    ]


def dated_heading(place: TablePlace) -> tuple[int, dict[int, str]] | None:
    """The row above the anchor that names a year at the anchor's own column.

    This is the table's period row, identified structurally rather than by any
    rule about what a header looks like: it is simply the last row above the
    anchor whose cell at the anchor's ordinal names a year. Everything the audit
    knows about columns comes from here, so a data row that happens to contain a
    per cent sign cannot be mistaken for a heading.
    """
    candidates = [
        (ordinal, cells)
        for ordinal, cells in _headings_above(place)
        if place.cell in cells and years_named(cells[place.cell])
    ]
    return candidates[-1] if candidates else None


def reporting_years(row: dict[str, str]) -> set[int]:
    """Every year a heading may legitimately use for this row's period.

    A fiscal year is named by the calendar year it mostly falls in, not by the
    one it ends in. OVS closes on 2026-01-31 and heads the column ``2025``;
    requiring the `period_end` year would flag every one of its rows. The
    worksheet already carries `fiscal_year`, which is the filer's own name for
    the period, so both are accepted.
    """
    years = {date.fromisoformat(row["period_end"]).year}
    try:
        years.add(int(row["fiscal_year"]))
    except (KeyError, ValueError):
        pass
    return years


def _aligned_cell(place: TablePlace, heading: dict[int, str]) -> tuple[int, str]:
    """The heading cell that belongs to the anchor, and how it was matched.

    Usually the same ordinal: cell ``[9]`` of a data row sits under cell ``[9]``
    of the header. But a header often omits the stub column the data row uses
    for its label, and then everything is out by one. OVS heads six columns
    ``Anno Base 2019 | 2025 | 2024 | 2030 | 2050 | obiettivo`` over a seven-cell
    row whose first cell is ``Emissioni totali...``, so the 2025 figure sits in
    ``td[3]`` under a heading in ``td[2]``.

    **One alignment is chosen, not several.** Trying both and accepting whichever
    agrees would pass OVS's *base-year* column too: ``td[2]`` holds the 2019
    figure but sits directly under the heading ``2025``. A check that can be
    satisfied two ways cannot catch the error it exists for.

    The shift is the difference in row widths, and only when the data row is the
    wider one - a row that simply omits trailing columns is still left-aligned.
    Which alignment was used is reported, so a reader sees the assumption rather
    than inheriting it.
    """
    row_cells = place.rows.get(place.row, {})
    if not row_cells or not heading:
        return place.cell, "same ordinal"
    shift = max(0, max(row_cells) - max(heading))
    if shift == 0:
        return place.cell, "same ordinal"
    return place.cell - shift, f"header omits {shift} leading column(s)"


def check_column(place: TablePlace, row: dict[str, str]) -> Outcome:
    """Does the heading over the anchor's column name the reporting period?"""
    wanted = reporting_years(row)
    heading = dated_heading(place)
    if heading is None:
        return Outcome("column", "SKIP", f"no dated heading above cell [{place.cell}]")
    ordinal, cells = heading

    cell, how = _aligned_cell(place, cells)
    text = cells.get(cell)
    if text is None:
        return Outcome(
            "column",
            "SKIP",
            f"tr[{ordinal}] has no heading over cell [{place.cell}] ({how})",
        )

    years = years_named(text)
    note = "" if how == "same ordinal" else f", {how}"
    if years & wanted:
        return Outcome(
            "column",
            "PASS",
            f"tr[{ordinal}] cell [{cell}] {text!r} covers {sorted(years & wanted)[0]}{note}",
        )
    return Outcome(
        "column",
        "FLAG",
        f"tr[{ordinal}] cell [{cell}] {text!r} names {sorted(years)}, "
        f"but this row reports {sorted(wanted)}{note}",
    )


def check_row_label(place: TablePlace, row: dict[str, str]) -> Outcome:
    """Does the anchor's own row name the concept being labelled?"""
    cells = place.rows.get(place.row, {})
    if not cells:
        return Outcome("row", "SKIP", "the anchor's row has no cells")
    text = cells[min(cells)]
    pattern = CONCEPT_MARKERS.get(row["concept_key"])
    if pattern is None or pattern.search(text):
        return Outcome("row", "PASS", f"tr[{place.row}] label {text[:56]!r}")
    return Outcome(
        "row",
        "FLAG",
        f"tr[{place.row}] label {text[:56]!r} does not mention {row['concept_key']}",
    )


#: A cell that states a change rather than a level: a bare percentage, in
#: brackets or not. Distinguished from a *heading* that names a change column,
#: which is what `_CHANGE` matches.
#: The bracket may close on either side of the sign - OVS writes ``(21) %``,
#: AT&S writes ``(13,8 %)`` - and a pattern that assumes one of them silently
#: finds no change at all.
_PERCENTAGE = re.compile(r"^\(?\s*-?\d[\d.,\s]*\s*\)?\s*%\s*\)?$")


def _reconcile_unheaded(place: TablePlace, row: dict[str, str]) -> Outcome:
    """Reconcile against a printed percentage when there is no dated heading.

    OVS puts its two Scope 2 rows in a table whose only row above them is a
    section title, so `dated_heading` finds nothing and the header-based check
    skips. But the row still states its own change - ``43.717 | 34.459 | 35.377
    | N/A | N/A | (21) %`` - and only one pairing reproduces it: 34.459 against
    43.717 gives -21.2%.

    **What a pass here does and does not mean.** It says the anchor behaves like
    the *later* value of a change the table itself prints, which is real
    evidence and discriminates: anchoring 43.717 instead would give +26.9%, both
    the wrong sign and the wrong magnitude, because the denominator moves too.
    It does not say the anchor is the reporting year - nothing here names a
    year. That is why it is reported as a reconciliation rather than folded in
    silently, and why the column check still SKIPs rather than inheriting this.

    Ambiguity is refused, not resolved: if two different baselines reproduce the
    same printed change, the row cannot distinguish them and this says so.
    """
    cells = place.rows.get(place.row, {})
    current = _decimal(row["value_reported"])
    if current is None or current == 0:
        return Outcome("arithmetic", "SKIP", "no dated heading, and the value did not parse")

    stated = [
        (position, text)
        for position, text in sorted(cells.items())
        if position != place.cell and _PERCENTAGE.match(text.strip())
    ]
    if not stated:
        return Outcome("arithmetic", "SKIP", "no dated heading, and the row prints no change")

    matches: list[str] = []
    for change_at, printed in stated:
        target = _decimal(printed)
        if target is None:
            continue
        for position, text in sorted(cells.items()):
            if position in (place.cell, change_at):
                continue
            previous = _decimal(text)
            if previous is None or previous == 0:
                continue
            derived = (current - previous) / previous * 100
            if abs(abs(derived) - abs(target)) <= tolerance_for(printed) and (derived < 0) == (
                "(" in printed or "-" in printed
            ):
                matches.append(
                    f"{row['value_reported']} against cell [{position}] {text} gives "
                    f"{derived:.1f}%, matching the printed {printed.strip()}"
                )

    if len(matches) == 1:
        return Outcome("arithmetic", "PASS", f"no dated heading; {matches[0]}")
    if not matches:
        return Outcome(
            "arithmetic",
            "FLAG",
            f"no dated heading, and no cell in tr[{place.row}] reproduces any printed "
            f"change from {row['value_reported']}",
        )
    return Outcome(
        "arithmetic",
        "SKIP",
        f"no dated heading, and {len(matches)} different pairings reproduce a printed "
        f"change - the row cannot tell them apart",
    )


def check_arithmetic(place: TablePlace, row: dict[str, str]) -> Outcome:
    """Reproduce the table's own year-on-year change from the recorded value."""
    cells = place.rows.get(place.row, {})
    # The change column is named in the same row that names the years, and only
    # there. Two earlier attempts got this wrong in opposite directions: taking
    # the row immediately above the anchor found AT&S's section sub-heading and
    # skipped a table that does print a change; scanning every row above found a
    # per cent sign inside a *data* row and picked a column at random.
    heading = dated_heading(place)
    if heading is None:
        return _reconcile_unheaded(place, row)
    header = heading[1]

    change_at = next(
        (
            position
            for position, text in sorted(header.items())
            if _CHANGE.search(text) and not years_named(text)
        ),
        None,
    )
    if change_at is None or change_at not in cells:
        return Outcome("arithmetic", "SKIP", "the table prints no year-on-year change")
    stated = _decimal(cells[change_at])
    current = _decimal(row["value_reported"])
    if stated is None or current is None:
        return Outcome("arithmetic", "SKIP", "the change or the value did not parse")

    # Find the prior year by what the heading *says*, not by which cell comes
    # first. AT&S prints its emissions table oldest-first and its energy table
    # newest-first, in the same report, so a positional rule silently skips
    # every reversed table - which is how this check reported "no earlier
    # figure" on a row that has one directly beside it.
    period = date.fromisoformat(row["period_end"])
    previous_at = next(
        (
            position
            for position, text in sorted(header.items())
            if position != place.cell
            and years_named(text)
            and max(years_named(text)) == period.year - 1
            and _decimal(cells.get(position, "")) not in (None, 0)
        ),
        None,
    )
    if previous_at is None:
        return Outcome("arithmetic", "SKIP", "no prior-year figure to compare against")
    previous = _decimal(cells[previous_at])
    assert previous is not None and previous != 0

    derived = (current - previous) / previous * 100
    printed = cells[change_at]
    if abs(abs(derived) - abs(stated)) <= tolerance_for(printed):
        return Outcome(
            "arithmetic",
            "PASS",
            f"{row['value_reported']} against {cells[previous_at]} gives "
            f"{derived:.1f}%, matching the printed {printed}",
        )
    return Outcome(
        "arithmetic",
        "FLAG",
        f"{row['value_reported']} against {cells[previous_at]} gives "
        f"{derived:.1f}%, but the table prints {printed}",
    )


#: How near a marker a figure has to be, in blocks, to count as "the document
#: appears to disclose this". Three either way covers a label and its row in the
#: markup filings, and a label and its wrapped continuation in the PDF-derived
#: ones.
_NEARBY = 3


def _near_a_figure(blocks: list[Block], index: int) -> bool:
    """Does a block within `_NEARBY` of this one parse as a figure?

    The gate is `_decimal`, which is a *value* parser rather than a containment
    test, and it is asymmetric in a way worth stating: it accepts prose that
    merely begins with a number - SKAGI's ``200,000 km per year. All electronic
    process and documents...`` - and rejects a number sitting mid-sentence -
    ``In parallel, Skagi procured approximately 82 Guarantees of Origin...``.

    It is left alone deliberately. Widening it to "contains a digit" would match
    the page furniture these PDF-derived filings repeat every page or so
    (``Consolidated Financial Statements 31 December 2025 104``) and flag
    essentially every absence, and the measured FLAG/PASS split over the whole
    set would stop meaning anything. The asymmetry is instead compensated by
    reporting *every* hit rather than only the ones that pass this gate, so a
    block the gate cannot see is still put in front of the reader.
    """
    low = max(0, index - _NEARBY)
    high = min(len(blocks), index + _NEARBY + 1)
    return any(
        _decimal(flatten(blocks[position].text)) is not None for position in range(low, high)
    )


def check_absence(row: dict[str, str], blocks: list[Block]) -> Outcome:
    """Does the region mention this concept anywhere, next to a figure?

    An ``absent`` label is a claim that the filing does not disclose the figure,
    and it is the claim most likely to be wrong, because it is what an annotator
    records when they *failed to find* something rather than when they
    established it is not there. Half the gold set's value is in the absences -
    they are what measures false positives - so an unchecked absence is an
    unmeasured half.

    This is a recall check on the human, not a proposal. It reports that the
    concept's own words appear near a number and that the absence therefore
    deserves a second look; it never says which number, because that is the
    judgement the gold set exists to capture.

    **Every hit is reported, and none is quoted.** Both halves were learned from
    SKAGI's `scope2_market`, 2026-08-08. The check used to return at the first
    hit whose neighbourhood held a figure and quote that figure, which here was
    block 68 ``...prevention operations both through marketing...`` beside
    ``200,000 km per year``: a false positive on `market`, quoted convincingly
    enough to be dismissed. Dismissing it also discarded the six other hits the
    reader never saw - among them block 89, ``renewable energy on a market-based
    basis, thereby reducing Scope 2 emissions from electricity to zero``, and
    block 176, the footnote ``Effects of Guarantees of Origins (GO's) for
    Market-Based Electricity``, which are the only two places in that filing
    that bear on the question. A check whose single example is its weakest one
    teaches the reader to ignore it.

    So the evidence now lists every block that names the concept, in document
    order, marking rather than sorting: ordering by which ones sit near a figure
    would teach the annotator where a machine expects figures to be, the same
    objection `annotate_gold` makes to ranking its candidate list. Quoting is
    dropped entirely - a marker hit's own text is what made a `km` figure read
    as an emissions disclosure.

    The FLAG/PASS boundary is unchanged: still FLAG when any hit sits within
    `_NEARBY` of a figure. Only what gets reported changed, so the measured
    split over the whole set stays comparable.

    Matching is whitespace-insensitive *and* compatibility-folded, on purpose.
    Glaston writes ``Scope 1`` either side of a newline and KN Energies writes
    ``fi`` as a single ligature codepoint, so a literal search finds nothing in
    either - the exact blind spots that produce a wrong absence in the first
    place, and an audit sharing them would confirm the error instead of catching
    it. Private-use glyphs cannot be folded, so a filing carrying them can still
    hide its own words from this check; that residue is reported by
    `survey_gold` rather than silently tolerated here. SKAGI is the measured
    case: its footnote 4 reads ``Locaon-Based``, so no `scope2_location`
    marker can reach it and that concept's PASS is a blind spot rather than
    evidence.
    """
    # The strict vocabulary, not the one used for locating. `market` alone
    # matches "marketing" and "marketplace"; on SKAGI it flagged three times
    # before reaching the sentence that actually discusses a market-based basis.
    pattern = absence_marker(row["concept_key"])
    if pattern is None:
        return Outcome("absence", "SKIP", f"no marker defined for {row['concept_key']}")

    hits = [index for index, block in enumerate(blocks) if pattern.search(fold(block.text))]
    if not hits:
        return Outcome("absence", "PASS", "the climate region never names this concept")

    near = {index for index in hits if _near_a_figure(blocks, index)}
    listing = ", ".join(f"{index + 1}*" if index in near else str(index + 1) for index in hits)
    if near:
        return Outcome(
            "absence",
            "FLAG",
            f"named at {len(hits)} block(s) in document order: {listing} "
            f"(* = a figure within {_NEARBY} blocks); read them all before you "
            f"confirm the absence",
        )
    return Outcome(
        "absence",
        "PASS",
        f"named at {len(hits)} block(s) in document order: {listing}; "
        f"none within {_NEARBY} blocks of a figure",
    )


def check_round_trip(row: dict[str, str]) -> Outcome:
    """Does the canonical value still follow from what was printed?"""
    base = propose_canonical(row["value_reported"])
    proposal, _ = scale_proposal(base, row["unit_reported"], row["concept_key"])
    if proposal is None:
        return Outcome("round trip", "SKIP", "the printed unit needs a human conversion")
    try:
        matches = Decimal(proposal) == Decimal(row["value"])
    except InvalidOperation:
        return Outcome("round trip", "FLAG", f"value {row['value']!r} is not a decimal")
    if matches:
        return Outcome(
            "round trip",
            "PASS",
            f"{row['value_reported']} {row['unit_reported']} derives {proposal}",
        )
    return Outcome(
        "round trip",
        "FLAG",
        f"{row['value_reported']} {row['unit_reported']} derives {proposal}, "
        f"but the row records {row['value']}",
    )


def layout_place(
    blocks: list[Block],
    index: int,
    tolerance: float = LINE_TOLERANCE,
) -> TablePlace | None:
    """The anchor's table as the *page* draws it, for filings with no markup.

    Five of the eight filings left to annotate carry no ``<table>`` element, so
    `table_place` returns nothing and the column, row-label and arithmetic checks
    all skip - roughly 35 of the 50 rows, whose column only a human ever
    verified. That is the largest disclosed weakness of the set, and the geometry
    the layout channel already recovers can close part of it.

    **This is a second channel, not a second opinion.** The annotator reads the
    rendered text; this reads position classes resolved against the document's
    own stylesheet. They fail in different ways, which is the only thing that
    makes a second check worth running. It still never says what the answer
    should be.

    **Columns are matched by position, never by ordinal.** A visual row has as
    many cells as it happens to have - a heading row with seven labels above a
    data row printing five figures is the case that breaks naive counting, and it
    is in this corpus. So every distinct ``left`` on the page is clustered into a
    shared grid first, and a cell's ordinal is its column in that grid. Two cells
    in different rows carry the same ordinal when they are drawn in the same
    place, and not otherwise.

    **Rows are ordered by document position, not by coordinate.** ``vertical``
    is ``bottom`` when the converter emits it and ``top`` when it does not, and
    the two run in opposite directions; ordering by `Block.start` is reading
    order either way.

    Returns ``None`` rather than a guess when the anchor has no geometry, or when
    `geometry_is_reliable` refuses the page - measured, that is 12 of 15 pages in
    KN Energies and 9 of 23 in Petrol, where a nested positioned container puts
    part of the page on a second origin. A refused page yields nothing.

    **What this recovers, and what it does not.** Measured on Floridienne's five
    markup-free rows: the visual row is recovered and the row-label check runs on
    all of them, which it could not before. The *column* check still skips, and
    the reason is structural rather than a missing feature. A figure and the year
    heading above it are drawn at different ``left`` values - the Scope 1 anchor
    lands at column 8 while ``2025`` sits at column 10 - because they are aligned
    differently, and these converters give text elements no width to reconcile
    them with: 0 of 1,231 blocks resolve one, the stylesheet's ``width``
    declarations belonging to viewer chrome. Matching the nearest heading instead
    would pick ``2024`` as readily as ``2025``, manufacturing exactly the
    prior-year error this check exists to catch, so it abstains.
    """
    anchor = blocks[index]
    if anchor.layout is None or anchor.layout.vertical is None or anchor.layout.left is None:
        return None

    page = page_key(anchor.xpath)
    on_page = [
        block
        for block in blocks
        if page_key(block.xpath) == page
        and block.layout is not None
        and block.layout.vertical is not None
        and block.layout.left is not None
    ]
    if len(on_page) < 2:
        return None

    bands = _cluster(sorted({_vertical(block) for block in on_page}), tolerance)
    grouped: dict[float, list[Block]] = {}
    for block in on_page:
        grouped.setdefault(bands[_vertical(block)], []).append(block)

    # Reuse the audited reliability test rather than restate its two tells here.
    # A page measured from two origins produces rows that look entirely
    # reasonable and splice unrelated content together.
    as_rows = [
        TableRow(
            xpath=page,
            cells=tuple(
                TableCell(index=position, xpath=block.xpath, blocks=(block,))
                for position, block in enumerate(sorted(members, key=_horizontal), start=1)
            ),
            vertical=vertical,
        )
        for vertical, members in grouped.items()
    ]
    if not geometry_is_reliable(as_rows):
        return None

    columns = _cluster(sorted({_horizontal(block) for block in on_page}), tolerance)
    ordinal_of = {
        representative: position
        for position, representative in enumerate(sorted(set(columns.values())), start=1)
    }

    ordered = sorted(grouped.items(), key=lambda item: min(block.start for block in item[1]))
    rows: dict[int, dict[int, str]] = {}
    anchor_row: int | None = None
    for position, (_, members) in enumerate(ordered, start=1):
        cells: dict[int, str] = {}
        for block in members:
            column = ordinal_of[columns[_horizontal(block)]]
            cells[column] = (cells.get(column, "") + " " + flatten(block.text)).strip()
            if block.xpath == anchor.xpath:
                anchor_row = position
        rows[position] = cells

    if anchor_row is None:  # pragma: no cover - the anchor is always on its own page
        return None
    return TablePlace(
        table=page,
        row=anchor_row,
        cell=ordinal_of[columns[_horizontal(anchor)]],
        rows=rows,
    )


def _vertical(block: Block) -> float:
    assert block.layout is not None and block.layout.vertical is not None
    return block.layout.vertical


def _horizontal(block: Block) -> float:
    assert block.layout is not None and block.layout.left is not None
    return block.layout.left


def audit_row(row: dict[str, str], blocks: list[Block]) -> Audit:
    if row["label_status"].strip() == "absent":
        return Audit(
            row["entity_name"],
            row["concept_key"],
            [check_absence(row, blocks)],
            row.get("notes", ""),
        )
    outcomes = [check_round_trip(row)]
    index = next((i for i, block in enumerate(blocks) if block.xpath == row["xpath"]), None)
    if index is None:
        outcomes.append(Outcome("anchor", "FLAG", "the xpath is not in the climate region"))
        return Audit(row["entity_name"], row["concept_key"], outcomes, row.get("notes", ""))

    # Markup first, always. A real `tr` states the author's intent; geometry only
    # infers it, and the inference is refused on a page it cannot trust.
    place = table_place(blocks, index)
    if place is not None:
        outcomes.append(
            Outcome("anchor", "PASS", f"tr[{place.row}] td[{place.cell}] of {place.table}")
        )
    else:
        place = layout_place(blocks, index)
        if place is None:
            outcomes.append(
                Outcome(
                    "table",
                    "SKIP",
                    "no table markup, and the page geometry is absent or unreliable",
                )
            )
            return Audit(row["entity_name"], row["concept_key"], outcomes, row.get("notes", ""))
        outcomes.append(
            Outcome(
                "anchor",
                "PASS",
                f"visual row {place.row}, column {place.cell} of page {place.table} "
                "(geometry, not markup)",
            )
        )
    outcomes.append(check_column(place, row))
    outcomes.append(check_row_label(place, row))
    outcomes.append(check_arithmetic(place, row))
    return Audit(row["entity_name"], row["concept_key"], outcomes, row.get("notes", ""))


#: The checks worth reporting coverage for. `anchor` and `table` are plumbing -
#: they say whether the row could be examined at all, not whether it was
#: examined well.
_REPORTED = ("column", "row", "arithmetic", "round trip", "absence")


def coverage(audits: list[Audit]) -> str:
    """How much verification each check actually delivered.

    Written because the audit is far weaker on half the corpus than on the
    other, and a per-row listing hides it. AT&S is markup, so its column
    ordinals come from the document and a prior-year mistake is caught.
    Floridienne renders the same table as positioned text, so there are no cell
    positions, the column check cannot run, and the annotator's reading of the
    heading is the only control there is.

    That asymmetry is a property of the corpus and not a defect to be patched
    over: a rule that recovered the column from block positions would have to
    guess which run of years is the heading, and one that occasionally FLAGS a
    correct row is worse than none, because it teaches the reader to ignore
    flags. Reporting the gap is the honest alternative to hiding it.
    """
    if not audits:
        return ""
    lines = ["", "what was actually verified:"]
    for check in _REPORTED:
        verdicts = [
            outcome.verdict
            for audit in audits
            for outcome in audit.outcomes
            if outcome.check == check
        ]
        if not verdicts:
            continue
        checked = sum(1 for verdict in verdicts if verdict != "SKIP")
        lines.append(
            f"  {check:<11} {checked}/{len(verdicts)} rows"
            + ("" if checked == len(verdicts) else f", {len(verdicts) - checked} not verifiable")
        )
    unverifiable = [
        audit
        for audit in audits
        if any(o.check == "table" and o.verdict == "SKIP" for o in audit.outcomes)
    ]
    if unverifiable:
        filings = sorted({audit.filing[:28] for audit in unverifiable})
        lines.append(f"  {len(unverifiable)} row(s) sit outside table markup, so column, row and")
        lines.append(f"  arithmetic cannot be checked at all: {', '.join(filings)}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("worksheet", type=Path)
    parser.add_argument("--documents", type=Path, default=Path("data/documents.parquet"))
    args = parser.parse_args()

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")

    try:
        rows = read_csv_rows(args.worksheet, GOLD_COLUMNS)
        records = document_records(args.documents)
    except (GoldEvaluationError, OSError, csv.Error) as exc:
        parser.exit(2, f"audit error: {exc}\n")

    present = [row for row in rows if row["label_status"].strip() == "present"]
    absent = [row for row in rows if row["label_status"].strip() == "absent"]
    if not present and not absent:
        print("nothing labelled yet")
        return 0

    cache: dict[str, list[Block]] = {}
    audits: list[Audit] = []
    # Both kinds. Auditing only the present rows would leave the absences - the
    # half that measures false positives - exactly as unchecked as before.
    for row in [labelled for labelled in rows if labelled["label_status"].strip()]:
        filing = row["filing_id"]
        if filing not in cache:
            try:
                cache[filing] = _blocks_for(row, records[filing])
            except (OSError, KeyError, ValueError, zipfile.BadZipFile) as exc:
                print(f"{row['entity_name']}: cannot parse: {exc}")
                continue
        audits.append(audit_row(row, cache[filing]))

    for audit in audits:
        print(f"\n{audit.filing[:44]}  {audit.concept}")
        for outcome in audit.outcomes:
            print(f"  {outcome.verdict:<5} {outcome.check:<11} {outcome.evidence}")

    flagged = [audit for audit in audits if audit.flags]
    print(f"\n{len(present)} present and {len(absent)} absent rows audited.")
    print(coverage(audits))
    if flagged:
        print(f"{len(flagged)} need a second look:")
        for audit in flagged:
            for outcome in audit.flags:
                print(f"  {audit.filing[:30]} {audit.concept} [{outcome.check}] {outcome.evidence}")
            if audit.notes.strip():
                # The annotator may already have answered this. Showing what
                # they wrote is the difference between a flag that prompts a
                # second look and one that demands the same look twice.
                print(f"      annotator's note: {audit.notes.strip()[:150]}")
        print("\nNothing was changed. A FLAG means the document disagrees with the")
        print("annotation; what the answer should be is the annotator's call.")
        return 1
    print("no disagreement between the annotations and the documents.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
