"""Tests for header identification.

``find_headers`` and ``find_header`` - the published path - abstain
unconditionally as of round 4 (see ``esrsdata/extract/headers.py``'s module
and ``find_headers`` docstrings for why): they always return ``()`` / ``None``,
regardless of input. ``TestFindHeadersAbstains`` below is what actually pins
that contract, including on inputs where the underlying machinery finds a
real candidate.

The shape-only candidate-finding machinery itself - what ``find_headers``
used to publish directly - is kept, unpublished, as ``_candidate_header_stack``
for whoever builds column-aware row reconstruction next. The measurement
behind it: against the ``<th>`` rows authors declare, across 26 tables in the
corpus that have both a ``<th>`` and a real body, the candidate stack
contains the declared row 22 times, misses it 3 times and abstains once. The
failures are characterised in `docs/corpus-structure.md` and both are visible
in the tests below: tables whose "values" are letter ratings, and headers
long enough to read as prose. Most of the tests below exercise that
machinery directly, by name, rather than through the published (abstaining)
entry point - that is deliberate, not an oversight.
"""

from __future__ import annotations

from dataclasses import replace

from esrsdata.documents.xhtml import parse_report
from esrsdata.extract.headers import (
    _candidate_header_stack,
    _header_score,
    classify_row,
    find_header,
    find_headers,
    row_profile,
)
from esrsdata.extract.tables import (
    Table,
    detect_layout_tables,
    detect_tables,
    segment_layout_table,
)


def table_from(rows: list[list[str]], header_cells: int = 0) -> Table:
    """Build a markup table; the first `header_cells` rows use <th>."""
    html = ["<html><body><table>"]
    for index, row in enumerate(rows):
        tag = "th" if index < header_cells else "td"
        html.append(f"<tr>{''.join(f'<{tag}>{c}</{tag}>' for c in row)}</tr>")
    html.append("</table></body></html>")
    return detect_tables(parse_report("".join(html).encode()))[0]


class TestRowClassification:
    def test_a_row_ending_in_numbers_is_data(self) -> None:
        row = table_from([["Scope 1", "12 345", "6 789"]]).rows[0]
        assert classify_row(row) == "data"

    def test_a_row_of_years_is_not_data(self) -> None:
        """Years are periods. A column headed 2024 is a header, not a measurement."""
        row = table_from([["", "2023", "2024", "2025"]]).rows[0]
        assert classify_row(row) == "header"
        assert row_profile(row).periods == 3

    def test_a_label_containing_a_number_is_not_a_value(self) -> None:
        """Only what the cell *ends* in counts, so 'Scope 3.1' stays a label."""
        row = table_from([["Scope 3.1 purchased goods", "Total"]]).rows[0]
        assert row_profile(row).values == 0

    def test_footnote_markers_do_not_make_a_caption_into_data(self) -> None:
        row = table_from([["2023/24 (2)", "2024/25 (3)(4)", "Variance (5)"]]).rows[0]
        assert classify_row(row) == "header"

    def test_a_scope_label_ending_in_a_digit_is_not_a_value(self) -> None:
        """Otherwise a header row of scope names profiles as data."""
        row = table_from([["", "Scope 1", "Scope 2", "Scope 3"]]).rows[0]
        assert row_profile(row).values == 0
        assert classify_row(row) == "header"

    def test_units_are_transparent(self) -> None:
        row = table_from([["Scope 1", "12 345 tCO2e"]]).rows[0]
        assert row_profile(row).values == 1

    def test_a_stray_fragment_is_noise(self) -> None:
        """A broken 'CO2' leaves a '2' on its own line; it must not stop a search."""
        assert classify_row(table_from([["2"]]).rows[0]) == "noise"

    def test_a_sentence_is_prose(self) -> None:
        row = table_from([["the plan focuses on portfolio diversification and"]]).rows[0]
        assert classify_row(row) == "prose"


class TestCandidateHeaderStack:
    """Exercises ``_candidate_header_stack``, the unpublished machinery that
    used to be ``find_headers``'s whole body. ``find_headers`` itself always
    abstains now - see ``TestFindHeadersAbstains`` - but the row-climbing,
    stacking and guard logic it retired still needs to keep working for
    whoever builds on it next.
    """

    def test_returns_a_stack_not_a_row(self) -> None:
        """Both levels carry meaning the other does not.

        The grouping row says which columns are results and which are targets;
        the year row says which year. Keep either alone and a figure is still
        ambiguous.
        """
        table = table_from(
            [
                ["", "Reference data", "Results", "Milestones and targets"],
                ["", "2020", "2024", "2030"],
                ["Scope 1", "9 559", "5 544", "956"],
            ],
            header_cells=2,
        )
        stack = _candidate_header_stack(table)
        assert len(stack) == 2
        assert "Reference data" in stack[0].text
        assert "2020" in stack[1].text

    def test_the_best_single_row_prefers_the_period_row(self) -> None:
        """``_header_score`` (what a single-row caller would rank by, were one
        wired up) favours the row naming *which* year over the row only
        grouping columns - see its own weighting of ``RowProfile.periods``."""
        table = table_from(
            [
                ["", "Référence", "Cible"],
                ["", "2020", "2030"],
                ["Scope 1", "9 559", "956"],
            ],
            header_cells=2,
        )
        stack = _candidate_header_stack(table)
        best = max(stack, key=_header_score)
        assert "2020" in best.text

    def test_no_header_is_a_real_answer(self) -> None:
        table = table_from([["Scope 1", "12 345"], ["Scope 2", "6 789"]])
        assert _candidate_header_stack(table) == ()

    def test_a_table_with_no_data_yields_no_header(self) -> None:
        table = table_from([["Notes", "on", "methodology"]])
        assert _candidate_header_stack(table) == ()

    def test_noise_rows_do_not_stop_the_climb(self) -> None:
        table = table_from(
            [
                ["", "2024", "2025"],
                ["2"],
                ["Scope 1", "12 345", "13 000"],
            ],
            header_cells=1,
        )
        stack = _candidate_header_stack(table)
        assert stack and "2024" in stack[0].text


class TestUnsegmentedTablesAreRefused:
    """A layout table is a page, not a table, and must yield no candidate.

    Before this guard existed the module returned a stack for 22 of What's
    Cooking's 25 pages, and those stacks were wrapped label fragments rather
    than headers. Confident nonsense is worse than silence.
    """

    def test_an_unsegmented_table_yields_no_candidate(self) -> None:
        table = table_from([["", "2024", "2025"], ["Scope 1", "12 345", "13 000"]], header_cells=1)
        unsegmented = replace(table, segmented=False)
        assert _candidate_header_stack(unsegmented) == ()

    def test_the_same_table_segmented_does_yield_one(self) -> None:
        table = table_from([["", "2024", "2025"], ["Scope 1", "12 345", "13 000"]], header_cells=1)
        assert _candidate_header_stack(table) != ()

    def test_layout_tables_are_marked_unsegmented(self) -> None:
        css = ".xa{left:10px;}.xb{left:120px;}.y1{bottom:700px;}.y2{bottom:660px;}"
        html = (
            f"<html><head><style>{css}</style></head><body><div><div>"
            '<div class="xa y1">Scope 1</div><div class="xb y1">12 345</div>'
            '<div class="xa y2">Scope 2</div><div class="xb y2">6 789</div>'
            "</div></div></body></html>"
        )
        tables = detect_layout_tables(parse_report(html.encode()))
        assert tables and all(not t.segmented for t in tables)
        assert _candidate_header_stack(tables[0]) == ()


class TestTheCandidateGateOpensByItselfOnceLayoutTablesSegment:
    """``_candidate_header_stack`` runs the exact same rules on a segmented
    layout band as on a markup table, no special-casing either way - it is
    ``segment_layout_table`` that turns a page into something worth naming
    columns on. ``find_headers`` itself does not care: it abstains either way,
    which the last assertion here pins explicitly.
    """

    def test_candidate_stack_is_non_empty_on_a_segmented_layout_band(self) -> None:
        css = (
            ".xa{left:10px;}.xb{left:120px;}.y1{bottom:700px;}.y2{bottom:660px;}.y3{bottom:620px;}"
        )
        html = (
            f"<html><head><style>{css}</style></head><body><div><div>"
            '<div class="xa y1">2024</div><div class="xb y1">2025</div>'
            '<div class="xa y2">Scope 1</div><div class="xb y2">12 345</div>'
            '<div class="xa y3">Scope 2</div><div class="xb y3">6 789</div>'
            "</div></div></body></html>"
        )
        page = detect_layout_tables(parse_report(html.encode()))[0]
        assert not page.segmented
        assert _candidate_header_stack(page) == ()
        assert find_headers(page) == ()

        segments = segment_layout_table(page)
        assert len(segments) == 1
        assert segments[0].segmented
        stack = _candidate_header_stack(segments[0])
        assert stack != ()
        assert "2024" in stack[0].text

        # The published path abstains regardless: a real candidate exists on
        # this exact band, and find_headers still returns nothing for it.
        assert find_headers(segments[0]) == ()


class TestFindHeadersAbstains:
    """The published contract, round 4: ``find_headers``/``find_header`` always
    abstain, independent of whether ``_candidate_header_stack`` would find
    something real. Every case here has a genuine, unambiguous candidate -
    that is the point: abstention is unconditional, not "abstain when unsure".
    """

    def test_a_clean_two_level_stack_is_still_refused(self) -> None:
        table = table_from(
            [
                ["", "Reference data", "Results", "Milestones and targets"],
                ["", "2020", "2024", "2030"],
                ["Scope 1", "9 559", "5 544", "956"],
            ],
            header_cells=2,
        )
        assert _candidate_header_stack(table) != (), "the candidate machinery must find one here"
        assert find_headers(table) == ()
        assert find_header(table) is None

    def test_a_segmented_layout_band_with_a_real_header_is_still_refused(self) -> None:
        css = (
            ".xa{left:10px;}.xb{left:120px;}.y1{bottom:700px;}.y2{bottom:660px;}.y3{bottom:620px;}"
        )
        html = (
            f"<html><head><style>{css}</style></head><body><div><div>"
            '<div class="xa y1">2024</div><div class="xb y1">2025</div>'
            '<div class="xa y2">Scope 1</div><div class="xb y2">12 345</div>'
            '<div class="xa y3">Scope 2</div><div class="xb y3">6 789</div>'
            "</div></div></body></html>"
        )
        page = detect_layout_tables(parse_report(html.encode()))[0]
        segment = segment_layout_table(page)[0]
        assert _candidate_header_stack(segment) != (), "the candidate machinery must find one here"
        assert find_headers(segment) == ()
        assert find_header(segment) is None

    def test_no_header_and_no_data_also_abstain_as_before(self) -> None:
        """Round 4 changes nothing about tables that never had a candidate."""
        assert find_headers(table_from([["Scope 1", "12 345"]])) == ()
        assert find_header(table_from([["Scope 1", "12 345"]])) is None


class TestKnownFailureModes:
    """Characterised, not fixed. Both are recorded so nobody rediscovers them."""

    def test_letter_ratings_are_not_recognised_as_values(self) -> None:
        """A ratings table profiles as headers throughout.

        Harmless here because such a table holds no numeric figure to extract,
        but it means the classifier keys on numeric shape, not on position.
        """
        row = table_from([["CDP Water Security", "A-", "B", "B"]]).rows[0]
        assert classify_row(row) != "data"

    def test_a_long_descriptive_header_reads_as_prose(self) -> None:
        row = table_from(
            [
                [
                    "Type of contractual instruments and the share of those instruments in "
                    "the sale and purchase of renewable electricity during the year"
                ]
            ]
        ).rows[0]
        assert classify_row(row) == "prose"
