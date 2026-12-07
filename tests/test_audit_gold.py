"""Tests for the gold-set audit.

The audit's whole worth is that it fails when the document disagrees with the
annotation. So the tests that matter are the negative ones: take a correct row,
move the anchor one column left, and require a FLAG. An audit that always passes
is a decoration.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from scripts.annotate_gold import (
    CONCEPT_MARKERS,
    TablePlace,
    absence_marker,
    table_place,
)
from scripts.audit_gold import (
    Audit,
    Outcome,
    check_absence,
    check_arithmetic,
    check_column,
    check_round_trip,
    check_row_label,
    coverage,
    layout_place,
    reporting_years,
    tolerance_for,
    years_named,
)

from esrsdata.documents import Block, parse_report

#: A March year-end, so the reporting column is the split year 2024/25 and the
#: prior-year column is a plausible wrong answer rather than an obvious one.
#:
#: The charset declaration is not decoration. Without it the parser reads these
#: UTF-8 bytes as Latin-1, "Veränderung" arrives as "VerÃ¤nderung", no heading
#: pattern matches it and the arithmetic check quietly SKIPs. Real ESEF reports
#: declare their encoding; a fixture that does not is testing a document nobody
#: files.
REPORT = (
    b"<html><head><meta charset='utf-8'></head><body><table>"
    b"<tr><th></th><th>2023/24</th><th>2024/25</th><th>Ver\xc3\xa4nderung</th></tr>"
    b"<tr><td>Scope 1 emissions (t CO2e)</td><td>1 000,0</td><td>1 100,0</td>"
    b"<td>10,0 %</td></tr>"
    b"</table></body></html>"
)


def blocks() -> list[Block]:
    return list(parse_report(REPORT).blocks)


def at(text: str) -> int:
    return next(i for i, block in enumerate(blocks()) if text in block.text)


def at_layout(text: str) -> int:
    return next(i for i, block in enumerate(layout_blocks()) if text in block.text)


def place(text: str) -> TablePlace:
    found = table_place(blocks(), at(text))
    assert found is not None
    return found


def row(**overrides: str) -> dict[str, str]:
    base = {
        "concept_key": "scope1",
        "period_end": "2025-03-31",
        "value": "1100",
        "value_reported": "1 100,0",
        "unit_reported": "t CO2e",
        "entity_name": "Test AG",
    }
    base.update(overrides)
    return base


class TestYearsNamed:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("2025/26", {2025, 2026}),
            ("2024/25", {2024, 2025}),
            ("2021/22(Basisjahr)", {2021, 2022}),
            ("2024", {2024}),
            ("% N/N-1", set()),
            ("Veränderung", set()),
        ],
    )
    def test_a_heading_implies_its_years(self, text: str, expected: set[int]) -> None:
        assert years_named(text) == expected


class TestColumn:
    """The check that catches the likeliest annotation error there is.

    A figure lifted from the prior-year column is real, sits in a real cell, and
    its snippet matches. Nothing but the column heading distinguishes it.
    """

    def test_the_reporting_column_passes(self) -> None:
        outcome = check_column(place("1 100,0"), row())
        assert outcome.verdict == "PASS"
        assert "2024/25" in outcome.evidence

    def test_the_prior_year_column_is_flagged(self) -> None:
        outcome = check_column(place("1 000,0"), row())
        assert outcome.verdict == "FLAG"
        assert "2023/24" in outcome.evidence
        assert "2025" in outcome.evidence

    def test_the_flag_does_not_say_what_the_answer_is(self) -> None:
        """It reports the disagreement; choosing stays with the annotator."""
        outcome = check_column(place("1 000,0"), row())
        assert "1 100,0" not in outcome.evidence


#: OVS: six headings over a seven-cell row whose first cell is the label, so
#: every figure sits one ordinal to the right of the heading that names it. And
#: its year ends 2026-01-31 while the column is headed 2025.
OFFSET = (
    b"<html><head><meta charset='utf-8'></head><body><table>"
    b"<tr><td>tCO2e</td><td>Retrospettiva</td></tr>"
    b"<tr><td>Anno Base 2019</td><td>2025</td><td>2024</td><td>2030</td></tr>"
    b"<tr><td>Emissioni totali</td><td>11.171</td><td>8.048</td><td>7.266</td>"
    b"<td>(46) %</td></tr>"
    b"</table></body></html>"
)


def offset_place(text: str) -> TablePlace:
    parsed = list(parse_report(OFFSET).blocks)
    index = next(i for i, block in enumerate(parsed) if text in block.text)
    found = table_place(parsed, index)
    assert found is not None
    return found


class TestMisalignedHeader:
    """A header that omits the stub column puts every figure out by one.

    Measured on OVS, where the 2025 figure sits in ``td[3]`` under a heading in
    ``td[2]``. Comparing the same ordinal reads ``2024`` and flags all five of
    that filing's rows - five false alarms, which is the failure that teaches a
    reader to ignore flags.
    """

    def italian(self, **overrides: str) -> dict[str, str]:
        base = {
            "concept_key": "scope1",
            "period_end": "2026-01-31",
            "fiscal_year": "2025",
            "value": "8048",
            "value_reported": "8.048",
            "unit_reported": "tCO2e",
            "entity_name": "OVS SPA",
        }
        base.update(overrides)
        return base

    def test_the_reporting_figure_passes_through_the_shift(self) -> None:
        outcome = check_column(offset_place("8.048"), self.italian())
        assert outcome.verdict == "PASS"
        assert "'2025'" in outcome.evidence
        assert "omits 1 leading column" in outcome.evidence

    def test_the_base_year_column_is_still_caught(self) -> None:
        """The danger of allowing two alignments: 11.171 is the 2019 figure but
        sits directly under the heading ``2025``. One alignment, chosen from the
        row widths, is what keeps this a FLAG.
        """
        outcome = check_column(offset_place("11.171"), self.italian())
        assert outcome.verdict == "FLAG"
        assert "2019" in outcome.evidence

    def test_the_prior_year_column_is_still_caught(self) -> None:
        outcome = check_column(offset_place("7.266"), self.italian())
        assert outcome.verdict == "FLAG"
        assert "2024" in outcome.evidence

    def test_an_aligned_table_is_not_shifted(self) -> None:
        """The AT&S shape: header and data row the same width, no shift."""
        outcome = check_column(place("1 100,0"), row())
        assert outcome.verdict == "PASS"
        assert "omits" not in outcome.evidence


#: OVS's Scope 2 table: no year heading anywhere above the data rows - the only
#: row above is a section title - but each row prints its own change.
UNHEADED = (
    b"<html><head><meta charset='utf-8'></head><body><table>"
    b"<tr><td>Emissioni di GES Scope 2</td></tr>"
    b"<tr><td>Emissioni Scope 2 - Location Based</td><td>43.717</td><td>34.459</td>"
    b"<td>35.377</td><td>N/A</td><td>N/A</td><td>(21) %</td></tr>"
    b"<tr><td>Emissioni Scope 2 - Market Based</td><td>6.618</td><td>5.188</td>"
    b"<td>2.188</td><td>(46) %</td><td>N/A</td><td>(22) %</td></tr>"
    b"</table></body></html>"
)


def unheaded_place(row: int, cell: int) -> TablePlace:
    parsed = list(parse_report(UNHEADED).blocks)
    found = table_place(parsed, 1)
    assert found is not None
    return TablePlace(table=found.table, row=row, cell=cell, rows=found.rows)


class TestUnheadedReconciliation:
    """A table can state its own change without ever naming a year.

    OVS puts both Scope 2 rows under a bare section title, so the header-based
    arithmetic finds nothing. The row still reconciles: 34.459 against 43.717
    gives -21.2%, which is the printed (21) %. Anchoring 43.717 instead gives
    +26.9% - wrong sign and wrong magnitude, because the denominator moves too -
    so the check discriminates rather than merely agreeing.
    """

    def italian(self, reported: str) -> dict[str, str]:
        return {
            "concept_key": "scope2_location",
            "period_end": "2026-01-31",
            "fiscal_year": "2025",
            "value_reported": reported,
            "unit_reported": "tCO2e",
            "entity_name": "OVS SPA",
        }

    def test_the_reporting_figure_reconciles(self) -> None:
        outcome = check_arithmetic(unheaded_place(2, 3), self.italian("34.459"))
        assert outcome.verdict == "PASS"
        assert "no dated heading" in outcome.evidence
        assert "(21) %" in outcome.evidence

    def test_the_baseline_column_does_not(self) -> None:
        outcome = check_arithmetic(unheaded_place(2, 2), self.italian("43.717"))
        assert outcome.verdict == "FLAG"

    def test_a_third_column_does_not_either(self) -> None:
        outcome = check_arithmetic(unheaded_place(2, 4), self.italian("35.377"))
        assert outcome.verdict == "FLAG"

    def test_each_row_reconciles_against_its_own_change(self) -> None:
        outcome = check_arithmetic(unheaded_place(3, 3), self.italian("5.188"))
        assert outcome.verdict == "PASS"
        assert "(22) %" in outcome.evidence

    def test_a_row_printing_no_change_skips(self) -> None:
        html = (
            b"<html><head><meta charset='utf-8'></head><body><table>"
            b"<tr><td>Totals</td></tr>"
            b"<tr><td>Scope 1</td><td>1 000</td><td>1 100</td></tr>"
            b"</table></body></html>"
        )
        parsed = list(parse_report(html).blocks)
        found = table_place(parsed, 1)
        assert found is not None
        place = TablePlace(table=found.table, row=2, cell=3, rows=found.rows)
        outcome = check_arithmetic(place, self.italian("1 100"))
        assert outcome.verdict == "SKIP"
        assert "prints no change" in outcome.evidence


class TestTolerance:
    """Slack is sized from the precision the filing used, not fixed.

    A flat 0.15 was right for ``3,7 %`` and rejected OVS's ``(21) %`` by 0.03:
    a change rounded to a whole number can move half a point.
    """

    def test_a_whole_number_allows_half_a_point(self) -> None:
        assert tolerance_for("(21) %") > Decimal("0.5")

    def test_one_decimal_allows_far_less(self) -> None:
        assert tolerance_for("3,7 %") < Decimal("0.1")

    def test_the_bracket_may_close_before_or_after_the_sign(self) -> None:
        assert tolerance_for("(13,8 %)") == tolerance_for("13,8 %")


class TestReportingYear:
    """A fiscal year is named by the calendar year it mostly falls in.

    OVS closes on 2026-01-31 and heads the column ``2025``. Requiring the
    `period_end` year would flag every row it has.
    """

    def test_the_fiscal_year_label_is_accepted(self) -> None:
        assert reporting_years({"period_end": "2026-01-31", "fiscal_year": "2025"}) == {2025, 2026}

    def test_the_period_end_year_is_still_accepted(self) -> None:
        assert 2025 in reporting_years({"period_end": "2025-12-31", "fiscal_year": "2025"})

    def test_a_missing_fiscal_year_falls_back_to_the_period(self) -> None:
        assert reporting_years({"period_end": "2025-12-31"}) == {2025}


class TestRowLabel:
    def test_a_matching_label_passes(self) -> None:
        assert check_row_label(place("1 100,0"), row()).verdict == "PASS"

    def test_the_right_column_of_the_wrong_row_is_flagged(self) -> None:
        outcome = check_row_label(place("1 100,0"), row(concept_key="scope3"))
        assert outcome.verdict == "FLAG"
        assert "scope3" in outcome.evidence


class TestArithmetic:
    def test_the_printed_change_is_reproduced(self) -> None:
        outcome = check_arithmetic(place("1 100,0"), row())
        assert outcome.verdict == "PASS"
        assert "10.0%" in outcome.evidence

    def test_a_value_that_cannot_reproduce_it_is_flagged(self) -> None:
        outcome = check_arithmetic(place("1 100,0"), row(value_reported="1 500,0"))
        assert outcome.verdict == "FLAG"
        assert "10,0 %" in outcome.evidence

    def test_it_works_when_the_years_run_newest_first(self) -> None:
        """AT&S prints emissions oldest-first and energy newest-first, in one
        report. A rule that looks only to the left of the anchor skips every
        reversed table, and reported "no earlier figure" on a row whose prior
        year sat directly beside it.
        """
        html = (
            "<html><head><meta charset='utf-8'></head><body><table>"
            "<tr><th></th><th>2024/25</th><th>2023/24</th><th>Veränderung</th></tr>"
            "<tr><td>Scope 1 emissions</td><td>1 100,0</td><td>1 000,0</td>"
            "<td>10,0 %</td></tr></table></body></html>"
        )
        parsed = list(parse_report(html.encode()).blocks)
        index = next(i for i, block in enumerate(parsed) if "1 100,0" in block.text)
        found = table_place(parsed, index)
        assert found is not None

        outcome = check_arithmetic(found, row())

        assert outcome.verdict == "PASS"
        assert "10.0%" in outcome.evidence

    def test_no_earlier_figure_skips_rather_than_flags(self) -> None:
        """The prior-year column has only the row label to its left.

        Skipping is the honest answer: there is nothing to reconcile against,
        and a FLAG here would punish an annotation the check cannot judge.
        """
        assert check_arithmetic(place("1 000,0"), row()).verdict == "SKIP"


#: Glaston's shape: one word per line, so "Scope 1" carries a newline. A literal
#: search finds nothing here, which is precisely how a wrong absence gets
#: recorded - and an audit sharing that blind spot would confirm the error
#: instead of catching it.
WRAPPED = (
    b"<html><head><meta charset='utf-8'></head><body><table>"
    b"<tr><td>Scope \n 1 \n emissions</td><td>9 \n 559</td></tr>"
    b"</table></body></html>"
)

#: A region that discusses climate without reporting any Scope figure.
SILENT = (
    b"<html><head><meta charset='utf-8'></head><body>"
    b"<p>Our climate policy is reviewed annually by the board.</p>"
    b"</body></html>"
)

#: SKAGI's shape, reduced. Three commercial uses of "market" come before the
#: sentence that bears on the question, and one of them sits beside a distance
#: in kilometres. Under the loose vocabulary the check flagged on `marketing`,
#: and a reader who dismissed that dismissed the real evidence with it.
MASKING = (
    b"<html><head><meta charset='utf-8'></head><body>"
    b"<p>prevention operations both through marketing and collaboration</p>"
    b"<p>200,000 km per year. All electronic process and documents</p>"
    b"<p>the leading advisor in the domestic green bond market</p>"
    b"<p>a marketplace for carbon credits</p>"
    b"<p>filler delta</p><p>filler echo</p><p>filler foxtrot</p>"
    b"<p>filler golf</p>"
    b"<p>backed by renewable energy on a market-based basis</p>"
    b"</body></html>"
)

#: The concept is named twice in the emissions sense, and no figure sits
#: anywhere near either mention.
NAMED_ONLY = (
    b"<html><head><meta charset='utf-8'></head><body>"
    b"<p>electricity purchased on a market-based basis</p>"
    b"<p>prose that carries no digits at all</p>"
    b"<p>guarantees of origin for Market-Based electricity</p>"
    b"</body></html>"
)


class TestAbsence:
    """The unchecked half of the gold set.

    An absence is what an annotator records when they failed to find something,
    which is not the same as establishing it is not there. The absences are what
    measure false positives, so leaving them unaudited leaves half the set
    unmeasured.
    """

    def test_a_concept_named_next_to_a_figure_is_flagged(self) -> None:
        outcome = check_absence(row(), blocks())
        assert outcome.verdict == "FLAG"
        assert "confirm the absence" in outcome.evidence

    def test_a_region_that_never_names_the_concept_passes(self) -> None:
        outcome = check_absence(row(), list(parse_report(SILENT).blocks))
        assert outcome.verdict == "PASS"

    def test_it_sees_through_a_newline_the_way_a_reader_does(self) -> None:
        """The Glaston case, and the whole reason this check exists."""
        outcome = check_absence(row(), list(parse_report(WRAPPED).blocks))
        assert outcome.verdict == "FLAG"

    def test_it_does_not_say_which_figure(self) -> None:
        """It prompts a second look; choosing a value stays with the annotator."""
        outcome = check_absence(row(), blocks())
        assert "should be" not in outcome.evidence
        assert "the value is" not in outcome.evidence

    def test_commercial_uses_of_the_word_are_not_hits_at_all(self) -> None:
        """The SKAGI case, and the reason this check stopped being trusted.

        `market` alone matches `marketing`, `marketplace` and `green bond
        market`. On SKAGI that produced three flags before the vocabulary ever
        reached "renewable energy on a market-based basis" - the one sentence
        that bears on the question. Locating wants that recall; auditing an
        absence cannot afford it, because every loose match is a FLAG on a row
        the annotator got right.
        """
        parsed = list(parse_report(MASKING).blocks)
        based = next(i for i, b in enumerate(parsed) if "market-based" in b.text) + 1

        outcome = check_absence(row(concept_key="scope2_market"), parsed)

        assert str(based) in outcome.evidence, "the mention that matters is reported"
        for noise in ("marketing", "marketplace", "green bond"):
            assert noise not in outcome.evidence
        assert "named at 1 block(s)" in outcome.evidence, "and only that one"

    def test_the_loose_marker_would_still_find_the_noise(self) -> None:
        """Two vocabularies, on purpose. This pins the difference.

        If locating ever narrowed to the strict pattern, a filing that words the
        concept unusually would stop being findable - and an annotator who
        cannot find it records an absence.
        """
        loose = CONCEPT_MARKERS["scope2_market"]
        strict = absence_marker("scope2_market")
        assert strict is not None
        assert loose.search("through marketing and collaboration")
        assert not strict.search("through marketing and collaboration")
        assert strict.search("on a market-based basis")

    def test_it_quotes_no_block_text(self) -> None:
        """Quoting one hit is what made kilometres read as an emissions figure.

        The evidence points at block numbers the annotator can jump to; what is
        written there is for them to read, not for the audit to characterise.
        """
        parsed = list(parse_report(MASKING).blocks)

        evidence = check_absence(row(concept_key="scope2_market"), parsed).evidence

        assert "200,000" not in evidence
        assert "km" not in evidence
        assert "marketing" not in evidence

    def test_a_pass_still_names_where_the_concept_appears(self) -> None:
        """A silent PASS over three mentions is how a wrong absence survives."""
        parsed = list(parse_report(NAMED_ONLY).blocks)

        outcome = check_absence(row(concept_key="scope2_market"), parsed)

        assert outcome.verdict == "PASS"
        assert "named at 2 block(s)" in outcome.evidence
        # Block numbers, not hit ordinals: the second mention is block 3, with a
        # non-matching block between. An annotator types these into the pager.
        assert "1, 3" in outcome.evidence
        assert "*" not in outcome.evidence


class TestAnnotatorNote:
    """A flag the annotator already answered must show that they did.

    SKAGI's market-based absence is flagged correctly - the filing discusses the
    basis in two places - and the note records why it is still an absence: only
    a location-based figure is reported. A reviewer who cannot see the note
    repeats work that was already done, which is how a real flag comes to be
    treated as noise.
    """

    def flagged(self, notes: str = "") -> Audit:
        return Audit(
            "SKAGI HF.",
            "scope2_market",
            [Outcome("absence", "FLAG", "named at 2 block(s): 89, 176*")],
            notes,
        )

    def test_the_note_travels_with_the_audit(self) -> None:
        audit = self.flagged("only location-based Scope 2 reported")
        assert "location-based" in audit.notes

    def test_a_row_without_a_note_carries_an_empty_one(self) -> None:
        assert self.flagged().notes == ""

    def test_the_note_never_changes_the_verdict(self) -> None:
        """An explanation is not a dismissal: the flag stands either way."""
        assert self.flagged("explained at length").flags
        assert self.flagged().flags


class TestCoverage:
    """The audit is far weaker on unmarked tables, and that must be visible.

    Half the corpus renders its tables as positioned text, where there are no
    cell ordinals and the column check simply cannot run. Reporting the gap is
    the alternative to a heuristic that would sometimes flag a correct row -
    which is worse than none, because it teaches the reader to ignore flags.
    """

    def marked(self) -> Audit:
        outcomes = [
            Outcome("round trip", "PASS", ""),
            Outcome("anchor", "PASS", ""),
            Outcome("column", "PASS", ""),
            Outcome("row", "PASS", ""),
            Outcome("arithmetic", "PASS", ""),
        ]
        return Audit("Marked AG", "scope1", outcomes)

    def unmarked(self) -> Audit:
        return Audit(
            "Positioned NV",
            "scope1",
            [Outcome("round trip", "PASS", ""), Outcome("table", "SKIP", "no markup")],
        )

    def test_it_counts_what_each_check_reached(self) -> None:
        report = coverage([self.marked(), self.unmarked()])
        assert "round trip" in report and "2/2 rows" in report
        assert "column" in report and "1/1 rows" in report

    def test_rows_outside_table_markup_are_named(self) -> None:
        report = coverage([self.marked(), self.unmarked()])
        assert "1 row(s) sit outside table markup" in report
        assert "Positioned NV" in report

    def test_a_fully_marked_set_reports_no_gap(self) -> None:
        report = coverage([self.marked()])
        assert "sit outside table markup" not in report
        assert "not verifiable" not in report

    def test_no_audits_produce_no_report(self) -> None:
        assert coverage([]) == ""


class TestRoundTrip:
    def test_the_canonical_value_follows_from_the_printed_one(self) -> None:
        assert check_round_trip(row()).verdict == "PASS"

    def test_a_mistyped_canonical_is_flagged(self) -> None:
        outcome = check_round_trip(row(value="1200"))
        assert outcome.verdict == "FLAG"
        assert "1200" in outcome.evidence

    def test_a_unit_needing_human_conversion_skips(self) -> None:
        outcome = check_round_trip(row(unit_reported="TJ", concept_key="energy_total"))
        assert outcome.verdict == "SKIP"


#: A PDF-derived page: no table markup at all, position classes in the
#: document's own stylesheet, one positioned element per cell. The vertical
#: coordinate is `bottom`, which is what the converters in this corpus emit, so
#: a larger value sits higher on the page.
LAYOUT_REPORT = (
    b"<html><head><meta charset='utf-8'><style>"
    b".xa{left:100px}.xb{left:300px}.xc{left:500px}"
    b".y1{bottom:700px}.y2{bottom:660px}"
    b"</style></head><body><div><div>"
    b"<div class='xa y1'>Label</div>"
    b"<div class='xb y1'>2023/24</div>"
    b"<div class='xc y1'>2024/25</div>"
    b"<div class='xa y2'>Scope 1 emissions (t CO2e)</div>"
    b"<div class='xb y2'>1 000,0</div>"
    b"<div class='xc y2'>1 100,0</div>"
    b"</div></div></body></html>"
)


def layout_blocks() -> list[Block]:
    return list(parse_report(LAYOUT_REPORT).blocks)


class TestLayoutPlace:
    """Recovering a table nothing in the markup declares.

    Five of the eight filings left to annotate carry no ``<table>`` element, so
    without this the column, row-label and arithmetic checks skip on roughly 35
    of the 50 rows - the set's largest disclosed weakness. The geometry is a
    genuinely separate channel from the rendered text an annotator reads, which
    is what makes it worth checking against.
    """

    def test_a_markup_free_anchor_is_located(self) -> None:
        found = layout_place(layout_blocks(), at_layout("1 100,0"))
        assert found is not None
        assert found.rows[found.row][found.cell] == "1 100,0"

    def test_the_heading_above_shares_the_anchor_s_column(self) -> None:
        """The property the whole reconstruction exists for.

        Cells are numbered against a grid built from every distinct horizontal
        position on the page, not against their order within their own row. A
        heading row with more labels than the data row has figures is the case
        that breaks counting, and it is in this corpus.
        """
        found = layout_place(layout_blocks(), at_layout("1 100,0"))
        assert found is not None
        above = [ordinal for ordinal in found.rows if ordinal < found.row]
        assert above, "the heading row must sort above the data row"
        assert found.rows[above[0]][found.cell] == "2024/25"

    def test_the_column_check_then_runs_where_it_could_not_before(self) -> None:
        found = layout_place(layout_blocks(), at_layout("1 100,0"))
        assert found is not None
        assert check_column(found, row()).verdict == "PASS"

    def test_the_prior_year_column_is_still_caught(self) -> None:
        """The negative case, as for markup: move one column left, get a FLAG."""
        found = layout_place(layout_blocks(), at_layout("1 000,0"))
        assert found is not None
        assert check_column(found, row(value="1000", value_reported="1 000,0")).verdict == "FLAG"

    def test_a_block_without_geometry_yields_nothing(self) -> None:
        """Glaston has no layout channel at all - 0 of 441 blocks - and an
        abstention is the honest answer there rather than a reconstruction."""
        assert layout_place(blocks(), at("1 100,0")) is None

    def test_markup_still_wins_where_it_exists(self) -> None:
        """A real ``tr`` states intent; geometry only infers it."""
        assert table_place(blocks(), at("1 100,0")) is not None

    def test_a_misaligned_heading_makes_it_abstain_rather_than_guess(self) -> None:
        """The measured case, and the one where guessing would be worst.

        Floridienne draws its Scope 1 figure at one horizontal position and the
        ``2025`` above it at another, because the two are aligned differently
        and the converter gives text elements no width to reconcile them with -
        0 of 1,231 blocks resolve one. Matching the nearest heading instead
        would pick ``2024`` as readily as ``2025``, which is precisely the
        prior-year error `check_column` exists to catch. So it skips.
        """
        misaligned = LAYOUT_REPORT.replace(b".xc{left:500px}", b".xc{left:500px}.xd{left:560px}")
        misaligned = misaligned.replace(
            b"<div class='xc y1'>2024/25</div>", b"<div class='xd y1'>2024/25</div>"
        )
        parsed = list(parse_report(misaligned).blocks)
        index = next(i for i, block in enumerate(parsed) if "1 100,0" in block.text)

        found = layout_place(parsed, index)

        assert found is not None, "the anchor is still located"
        assert check_column(found, row()).verdict == "SKIP"
