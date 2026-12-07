"""Recover semantic table rows from the XPath-bearing block stream.

No second DOM is needed.  ``lxml.getpath()`` encodes the table, row, and cell
ancestry in every block XPath, including reports where a cell contains several
nested ``div`` elements.  Grouping on those prefixes preserves both visual row
semantics and the original block-level provenance.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from esrsdata.documents import Block, ParsedDocument, Region
from esrsdata.documents.layout import page_key

__all__ = [
    "RowKind",
    "RowProfile",
    "Table",
    "TableCell",
    "TableRow",
    "classify_row",
    "detect_all_tables",
    "detect_layout_tables",
    "detect_tables",
    "page_furniture",
    "row_profile",
    "segment_layout_table",
]

#: Blocks whose page-relative vertical coordinates differ by less than this many
#: pixels are on the same visual line. Below a typical line height so adjacent
#: lines stay apart, and above the sub-pixel jitter converters emit.
LINE_TOLERANCE = 4.0

_TABLE_BLOCK = re.compile(
    r"^(?P<table>.*?/table(?:\[\d+\])?)"
    r"(?P<section>/(?:thead|tbody|tfoot)(?:\[\d+\])?)?"
    r"/(?P<row>tr(?:\[\d+\])?)"
    r"/(?P<cell>t[dh](?:\[(?P<index>\d+)\])?)"
    r"(?:/|$)"
)


@dataclass(frozen=True)
class TableCell:
    """One physical HTML cell, possibly represented by several text blocks.

    :param index: The zero-based column index of this cell within its row.
    :param xpath: The absolute XPath to the block element containing the cell.
    :param blocks: The sequence of parsed text blocks contained within this cell.
    """

    index: int
    xpath: str
    blocks: tuple[Block, ...]

    @property
    def text(self) -> str:
        return " ".join(block.text for block in self.blocks)

    @property
    def start(self) -> int:
        return self.blocks[0].start

    @property
    def end(self) -> int:
        return self.blocks[-1].end


@dataclass(frozen=True)
class TableRow:
    """A row in document order.

    Rows arrive from two places. In native XHTML :attr:`xpath` addresses the
    ``tr`` element itself and :attr:`vertical` is ``None``. In PDF-derived
    filings there is no row element, so :attr:`xpath` addresses the page
    container - still a real, resolvable XPath, never a synthetic one - and
    :attr:`vertical` carries the page-relative coordinate the row was clustered
    on. Consumers that only read ``cells`` need not care which they have.

    :param xpath: The absolute XPath to the block element containing the row.
    :param cells: A sequence of :class:`TableCell` representing the row's content.
    :param vertical: Page-relative vertical coordinate for a row recovered from geometry.
    """

    xpath: str
    cells: tuple[TableCell, ...]
    #: Page-relative vertical coordinate for a row recovered from geometry.
    vertical: float | None = None

    @property
    def text(self) -> str:
        return " | ".join(cell.text for cell in self.cells)

    @property
    def start(self) -> int:
        return self.cells[0].start

    @property
    def end(self) -> int:
        return self.cells[-1].end


RowKind = Literal["noise", "data", "header", "prose"]

#: A period label, not a value. Years are the commonest false positive: a column
#: headed "2024" is a header, a cell containing "2024" is not a measurement.
_PERIOD = re.compile(
    r"^(?:FY|CY|EX)?\s?(?:19|20)\d{2}(?:\s?[/\-‑–]\s?(?:\d{2}|(?:19|20)\d{2}))?$",
    re.IGNORECASE,
)

#: Footnote markers - "(1)", "(2)(3)", "4)" - which otherwise read as values and
#: turn a caption row into a data row.
_FOOTNOTE = re.compile(r"^(?:\(\d{1,3}\)){1,3}$|^\d{1,2}\)$")

#: Anything numeric once separators, signs, percent and brackets are allowed.
_VALUE = re.compile(r"^[(\-–−+]?\s*\d[\d.,']*(?:\s+[\d.,']+)*\s*%?\s*\)?$")

#: Transparent to the profile: a unit qualifies a value, it is not one.
_UNIT = re.compile(
    r"^(?:t|kt|Mt|kg|tCO2e?q?|tCO2-?eq|MWh|GWh|kWh|GJ|TJ|MJ|%|€|EUR|USD|m3|m²|FTE)$",
    re.IGNORECASE,
)

#: Words that mark a row as a caption even when it carries a stray number.
#: Multilingual because the corpus is; absence of a match is never disqualifying.
_HEADER_WORDS = re.compile(
    r"year|total|change|target|baseline|reference|unit|scope|"
    r"ann[ée]e|cible|r[ée]f[ée]rence|valeur|d[ée]part|[ée]cart|r[ée]sultat|unit[ée]|"
    r"jahr|ziel|basis|einheit|ver[äa]nderung|"
    r"anno|obiettivo|valore|unit[àa]|variazione|"
    r"a[ñn]o|objetivo|unidad|"
    r"leto|cilj|enota|metai|tikslas|vienetas|"
    r"år|mål|enhed|enhet|tavoite|yksikk[öo]",
    re.IGNORECASE,
)

#: A short non-ASCII run is a decoding artefact, not a word. One filing renders
#: a subscript as a two-character sequence at the end of every data line, which
#: would otherwise hide the numeric tail.
_SHORT_NOISE = re.compile(r"^[^\x00-\x7f]{1,3}$")

_WORD = re.compile(r"[^\W\d_]{2,}", re.UNICODE)


@dataclass(frozen=True)
class RowProfile:
    """What a row is made of, once units and footnotes are seen through.

    :param values: The number of cells containing a numeric value.
    :param periods: The number of cells containing a period label (e.g. 'FY2024').
    :param words: The number of words in the row.
    :param cells: The total number of cells in the row.
    """

    values: int
    periods: int
    words: int
    cells: int

    @property
    def is_empty(self) -> bool:
        return self.cells == 0


def _tokens(text: str) -> list[str]:
    return [token for token in re.split(r"\s+", text.strip()) if token]


#: A bare one- or two-digit integer: no separator, no decimal, no sign, no
#: percent. On its own it is a measurement; after a word in the same cell it is
#: an ordinal belonging to the label.
_SMALL_INTEGER = re.compile(r"^\d{1,2}$")

#: A row that reduces to nothing but a bare one-, two- or three-digit number -
#: no label, no unit, no separator, no other cell. On Petrol's div[239] this
#: shape is a footnote-reference mark ("112", "113") rendered on its own
#: visual line; on What's Cooking's Capex page ("134", a "Sum of alignment per
#: objective" total) the identical shape is a real value. One row cannot tell
#: the two apart - see :func:`_is_isolated_number_row` and its use in
#: :func:`segment_layout_table`, which asks a narrower question two such rows
#: *can* answer: are they corroborating each other, or only resembling each
#: other?
_ISOLATED_NUMBER = re.compile(r"^\d{1,3}$")


def _is_isolated_number_row(row: TableRow) -> bool:
    """Whether ``row`` is nothing but a bare one-, two- or three-digit number.

    Used only to decide what counts as corroboration in
    :func:`segment_layout_table`: two data rows of this exact shape, with
    nothing else nearby, are exactly Petrol's div[239] false table (two
    footnote-reference marks, "112" and "113", bridging an otherwise
    prose-only page). A single row of this shape sitting next to a real,
    differently-shaped data row - What's Cooking's "134" next to "Total Capex
    4.9% 22,223 ..." - is not asked to corroborate anything by itself; the
    other row already does.
    """
    tokens = _tokens(row.text.replace("|", " "))
    return len(tokens) == 1 and bool(_ISOLATED_NUMBER.match(tokens[0]))


def _tail_class(cell_text: str) -> str | None:
    """What the cell *ends* in, ignoring trailing units and footnote markers.

    Taking the tail rather than scanning the whole cell is what separates a
    label that happens to contain a number ("Scope 3.1 purchased goods") from a
    measurement ("purchased goods 122 900").

    One exception, and it matters more than it looks: **"Scope 1" ends in a
    digit.** Counting that as a value made a header row reading
    ``| Scope 1 | Scope 2 | Scope 3 |`` profile as data, which would put the
    header search below the header. A small bare integer following a word in the
    same cell is therefore part of the label, not a measurement - real figures
    carry separators, decimals, signs or units, or stand alone in their cell.
    """
    tokens = _tokens(cell_text)
    if not tokens:
        return None
    for position, token in enumerate(reversed(tokens)):
        if _UNIT.match(token) or _FOOTNOTE.match(token) or _SHORT_NOISE.match(token):
            continue
        if _PERIOD.match(token):
            return "period"
        if _VALUE.match(token):
            trailing = position == len(tokens) - 1
            if _SMALL_INTEGER.match(token) and not trailing:
                return "word"
            return "value"
        return "word"
    return None


def row_profile(row: TableRow) -> RowProfile:
    """Count what the row's cells end in."""
    values = periods = 0
    for cell in row.cells:
        kind = _tail_class(cell.text)
        if kind == "value":
            values += 1
        elif kind == "period":
            periods += 1
    words = len(_WORD.findall(row.text))
    return RowProfile(values=values, periods=periods, words=words, cells=len(row.cells))


def _looks_like_prose(row: TableRow) -> bool:
    text = row.text.strip()
    if len(_WORD.findall(text)) < 4:
        return False
    if text.endswith((",", ";", ".")):
        return True
    first = next((c for c in text if c.isalpha()), "")
    return bool(first) and first.islower()


def caption_words(row: TableRow) -> int:
    """Words excluding the stub column, which names the row rather than a column.

    Not underscore-prefixed: :mod:`esrsdata.extract.headers` reads it too, to
    score header rows the same way :func:`classify_row` weighs them.
    """
    cells = row.cells[1:] if len(row.cells) >= 3 else row.cells
    return sum(len(_WORD.findall(cell.text)) for cell in cells)


def classify_row(row: TableRow) -> RowKind:
    """What role this row plays in its table.

    ``noise`` rows are transparent: a stray fragment on its own visual line,
    such as the ``2`` of a broken ``CO2``, must not stop a header search.
    """
    profile = row_profile(row)
    tokens = _tokens(row.text.replace("|", " "))
    if profile.words == 0 and len(tokens) <= 2 and all(len(t) <= 2 for t in tokens):
        return "noise"
    if (
        profile.values >= 1
        and profile.values >= profile.periods
        and (profile.values >= 2 or profile.words <= 6)
    ):
        return "data"
    if _looks_like_prose(row):
        return "prose"
    return "header" if caption_words(row) <= 12 else "prose"


@dataclass(frozen=True)
class Table:
    """A semantic HTML table reconstructed from block XPaths.

    :param xpath: The absolute XPath to the block element containing the table.
    :param rows: A sequence of :class:`TableRow` representing the table's contents.
    :param geometry_reliable: False when this page's coordinates cannot be trusted,
                              because a nested positioned container gives part of it
                              a second origin. Markup tables are always reliable; see
                              :func:`geometry_is_reliable`.
    :param segmented: Whether this object is one table or a container of several.
                      A markup ``<table>`` is a table because its author said so.
                      A layout "table" is currently a whole *page*, which may hold
                      prose, headings and several unrelated tables, and nothing has
                      yet split it. Anything that reasons about a table's structure -
                      column headers above all - must refuse an unsegmented one
                      rather than answer from a page.
    """

    xpath: str
    rows: tuple[TableRow, ...]
    geometry_reliable: bool = True
    segmented: bool = True

    @property
    def start(self) -> int:
        return self.rows[0].start

    @property
    def end(self) -> int:
        return self.rows[-1].end


def detect_tables(document: ParsedDocument, region: Region | None = None) -> list[Table]:
    """Return semantic tables overlapping ``region`` in document order."""
    blocks = document.blocks if region is None else document.blocks_in(region.start, region.end)
    grouped: dict[str, dict[str, dict[tuple[int, str], list[Block]]]] = {}

    for block in blocks:
        match = _TABLE_BLOCK.match(block.xpath)
        if match is None:
            continue
        table_path = match.group("table")
        row_path = f"{table_path}{match.group('section') or ''}/{match.group('row')}"
        # An unindexed first td/th is XPath position one.
        cell_index = int(match.group("index") or 1)
        cell_path = f"{row_path}/{match.group('cell')}"
        grouped.setdefault(table_path, {}).setdefault(row_path, {}).setdefault(
            (cell_index, cell_path), []
        ).append(block)

    tables: list[Table] = []
    for table_path, row_groups in grouped.items():
        rows = _build_table_rows(row_groups)
        if rows:
            tables.append(Table(xpath=table_path, rows=tuple(rows)))
    return sorted(tables, key=lambda table: table.start)


def _build_table_rows(row_groups: dict[str, dict[tuple[int, str], list[Block]]]) -> list[TableRow]:
    rows: list[TableRow] = []
    for row_path, cell_groups in row_groups.items():
        cells = tuple(
            TableCell(index=index, xpath=cell_path, blocks=tuple(cell_blocks))
            for (index, cell_path), cell_blocks in sorted(
                cell_groups.items(), key=lambda item: item[1][0].start
            )
        )
        if cells:
            rows.append(TableRow(xpath=row_path, cells=cells))
    rows.sort(key=lambda row: row.start)
    return rows


#: A nested container's origin sits at or near zero, far below a page body that
#: runs into the hundreds or thousands. Coordinates below this are the tell.
_ORIGIN_BAND = 60.0

#: How far apart the two bands must be before a page is called into question.
_ORIGIN_GAP = 200.0


def geometry_is_reliable(rows: Sequence[TableRow]) -> bool:
    """Whether a page's coordinates describe one coordinate system.

    ``page_key`` takes two nesting levels. A table wrapped in a *further* nested
    positioned container is measured from that container's origin instead of the
    page's, so its rows land in a band near zero while the page body runs in the
    hundreds. Clustering then mixes the two, and the damage is silent: the rows
    look entirely reasonable and splice unrelated content together.

    Measured incidence across the sample, by page: Petrol 9 of 23, KN Energies 12
    of 15, SIT 9 of 26, Vilkyskiu 9 of 11 - four of the ten filings the layout
    channel was supposed to unlock. Bunker Holding shows 1 of 27.

    Two tells, either sufficient:

    * **Collapsed columns.** Two or more cells of one clustered row share an
      identical ``left``. Real columns do not coincide; cells reporting their
      container's origin do.
    * **A second origin.** The coordinates split into two groups separated by a
      wide gap, with the lower group sitting at the origin **and holding at
      least two rows**. That last condition matters: a single element at
      ``bottom: 3px`` is a page footer, which is legitimate and harmless. The
      bands seen in the corpus span tens to hundreds of pixels - Petrol's runs 3
      to 229 on a page whose body is in the thousands.

    A page that fails is not repaired, it is refused: an unreliable page should
    yield nothing rather than a guess.
    """
    verticals = sorted(row.vertical for row in rows if row.vertical is not None)
    if not verticals:
        return True

    for row in rows:
        lefts = [
            cell.blocks[0].layout.left
            for cell in row.cells
            if cell.blocks and cell.blocks[0].layout and cell.blocks[0].layout.left is not None
        ]
        if len(lefts) != len(set(lefts)):
            return False

    if len(verticals) >= 4:
        gaps = [(verticals[i + 1] - verticals[i], i) for i in range(len(verticals) - 1)]
        widest, index = max(gaps)
        if widest > _ORIGIN_GAP and verticals[0] < _ORIGIN_BAND and index >= 1:
            return False
    return True


#: How wide a single cluster of coordinates may grow, as a multiple of the
#: tolerance. Without a cap, a run of coordinates each within tolerance of its
#: neighbour would chain into one arbitrarily tall "line".
_CLUSTER_WIDTH = 1.5


def _cluster(coordinates: list[float], tolerance: float) -> dict[float, float]:
    """Map each coordinate to its cluster representative.

    Single linkage on sorted input, capped in total width so a gradual run
    cannot chain unboundedly. Deterministic: the answer depends only on the set
    of coordinates, never on the order blocks were encountered.
    """
    representative: dict[float, float] = {}
    if not coordinates:
        return representative
    start = previous = coordinates[0]
    members = [start]
    for value in coordinates[1:]:
        joins = value - previous < tolerance and value - start <= tolerance * _CLUSTER_WIDTH
        if joins:
            members.append(value)
        else:
            for member in members:
                representative[member] = start
            start, members = value, [value]
        previous = value
    for member in members:
        representative[member] = start
    return representative


def detect_layout_tables(
    document: ParsedDocument,
    region: Region | None = None,
    tolerance: float = LINE_TOLERANCE,
) -> list[Table]:
    """Recover rows from page geometry, for filings with no table markup.

    Twelve of nineteen filings in the sample that name a GHG Scope contain no
    ``<table>`` element at all; their visible tables are runs of positioned
    ``div`` elements. Clustering those on their vertical coordinate reproduces
    the rows a reader sees, and returns them through the same :class:`Table`
    interface as markup tables so the extractor keeps one code path.

    **Clustering is per page.** Coordinates restart in every page container, so
    grouping on the coordinate alone splices unrelated pages into one row - a
    failure that produces plausible-looking nonsense rather than an error. One
    :class:`Table` is emitted per page, rows ordered top to bottom.
    """
    blocks = document.blocks if region is None else document.blocks_in(region.start, region.end)
    positioned = [block for block in blocks if block.layout and block.layout.vertical is not None]
    if not positioned:
        return []

    # Group by page first, then cluster the coordinates deterministically.
    #
    # An earlier version assigned each block to the first existing key within
    # tolerance as it walked the blocks in document order. That made the result
    # depend on which block happened to be seen first: three coordinates 3.5px
    # apart could come out as one line or two purely by arrival order. Sorting
    # the distinct coordinates and growing clusters with a hard width cap makes
    # the answer a property of the page rather than of the traversal.
    by_page: dict[str, list[Block]] = {}
    for block in positioned:
        by_page.setdefault(page_key(block.xpath), []).append(block)

    pages: dict[str, dict[float, list[Block]]] = {}
    for page, page_blocks in by_page.items():
        coordinates = sorted(
            {
                block.layout.vertical
                for block in page_blocks
                if block.layout and block.layout.vertical is not None
            }
        )
        clusters = _cluster(coordinates, tolerance)
        lines: dict[float, list[Block]] = {}
        for block in page_blocks:
            assert block.layout is not None and block.layout.vertical is not None
            lines.setdefault(clusters[block.layout.vertical], []).append(block)
        pages[page] = lines

    tables: list[Table] = []
    for page, lines in pages.items():
        rows = _build_page_rows(page, lines)
        if rows:
            tables.append(
                Table(
                    xpath=page,
                    rows=tuple(rows),
                    geometry_reliable=geometry_is_reliable(rows),
                    # One page, not one table. Callers that want real tables
                    # segment this output themselves; see segment_layout_table.
                    segmented=False,
                )
            )
    return sorted(tables, key=lambda table: table.start)


def _build_page_rows(page: str, lines: dict[float, list[Block]]) -> list[TableRow]:
    rows: list[TableRow] = []
    # A larger `bottom` sits higher on the page, so descending is reading
    # order. Where `top` was the source the order inverts; callers relying
    # on strict reading order should sort rows by `start` instead.
    for vertical in sorted(lines, reverse=True):
        ordered = sorted(
            lines[vertical],
            key=lambda b: (b.layout and b.layout.left) or 0.0,
        )
        cells = tuple(
            TableCell(index=index, xpath=block.xpath, blocks=(block,))
            for index, block in enumerate(ordered, start=1)
        )
        rows.append(TableRow(xpath=page, cells=cells, vertical=vertical))
    return rows


#: A cell holding nothing but a bare number - one to four digits, no
#: separator, no decimal, no sign - carries no identity across pages: it is a
#: page number, not content. Dropping such a cell before two rows are compared
#: is what lets a running header's varying page number stop hiding the fact
#: that everything else on the line is identical from page to page.
_BARE_NUMBER = re.compile(r"^\d{1,4}$")


def _furniture_signature(row: TableRow) -> tuple[str, ...] | None:
    """The row's cell texts with any bare page number made transparent.

    A running header or footer repeats verbatim on every page except for the
    page number itself, and the corpus places that number first on some pages
    and last on others. Dropping it rather than masking it in place makes both
    orders reduce to the same signature. Returns ``None`` when nothing but
    numbers is left: two blank rows must not count as matching "furniture".
    """
    kept = tuple(text for cell in row.cells if not _BARE_NUMBER.match(text := cell.text.strip()))
    return kept or None


#: How many distinct pages a row's :func:`_furniture_signature` must recur on
#: before :func:`page_furniture` calls it running furniture rather than
#: content. Measured on Bunker Holding: the running header/footer recurs on
#: 125 of 126 pages. Three is comfortably below any real repeat and
#: comfortably above what a short document - or a real caption that happens to
#: repeat once or twice - would ever produce by chance.
#:
#: The trade-off is not free: Bunker Holding's own cover pages carry a shorter
#: variant of the same header - "1 2 3 | Bunker Holding Annual Report
#: 2025/26 | <page>", missing the "Management's Review" cell - on only 2
#: pages, and that variant is deliberately let through rather than lowering
#: the threshold to 2. It produces no false table on either page in the
#: climate region, and a threshold of 2 would treat any real caption that
#: happens to appear twice, verbatim but for a trailing number, as furniture.
_MIN_FURNITURE_PAGES = 3


def page_furniture(pages: Sequence[Table]) -> frozenset[tuple[str, ...]]:
    """Row signatures that recur, verbatim but for a page number, across pages.

    Page furniture is not data. Before this existed, Bunker Holding's running
    header - "1 2 3 | Management's Review | Bunker Holding Annual Report
    2025/26 | <page>" - produced 25 of the 36 "tables" ``detect_all_tables``
    returned for that filing, one per page, each holding nothing but the
    header: a bare page number is a small integer alone in its cell, which
    ``classify_row`` reads as data with nothing here to say otherwise.

    **Only a page's first and last row are ever candidates for *this set*.**
    A running header or footer is, by definition, the outermost line of a
    page - a genuine subtotal such as "Group total | 1,390" recurs across a
    document's note pages too, but not as literally the first or last row on
    each one, so learning a signature from every row would treat that
    coincidence as furniture and delete real data. Restricting *what this
    function learns* to the two edge rows is what keeps the two apart without
    a lexicon of what running headers say.

    That restriction is about learning a signature, not about where it gets
    deleted. Once a signature is in the returned set, every row matching it -
    :func:`segment_layout_table` checks each row in the page, not only its
    edges - is dropped, wherever on the page it sits. TERME Čatež's running
    footer ("Letno poročilo družbe Terme Čatež d.d. in Skupine Terme Čatež za
    leto 2025") is learned from page edges but recurs mid-page too: measured
    across this filing's reliable pages, 50 of the 72 rows matching a
    furniture signature are not their page's first or last row, and every one
    of those mid-page copies is excluded exactly like the edge ones. The same
    filing shows the trade-off this buys as well as its cost:
    a genuine table caption, "TABELA GIBANJA NALOŽBENIH NEPREMIČNIN" (table of
    movement of investment properties), opens four different pages verbatim -
    the current and prior year each split the table in two - clears the
    :data:`_MIN_FURNITURE_PAGES` threshold exactly as a running header would,
    and is excluded from all four right along with it. Every data-classified
    exclusion inspected across the corpus has been genuine furniture; a
    repeated caption is the one case seen where something worth keeping is
    caught too, and it is a caption, never a value.

    Call once per document (or per region) over every page from
    :func:`detect_layout_tables`, then pass the result to every call of
    :func:`segment_layout_table` for that same document. Comparing signatures
    across a mix of unrelated documents would be meaningless - nothing calls
    this any other way.
    """
    seen_on: dict[tuple[str, ...], set[str]] = {}
    for page in pages:
        edges = {page.rows[0], page.rows[-1]} if page.rows else set()
        signatures = {
            signature for row in edges if (signature := _furniture_signature(row)) is not None
        }
        for signature in signatures:
            seen_on.setdefault(signature, set()).add(page.xpath)
    return frozenset(
        signature for signature, xpaths in seen_on.items() if len(xpaths) >= _MIN_FURNITURE_PAGES
    )


#: How many non-"data" rows may separate two "data" rows and still count as
#: the same table when a band grows downward. Measured on What's Cooking
#: Group (549300EOHIZUJWKQ3G67-2025-12-31-1-en, page
#: /html/body/div[71]/div[1]): the 3-row run "Sum of / alignment per /
#: objective 22" sits between the Opex breakdown row and the Opex total, and
#: must bridge them into one table; the 9-row run separating the Turnover
#: table's total from the Opex table's own header ("Reported KPI: Opex 2025"
#: plus a second "Breakdown by environmental objectives" heading and a second
#: wide header pair) must not, or a header from one sub-table would attach to
#: a value from the other. There is no margin on either side - 3 is the
#: largest value the corpus supports, not a round number.
#:
#: Raising this alone does not discriminate the way an earlier version of
#: this comment claimed. Petrol's div[239] - a page of pure narrative that
#: happens to carry footnote-reference numbers "112" and "113" rendered on
#: their own lines - has two such pairs: one 8 rows apart, one only 2. The
#: shipped value of 3 already bridges the closer pair, which by itself would
#: promote a prose-only page into a false table. What actually stops it is
#: :func:`_is_isolated_number_row`: two bare small numbers, and nothing else,
#: no longer corroborate each other in :func:`segment_layout_table`'s survival
#: check regardless of how close together they sit - see the real page in
#: ``tests/test_extract_tables_layout.py``. That fix, not this constant, is
#: what makes a looser gap threshold safe. Kept at 3 anyway, because
#: widening it was never validated against the rest of the corpus and this
#: round's job was fixing what discriminates, not re-tuning what does not
#: need to move.
#:
#: Dropping rows is a real, measured cost, not a safe one, and it happens in
#: two places, both counted rather than left silent. On the 12 markup-free
#: filings' reliable pages (climate region): :func:`page_furniture` excludes
#: 134 of 5,662 rows as running headers/footers, 58 of which ``classify_row``
#: would have called "data" - each one a Bunker- or Petrol-style false anchor
#: this exclusion is what stops. Separately, of the 269 rows that still
#: classify "data" *after* furniture is excluded, 68 land in no surviving
#: segment (59 was stale here at round 3's HEAD; round 3's own
#: :data:`_MIN_BAND_WIDE_CELLS` corroboration fix changed exactly this count
#: and the comment was never re-measured - re-run on the same 12-filing
#: scope, not a new one, and confirmed: 68) - mostly rows like What's
#: Cooking's Capex page's "5.2 100% 98 100%
#: 100% 100% 100%", an isolated single-cell data row more than
#: :data:`_MAX_GROW_ROWS` from the nearest wide row and more than this
#: constant from the nearest other data row. Merging two unrelated tables is
#: worse than dropping a real row, so the tighter value still wins on that
#: trade-off - but "safe" describes the choice, not the cost of it.
_MAX_BAND_GAP_ROWS = 3


def _bridges(left: int, right: int) -> bool:
    """Whether the rows strictly between two "data" row indices stay in a band."""
    return right - left - 1 <= _MAX_BAND_GAP_ROWS


#: How many rows :func:`_grow_upward` may climb from its anchor before it
#: stops, regardless of what it finds there. Without a cap, an unbroken run of
#: "header" and "noise" rows lets any multi-cell row rescue a band through
#: :data:`_MIN_BAND_WIDE_CELLS` no matter how far above the anchor it sits -
#: on a Bunker Holding page the running header at the very top is four cells
#: wide, and a page can carry dozens of "header"-classified rows beneath it
#: before the nearest real data row. Measured on the two real bands in the
#: corpus that climb the furthest to reach a genuine wide header - What's
#: Cooking's Turnover and Capex pages, both five rows - six leaves that margin
#: without reaching the Bunker row.
_MAX_GROW_ROWS = 6


def _grow_upward(kinds: Sequence[RowKind], first: int) -> int:
    """The topmost row index a band anchored at ``first`` should reach.

    Climbs through ``"header"`` and ``"noise"`` rows, bounded by
    :data:`_MAX_GROW_ROWS` - shape classification, not vocabulary, so this
    reads the exact signal ``_candidate_header_stack`` reads (the retained
    experimental path; the published :func:`find_headers` abstains). Stops at,
    and includes, the first ``"prose"`` row: that is deliberately inclusive,
    because the row most likely to need rescuing is exactly the one
    :func:`classify_row` gets wrong. A wide multi-cell header reads as prose
    once its caption word count passes the twelve-word cap (the ALSTOM case,
    see ``headers.py``'s own docstring) or once its column count does the
    same thing by a different route (see
    ``test_extract_tables_layout.py::TestSegmentLayoutTable`` for the
    What's Cooking case this rescues).

    Including that row changes nothing for ``_candidate_header_stack``: it
    only ever reads rows classified ``"header"``, and a ``"prose"`` row is
    invisible to it whether or not this function carried it into the band
    (:func:`find_headers` itself reads no rows at all). What including
    it changes is whether the band survives at all - its cell count is what
    :data:`_MIN_BAND_WIDE_CELLS` sees, and a wide row left outside the band
    cannot rescue anything.

    Stops *without* including a ``"data"`` row: that anchor belongs to an
    earlier band, and never absorbing it is what keeps two adjacent bands
    from sharing rows.
    """
    top = first
    index = first - 1
    while index >= 0 and first - index <= _MAX_GROW_ROWS:
        kind = kinds[index]
        if kind == "data":
            break
        top = index
        if kind == "prose":
            break
        index -= 1
    return top


#: A band with only one "data" row and no wide row nearby is exactly the
#: shape of the corpus's one measured `classify_row` false positive: AB "KN
#: Energies" (abknenergies-2025-12-31-en), page /html/body/div[2]/div[45],
#: v=170.8, "session of KNE Strategy 2050." - an ordinary sentence that
#: classifies "data" only because a bare year followed by a period matches
#: the value regex. A single such row must not, on its own, promote a
#: sentence into a one-row "table". Two data rows corroborate each other -
#: except two bare small numbers (see :func:`_is_isolated_number_row`), which
#: corroborate nothing but each other's shape; one data row next to a
#: genuinely wide row (a multi-cell header, as in the What's Cooking case
#: above) is real too. One data row with nothing wider than two cells
#: anywhere nearby is neither, and is dropped. "Nearby" means a real
#: neighbour: :func:`segment_layout_table` excludes the anchor row and any
#: sentence-shaped "prose" row (not a genuine wide header merely long enough
#: to misclassify - see the comment at that comparison) from the width count
#: it compares against this constant, since either one rescuing itself was
#: the actual mechanism behind two measured false tables (Bunker Holding's
#: div[1]/div[39] band and Incap's div[1]/div[66] band, both re-scoped to
#: nothing in ``docs/corpus-structure.md`` item 4).
_MIN_BAND_DATA_ROWS = 2
_MIN_BAND_WIDE_CELLS = 3


def segment_layout_table(
    table: Table, furniture: frozenset[tuple[str, ...]] = frozenset()
) -> tuple[Table, ...]:
    """Split one whole-page layout ``Table`` into the real tables it contains.

    A page-level ``Table`` from :func:`detect_layout_tables` is prose,
    headings, and however many distinct tables the page holds, in one row
    list. This finds contiguous row bands that are actually tabular and
    returns each as its own ``Table``, with ``segmented=True`` and
    ``geometry_reliable`` carried over unchanged. A page holding no table
    returns ``()``.

    ``furniture`` is the output of :func:`page_furniture` run over this
    table's whole document: signatures of rows that are a running header or
    footer rather than content. A row matching one is treated as ``"noise"``
    regardless of what :func:`classify_row` would say - it cannot seed a
    band, cannot corroborate one, and cannot inflate :data:`_MIN_BAND_WIDE_
    CELLS` from inside one - and it is dropped from every returned ``Table``,
    not merely reclassified. The default is the empty set, for callers (tests
    among them) that only have one page and no document-wide view to compare
    it against; passing nothing is a real, if weaker, answer, not a shortcut.

    Bands are anchored on ``classify_row(row) == "data"``, the one signal
    measured trustworthy on raw layout rows (see ``docs/corpus-structure.md``
    item 4) - not on cell count and not on the header/prose split, both of
    which misfire constantly on ordinary prose. Adjacent "data" rows join one
    band while the run between them is short (:data:`_MAX_BAND_GAP_ROWS`);
    otherwise a new band starts. Each band then grows upward
    (:func:`_grow_upward`, itself bounded by :data:`_MAX_GROW_ROWS`) to pick
    up its candidate header rows, and is kept only if it clears
    :data:`_MIN_BAND_DATA_ROWS` data rows or :data:`_MIN_BAND_WIDE_CELLS`
    cells somewhere inside it.

    Every returned row - furniture aside - is one of ``table``'s original
    ``TableRow`` objects, unchanged and in original order: this partitions
    rows, it never merges, reorders or rewrites them. A row that wraps across
    several physical lines (see the SA Floridienne case in
    ``docs/corpus-structure.md``, item 4) stays that many physical rows;
    re-deriving logical rows is separate, future work, not this function's
    job. A band whose data rows are real but too sparse for
    :data:`_MAX_GROW_ROWS`/:data:`_MAX_BAND_GAP_ROWS` to bridge - the same
    Capex page, once its running footer is excluded as furniture - can still
    be split into more pieces than the page actually holds, or drop a real
    row into none of them; that cost is measured, not silent, in
    ``docs/corpus-structure.md`` item 4, and re-scoped there rather than
    papered over here.

    Never called on an already-segmented (markup) table, and never called on
    a page whose ``geometry_reliable`` is ``False`` - the caller filters
    those first, exactly as :func:`detect_all_tables` already orders its own
    two steps.
    """
    if not table.rows:
        return ()
    is_furniture = [_furniture_signature(row) in furniture for row in table.rows]
    kinds = [
        "noise" if furnished else classify_row(row)
        for furnished, row in zip(is_furniture, table.rows, strict=True)
    ]
    data_indices = [index for index, kind in enumerate(kinds) if kind == "data"]
    if not data_indices:
        return ()

    clusters: list[list[int]] = [[data_indices[0]]]
    for index in data_indices[1:]:
        if _bridges(clusters[-1][-1], index):
            clusters[-1].append(index)
        else:
            clusters.append([index])

    segments: list[Table] = []
    for cluster in clusters:
        band = range(_grow_upward(kinds, cluster[0]), cluster[-1] + 1)
        # A bare small number counts as data (it may be a real total, as on
        # What's Cooking's Capex page) but cannot corroborate another row of
        # the identical shape - that pairing is exactly Petrol's div[239]
        # false table. It still rides along inside a band a *different* data
        # row already justified. See _is_isolated_number_row.
        corroborating_data_count = sum(
            1
            for index in band
            if kinds[index] == "data" and not _is_isolated_number_row(table.rows[index])
        )
        # The anchor itself (cluster[0], the row that seeded this band) cannot
        # corroborate itself, and a "prose" row that reads as an actual
        # sentence fragment (:func:`_looks_like_prose`, not merely long -
        # see below) cannot corroborate anything either. Counting either one
        # let the check rescue itself: Bunker Holding's div[1]/div[39] band
        # [59, 60] survived on max_cells=3 read off its own one-row anchor
        # ("2026/27 | 0.9% | Waste"), and Incap's div[1]/div[66] band [45, 46]
        # survived on max_cells=3 read off the prose sentence fragment above
        # it ("and 2) | achieve them | and 2 emissions and"), not a header or
        # a second data row. Corroboration has to come from a real neighbour -
        # a header or another data row - never from the anchor reading its
        # own width back to itself, and never from a wrapped sentence.
        #
        # Not every "prose"-classified row is that shape, and the distinction
        # matters: What's Cooking's real wide taxonomy header - "Economic
        # Activities | Code Taxonomy eligible KPI Taxonomy aligned KPI
        # proportion | of turnover capex opex substantial contribution
        # criteria" - classifies "prose" too, but only because it is over
        # :func:`classify_row`'s twelve-word caption cap, not because it reads
        # like a sentence (its own text starts capitalised, so
        # :func:`_looks_like_prose` says no). That row is a genuine multi-cell
        # header and is exactly what this constant exists to let corroborate
        # a band from inside it (see :func:`_grow_upward`'s docstring and
        # ``TestSegmentLayoutTable.test_the_wide_header_is_prose_classified_
        # but_still_included``); excluding every "prose" row here rather than
        # only the sentence-shaped ones broke that real case when first tried.
        max_cells = max(
            (
                len(table.rows[index].cells)
                for index in band
                if not is_furniture[index]
                and index != cluster[0]
                and (kinds[index] != "prose" or not _looks_like_prose(table.rows[index]))
            ),
            default=0,
        )
        if corroborating_data_count < _MIN_BAND_DATA_ROWS and max_cells < _MIN_BAND_WIDE_CELLS:
            continue
        segments.append(
            Table(
                xpath=table.xpath,
                rows=tuple(table.rows[index] for index in band if not is_furniture[index]),
                geometry_reliable=table.geometry_reliable,
                segmented=True,
            )
        )
    return tuple(segments)


def detect_all_tables(document: ParsedDocument, region: Region | None = None) -> list[Table]:
    """Tables however this document encodes them, unreliable pages excluded.

    Markup wins when it exists: a real ``<tr>`` states the author's intent,
    while geometry only infers it. Only when a document has no table markup at
    all does this fall back to layout clustering, which keeps the two from
    describing the same content twice.

    Pages whose geometry does not describe a single coordinate system are
    dropped here rather than passed on. Use :func:`detect_layout_tables` and
    read ``geometry_reliable`` when you want to count what was refused.

    A layout page that survives that filter is then segmented into the real
    tables it contains (:func:`segment_layout_table`) - a page yields zero,
    one or several ``Table`` objects depending on what is actually on it.
    Running headers and footers are computed once, across every reliable page
    of this document (:func:`page_furniture`), and excluded from every page's
    segmentation - a repeated running header is not a table just because it
    lands on 25 different pages.
    """
    markup = detect_tables(document, region)
    if markup:
        return markup

    layout_pages = detect_layout_tables(document, region)
    reliable_pages = [page for page in layout_pages if page.geometry_reliable]

    furniture = page_furniture(reliable_pages)

    segments: list[Table] = []
    for page in reliable_pages:
        page_segments = segment_layout_table(page, furniture)
        segments.extend(page_segments)

    return sorted(segments, key=lambda table: table.start)
