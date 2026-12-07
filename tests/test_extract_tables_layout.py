"""Tests for recovering table rows from page geometry.

Twelve of nineteen `strong` filings in the sample carry no ``<table>`` markup at
all; their visible tables are runs of positioned ``div`` elements. These tests
pin the behaviour that makes those readable, and in particular the per-page
clustering rule, whose absence produces plausible-looking nonsense rather than
an error.
"""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from esrsdata.documents.xhtml import parse_report
from esrsdata.extract.tables import (
    Table,
    detect_all_tables,
    detect_layout_tables,
    detect_tables,
    segment_layout_table,
)

CSS = ".xa{left:10px;}.xb{left:120px;}.xc{left:240px;}.y1{bottom:700px;}.y2{bottom:660px;}"


def positioned(page: int, cells: list[tuple[str, str, str]]) -> str:
    inner = "".join(f'<div class="{x} {y}">{text}</div>' for x, y, text in cells)
    return f'<div class="page p{page}">{inner}</div>'


def build(pages: list[list[tuple[str, str, str]]]) -> str:
    body = "".join(positioned(i, cells) for i, cells in enumerate(pages, start=1))
    return f"<html><head><style>{CSS}</style></head><body><div>{body}</div></body></html>"


TWO_PAGES = build(
    [
        [
            ("xa", "y1", "Scope 1"),
            ("xb", "y1", "12 345"),
            ("xc", "y1", "tCO2e"),
            ("xa", "y2", "Scope 2"),
            ("xb", "y2", "6 789"),
            ("xc", "y2", "tCO2e"),
        ],
        [("xa", "y1", "Governance"), ("xb", "y1", "unrelated"), ("xc", "y1", "text")],
    ]
)


class TestDetectLayoutTables:
    def test_one_table_per_page(self) -> None:
        tables = detect_layout_tables(parse_report(TWO_PAGES.encode()))
        assert len(tables) == 2

    def test_cells_are_ordered_left_to_right(self) -> None:
        table = detect_layout_tables(parse_report(TWO_PAGES.encode()))[0]
        assert [c.text for c in table.rows[0].cells] == ["Scope 1", "12 345", "tCO2e"]

    def test_rows_are_ordered_down_the_page(self) -> None:
        """A larger `bottom` sits higher, so descending order is reading order."""
        table = detect_layout_tables(parse_report(TWO_PAGES.encode()))[0]
        assert table.rows[0].cells[0].text == "Scope 1"
        assert table.rows[1].cells[0].text == "Scope 2"

    def test_pages_are_never_merged(self) -> None:
        """The failure this guards against is silent, not loud.

        Both pages place a row at bottom:700px. Clustering on the coordinate
        alone would splice 'Scope 1 | 12 345' together with 'Governance |
        unrelated' into one row that looks entirely reasonable.
        """
        tables = detect_layout_tables(parse_report(TWO_PAGES.encode()))
        first = {c.text for c in tables[0].rows[0].cells}
        second = {c.text for c in tables[1].rows[0].cells}
        assert "Governance" not in first
        assert "Scope 1" not in second

    def test_row_xpath_is_a_real_xpath(self) -> None:
        """Never a synthetic identifier: the page container is addressable."""
        table = detect_layout_tables(parse_report(TWO_PAGES.encode()))[0]
        assert table.rows[0].xpath.startswith("/html/body/")
        assert "#" not in table.rows[0].xpath

    def test_geometric_rows_carry_their_coordinate(self) -> None:
        table = detect_layout_tables(parse_report(TWO_PAGES.encode()))[0]
        assert table.rows[0].vertical == pytest.approx(700.0)
        assert table.rows[1].vertical == pytest.approx(660.0)

    def test_native_xhtml_yields_nothing(self) -> None:
        parsed = parse_report(b"<html><body><table><tr><td>Scope 1</td></tr></table></body></html>")
        assert detect_layout_tables(parsed) == []

    def test_tolerance_groups_jittered_coordinates(self) -> None:
        css = ".xa{left:10px;}.xb{left:90px;}.ya{bottom:700px;}.yb{bottom:701.5px;}"
        html = (
            f"<html><head><style>{css}</style></head><body><div><div>"
            '<div class="xa ya">Scope 1</div><div class="xb yb">12 345</div>'
            "</div></div></body></html>"
        )
        table = detect_layout_tables(parse_report(html.encode()))[0]
        assert len(table.rows) == 1
        assert len(table.rows[0].cells) == 2


class TestClusteringIsDeterministic:
    """Regression: line grouping must be a property of the page, not of traversal.

    The first version assigned each block to the first existing key within
    tolerance as it walked the document. Whether two coordinates 3.5px apart
    ended up on one line then depended on which block was seen first.
    """

    CSS = (
        ".xa{left:10px;}.xb{left:100px;}.xc{left:200px;}"
        ".ya{bottom:100.0px;}.yb{bottom:103.5px;}.yc{bottom:107.0px;}"
    )

    def _rows(self, order: str) -> list[list[str]]:
        html = (
            f"<html><head><style>{self.CSS}</style></head><body><div><div>"
            f"{order}</div></div></body></html>"
        )
        tables = detect_layout_tables(parse_report(html.encode()))
        return [sorted(c.text for c in row.cells) for row in tables[0].rows]

    FORWARD = '<div class="xa ya">A</div><div class="xb yb">B</div><div class="xc yc">C</div>'
    REVERSE = '<div class="xc yc">C</div><div class="xb yb">B</div><div class="xa ya">A</div>'

    def test_block_order_does_not_change_the_result(self) -> None:
        assert self._rows(self.FORWARD) == self._rows(self.REVERSE)

    def test_a_gradual_run_does_not_chain_into_one_line(self) -> None:
        """100.0, 103.5 and 107.0 each sit within tolerance of a neighbour.

        Unbounded single linkage would merge all three into a 7px-tall "line".
        """
        rows = self._rows(self.FORWARD)
        assert len(rows) == 2
        assert ["C"] in rows


class TestGeometryAdmission:
    """A page with two coordinate origins must be refused, not repaired.

    `page_key` takes two nesting levels, so a table inside a further-nested
    positioned container reports its own origin. Clustering then mixes two
    coordinate systems and the result is silent: rows that look entirely
    reasonable and splice unrelated content. Measured incidence by page: Petrol
    14 of 23, KN Energies 13 of 15, SIT 14 of 26, Vilkyskiu 10 of 11.
    """

    def test_collapsed_columns_are_refused(self) -> None:
        """Cells reporting a container origin share an identical left."""
        css = ".xa{left:10px;}.ya{bottom:700px;}.yb{bottom:660px;}"
        html = (
            f"<html><head><style>{css}</style></head><body><div><div>"
            '<div class="xa ya">Scope 1</div><div class="xa ya">12 345</div>'
            '<div class="xa yb">Scope 2</div>'
            "</div></div></body></html>"
        )
        table = detect_layout_tables(parse_report(html.encode()))[0]
        assert table.geometry_reliable is False

    def test_a_second_origin_is_refused(self) -> None:
        """The lower band must hold content, not a single stray element.

        In the corpus these bands span tens to hundreds of pixels - Petrol's
        runs 3 to 229 on a page whose body is in the thousands. A lone item at
        bottom:3px is a page footer and is left alone.
        """
        css = (
            ".xa{left:10px;}.xb{left:200px;}"
            ".y1{bottom:1200px;}.y2{bottom:1150px;}.y3{bottom:1100px;}"
            ".y0{bottom:3px;}.y0b{bottom:40px;}"
        )
        html = (
            f"<html><head><style>{css}</style></head><body><div><div>"
            '<div class="xa y1">a</div><div class="xb y2">b</div>'
            '<div class="xa y3">c</div>'
            '<div class="xa y0">nested one</div><div class="xb y0b">nested two</div>'
            "</div></div></body></html>"
        )
        table = detect_layout_tables(parse_report(html.encode()))[0]
        assert table.geometry_reliable is False

    def test_a_lone_footer_at_the_origin_is_tolerated(self) -> None:
        css = (
            ".xa{left:10px;}.xb{left:200px;}"
            ".y1{bottom:1200px;}.y2{bottom:1150px;}.y3{bottom:1100px;}.y0{bottom:3px;}"
        )
        html = (
            f"<html><head><style>{css}</style></head><body><div><div>"
            '<div class="xa y1">a</div><div class="xb y2">b</div>'
            '<div class="xa y3">c</div><div class="xb y0">page 7</div>'
            "</div></div></body></html>"
        )
        table = detect_layout_tables(parse_report(html.encode()))[0]
        assert table.geometry_reliable is True

    def test_an_ordinary_page_is_admitted(self) -> None:
        table = detect_layout_tables(parse_report(TWO_PAGES.encode()))[0]
        assert table.geometry_reliable is True

    def test_detect_all_tables_drops_refused_pages(self) -> None:
        css = ".xa{left:10px;}.ya{bottom:700px;}"
        html = (
            f"<html><head><style>{css}</style></head><body><div><div>"
            '<div class="xa ya">Scope 1</div><div class="xa ya">12 345</div>'
            "</div></div></body></html>"
        )
        parsed = parse_report(html.encode())
        assert len(detect_layout_tables(parsed)) == 1
        assert detect_all_tables(parsed) == []

    def test_refusal_stays_countable(self) -> None:
        """detect_layout_tables must still return them, flagged, so a diagnostic
        can report what was refused rather than reporting a silent zero."""
        css = ".xa{left:10px;}.ya{bottom:700px;}"
        html = (
            f"<html><head><style>{css}</style></head><body><div><div>"
            '<div class="xa ya">Scope 1</div><div class="xa ya">12 345</div>'
            "</div></div></body></html>"
        )
        tables = detect_layout_tables(parse_report(html.encode()))
        assert [t.geometry_reliable for t in tables] == [False]


class TestDetectAllTables:
    def test_markup_wins_when_present(self) -> None:
        """A real <tr> states intent; geometry only infers it."""
        html = (
            f"<html><head><style>{CSS}</style></head><body>"
            '<table><tr><td class="xa y1">Scope 1</td><td class="xb y1">12 345</td></tr></table>'
            "</body></html>"
        )
        parsed = parse_report(html.encode())
        assert detect_all_tables(parsed) == detect_tables(parsed)

    def test_falls_back_to_geometry_without_markup(self) -> None:
        """Segmentation, not page count, decides what comes back.

        TWO_PAGES page 1 ("Scope 1 | 12 345 | tCO2e" then "Scope 2 | 6 789 |
        tCO2e") has two "data"-classified rows and segments into one table.
        Page 2 ("Governance | unrelated | text") has no "data"-classified row
        at all - `classify_row` calls it "header", not data, the same
        distinction `segment_layout_table` itself anchors bands on - so it
        contributes no table. One page, not two, and this pins why.
        """
        parsed = parse_report(TWO_PAGES.encode())
        assert detect_tables(parsed) == []
        tables = detect_all_tables(parsed)
        assert len(tables) == 1
        assert [c.text for c in tables[0].rows[0].cells] == ["Scope 1", "12 345", "tCO2e"]
        assert all("Governance" not in row.text for row in tables[0].rows)

    def test_returns_nothing_when_a_document_has_neither(self) -> None:
        parsed = parse_report(b"<html><body><p>Scope 1 was 100 tCO2e</p></body></html>")
        assert detect_all_tables(parsed) == []


def _page(rows: Sequence[tuple[str, ...]]) -> str:
    """One layout page, one row per list entry, top to bottom.

    Each row is any number of cell texts. Verticals count down from 1000 in
    steps of 20px - comfortably clear of ``LINE_TOLERANCE`` - and horizontal
    positions repeat every 200px, wide enough that ``geometry_is_reliable``
    never sees a collapsed column. `segment_layout_table`'s own bridging rule
    is row-count only, so the exact spacing does not otherwise matter.
    """
    css_parts = []
    body_parts = []
    for row_index, cells in enumerate(rows):
        y_class = f"y{row_index}"
        css_parts.append(f".{y_class}{{bottom:{1000 - 20 * row_index}px;}}")
        divs = []
        for cell_index, text in enumerate(cells):
            x_class = f"x{cell_index}"
            css_parts.append(f".{x_class}{{left:{10 + 200 * cell_index}px;}}")
            divs.append(f'<div class="{x_class} {y_class}">{text}</div>')
        body_parts.append("".join(divs))
    css = "".join(sorted(set(css_parts)))
    body = "".join(body_parts)
    return (
        f"<html><head><style>{css}</style></head><body><div><div>{body}</div></div></body></html>"
    )


def _segments(rows: Sequence[tuple[str, ...]]) -> tuple[Table, ...]:
    page = detect_layout_tables(parse_report(_page(rows).encode()))[0]
    return segment_layout_table(page)


class TestSegmentLayoutTable:
    """Reproduces the corpus cases from `docs/corpus-structure.md` item 4."""

    def test_a_page_with_no_data_row_segments_to_nothing(self) -> None:
        """Case 1: pure narrative, no table anywhere on the page.

        Reproduces AB "KN Energies" (abknenergies-2025-12-31-en), page
        /html/body/div[2]/div[52]: `classify_row` finds zero "data" rows on a
        page of wrapped sentences, some of which it mislabels "header" - that
        alone must not manufacture a table.
        """
        rows = [
            ("KNE aims to be a leader in the green energy transition by",),
            ("enabling its customers to pursue sustainable development",),
            ("and long-term shareholder value through continued",),
            ("competitiveness through the reliable supply of essential",),
        ]
        assert _segments(rows) == ()

    def test_two_tables_separated_by_a_caption_do_not_merge(self) -> None:
        """Case 2 and case 3: What's Cooking Group, page
        /html/body/div[71]/div[1].

        A 3-cell header (long enough in caption words to itself classify
        "prose", per case 3) precedes a Turnover total; a 3-row run - a
        second "Reported KPI" caption plus a second heading - separates it
        from an Opex breakdown row and, bridged across a 3-row gap of purely
        numeric sub-header fragments, an Opex total. Two tables, not one, and
        the wide header survives inside the first.
        """
        wide_header = (
            "Economic Activities",
            "Code Taxonomy eligible KPI Taxonomy aligned KPI proportion",
            "of turnover capex opex substantial contribution criteria",
        )
        rows = [
            ("Breakdown by environmental objectives",),
            wide_header,
            ("% EUR'000 % % % % %",),
            ("Total Turnover 0% 0 0% 0%",),
            ("Reported KPI: Opex 2025",),
            ("Breakdown by environmental objectives",),
            ("Climate Change Mitigation Adaptation Water Circular Economy",),
            ("Sum of",),
            ("logistics 6.4 100% 22 100% 100% 100%",),
            ("Sum of",),
            ("alignment per",),
            ("objective 22",),
            ("Total Opex 0% 17,048 0% 0%",),
        ]
        segments = _segments(rows)
        assert len(segments) == 2
        first, second = segments
        assert set(first.rows).isdisjoint(second.rows)
        assert any(row.cells[0].text == "Economic Activities" for row in first.rows)
        assert any("Total Turnover" in row.text for row in first.rows)
        assert any("logistics" in row.text for row in second.rows)
        assert any("Total Opex" in row.text for row in second.rows)

    def test_the_wide_header_is_prose_classified_but_still_included(self) -> None:
        """Case 3, isolated: a header long enough to misclassify as prose
        must still ride along inside the band it heads - not so
        `_candidate_header_stack` can see it (it never will: it only ever
        reads rows classified "header", and a "prose" row stays invisible to
        it whether or not this function carried it into the band; the
        published `find_headers` reads no rows at all) but so its cell count
        can rescue the band through `_MIN_BAND_WIDE_CELLS` from inside it."""
        wide_header = (
            "Economic Activities",
            "Code Taxonomy eligible KPI Taxonomy aligned KPI proportion",
            "of turnover capex opex substantial contribution criteria",
        )
        rows = [wide_header, ("Total Turnover 0% 0 0% 0%",)]
        segments = _segments(rows)
        assert len(segments) == 1
        assert wide_header[0] in {row.cells[0].text for row in segments[0].rows}

    def test_a_named_false_positive_data_row_does_not_segment(self) -> None:
        """Case 6, the named regression: AB "KN Energies", page
        /html/body/div[2]/div[45], v=170.8. "session of KNE Strategy 2050."
        classifies "data" only because a bare year followed by a full stop
        matches the trailing-value shape. Alone, with single-cell prose on
        both sides, it must not promote a sentence into a table.
        """
        rows = [
            ("assess sustainability-related risks and opportunities material",),
            ("session of KNE Strategy 2050.",),
            ("In 2025, the assessment was updated through an expert review",),
        ]
        assert _segments(rows) == ()

    def test_a_bridged_pair_below_the_gap_threshold_forms_one_table(self) -> None:
        """Two "data" rows three rows apart join one band."""
        rows = [
            ("Scope 1", "12 345"),
            ("subtotal note one",),
            ("subtotal note two",),
            ("subtotal note three",),
            ("Scope 1 total", "12 345"),
        ]
        segments = _segments(rows)
        assert len(segments) == 1
        assert len(segments[0].rows) == 5

    def test_a_gap_past_the_threshold_starts_a_new_table(self) -> None:
        """The same shape with a fourth intervening row no longer bridges,
        and - because each half only has one "data" row and no row with
        three or more cells - neither half survives the minimum-size filter.
        """
        rows = [
            ("Scope 1", "12 345"),
            ("subtotal note one",),
            ("subtotal note two",),
            ("subtotal note three",),
            ("subtotal note four",),
            ("Scope 1 total", "12 345"),
        ]
        assert _segments(rows) == ()

    def test_a_single_data_row_survives_next_to_a_wide_row(self) -> None:
        """One data row plus one 3-cell neighbour is enough - matching the
        real header in the two-tables case above, where the anchoring data
        row itself is a single merged cell."""
        rows = [("Region", "Metric", "Unit"), ("Total 12 345",)]
        segments = _segments(rows)
        assert len(segments) == 1
        assert len(segments[0].rows) == 2

    def test_geometry_reliable_is_carried_over_unchanged(self) -> None:
        page = detect_layout_tables(
            parse_report(_page([("Region", "Metric", "Unit"), ("Total 12 345",)]).encode())
        )[0]
        assert page.geometry_reliable is True
        segments = segment_layout_table(page)
        assert segments and all(s.geometry_reliable is page.geometry_reliable for s in segments)

    def test_rows_are_the_original_objects_in_original_order(self) -> None:
        """Segmentation partitions; it never rewrites, merges or reorders."""
        page = detect_layout_tables(
            parse_report(_page([("Region", "Metric", "Unit"), ("Total", "12 345")]).encode())
        )[0]
        segments = segment_layout_table(page)
        assert segments[0].rows == page.rows

    def test_an_empty_table_segments_to_nothing(self) -> None:
        """Case 7: not a real corpus scenario, handled cheaply anyway."""
        empty = Table(xpath="/x", rows=(), geometry_reliable=True, segmented=False)
        assert segment_layout_table(empty) == ()

    def test_markup_wins_so_segmentation_never_runs(self) -> None:
        """`detect_all_tables` must never segment when `<table>` markup
        exists; this is the same guarantee `test_markup_wins_when_present`
        pins for `detect_tables`, restated for the segmented path."""
        html = (
            f"<html><head><style>{CSS}</style></head><body>"
            '<table><tr><td class="xa y1">Scope 1</td><td class="xb y1">12 345</td></tr></table>'
            "</body></html>"
        )
        parsed = parse_report(html.encode())
        assert all(t.segmented for t in detect_all_tables(parsed))
        assert detect_all_tables(parsed) == detect_tables(parsed)
