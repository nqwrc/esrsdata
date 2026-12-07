"""Tests for the gold-set annotation helper.

The point of the helper is that what a human produces through it satisfies
`evaluate_gold`'s contract without the human ever typing an XPath. So the tests
that matter check the *output against that contract*, using evaluate_gold's own
validators rather than a restatement of them.
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from scripts.annotate_gold import (
    CONCEPT_MARKERS,
    WRITABLE,
    Decision,
    annotate_row,
    apply,
    blank,
    candidates,
    check_row,
    find_from,
    flatten,
    fold,
    locate_reported,
    propose_canonical,
    render,
    scale_proposal,
    selected,
    show_candidates,
    table_context,
    table_place,
    undecodable,
    undecodable_blocks,
    unit_from_label,
)
from scripts.evaluate_gold import (
    CANONICAL_UNITS,
    GOLD_COLUMNS,
    parse_canonical_decimal,
)

from esrsdata.documents import Block, parse_report
from tests.shared.gold import build_gold_rows as gold_rows

REPORT = (
    b"<html><body>"
    b"<p>Climate change mitigation</p>"
    b"<table>"
    b"<tr><th></th><th>2024</th><th>2030 target</th></tr>"
    b"<tr><td>Scope 1 direct</td><td>12 345 tCO2e</td><td>6 000</td></tr>"
    b"<tr><td>Scope 2 market-based</td><td>1.234,5 tCO2e</td><td>800</td></tr>"
    b"</table></body></html>"
)


#: Glaston's converter emits one word per line, so a label a reader sees as
#: "Scope 1" reaches us as "Scope \n 1" - all 68 occurrences in that filing.
#: `normalise_text` keeps the newline on purpose, as separator information.
WRAPPED = (
    b"<html><body><table>"
    b"<tr><td>Scope \n 1 \n emissions</td><td>9 \n 559</td></tr>"
    b"</table></body></html>"
)


def blocks() -> list[Block]:
    return list(parse_report(REPORT).blocks)


def wrapped_blocks() -> list[Block]:
    return list(parse_report(WRAPPED).blocks)


def row(concept: str = "scope1") -> dict[str, str]:
    return {
        "entity_name": "Test AG",
        "country": "DE",
        "fiscal_year": "2024",
        "period_end": "2024-12-31",
        "concept_key": concept,
        "region_start": "0",
        "region_end": "9999",
    }


class TestProposeCanonical:
    """Locale is read off the string's shape, never off the filing's country."""

    @pytest.mark.parametrize(
        ("printed", "expected"),
        [
            ("12 345", "12345"),
            ("1 234,5", "1234.5"),
            ("1.234,56", "1234.56"),
            ("1,234.56", "1234.56"),
            ("0,5", "0.5"),
            ("48 000 MWh", "48000"),
            ("(1 200)", "-1200"),
            ("-1 200", "-1200"),
        ],
    )
    def test_shapes_seen_in_the_corpus(self, printed: str, expected: str) -> None:
        assert propose_canonical(printed) == expected

    def test_the_genuinely_ambiguous_case_is_only_a_proposal(self) -> None:
        """``1.234`` is 1234 or 1.234 and nothing in the string says which.

        The tool guesses the commoner reading and requires the human to accept
        it; this test pins the guess so a silent change would be caught.
        """
        assert propose_canonical("1.234") == "1234"

    def test_a_string_with_no_digits_gives_up(self) -> None:
        assert propose_canonical("n/a") is None
        assert propose_canonical("-") is None

    def test_every_proposal_is_accepted_by_the_evaluator(self) -> None:
        for printed in ("12 345", "1.234,56", "0,5", "(1 200)"):
            proposal = propose_canonical(printed)
            assert proposal is not None
            parse_canonical_decimal(proposal)


class TestWrappedText:
    """The defect that would have poisoned the labels rather than crashed.

    Glaston breaks ``Scope 1`` across a newline in every one of its 68
    occurrences. Before this, a literal search for ``scope 1`` returned nothing
    there - so an annotator would have recorded "not disclosed" for a filing
    that reports it on every page, and the gold set would have encoded the
    tool's blind spot as ground truth, inflating recall.
    """

    def test_search_matches_across_a_newline(self) -> None:
        found = find_from(wrapped_blocks(), "scope 1", 0)
        assert found is not None

    def test_the_pager_shows_a_wrapped_block_on_one_line(self) -> None:
        """A newline in a block would otherwise desynchronise every ordinal."""
        page = render(wrapped_blocks(), 0)
        body = [line for line in page.splitlines() if not line.startswith("      --")]
        assert len(body) == len(wrapped_blocks())
        assert "Scope 1 emissions" in page

    def test_a_wrapped_figure_is_stored_in_its_raw_form(self) -> None:
        """`value_reported` must be a literal substring of the snippet."""
        block = next(b for b in wrapped_blocks() if "559" in b.text)
        located = locate_reported("9 559", block.text)
        assert located is not None
        assert located in block.text
        assert flatten(located) == "9 559"

    def test_an_absent_value_is_still_refused(self) -> None:
        block = next(b for b in wrapped_blocks() if "559" in b.text)
        assert locate_reported("12 345", block.text) is None

    def test_the_contract_holds_end_to_end_on_a_wrapped_block(self) -> None:
        all_blocks = wrapped_blocks()
        index = next(i for i, b in enumerate(all_blocks) if "559" in b.text)
        stream = io.StringIO(f"{index + 1}\n9 559\nt CO2e\n\n\n")

        decision = annotate_row(row(), all_blocks, "[1/1]", stream)

        assert decision is not None
        assert decision.value == "9559"
        # The constraint evaluate_gold enforces, on text the reader never saw.
        assert decision.value_reported in decision.snippet


#: What PDF converters put in place of ordinary characters. Written as escapes
#: rather than literals, exactly as `_GROUPING` and `_DASHES` are in the module
#: under test: all three are invisible or near-invisible in a source listing,
#: and a reader has to be able to see which is which.
LIGATURE_FI = "\ufb01"  # 43 of these in AB "KN Energies", plus 15 of U+FB02
SUBSCRIPT_2 = "\u2082"  # SKAGI prints tCO2e with this inside the unit
PRIVATE_1 = ""  # Bunker Holding's headings draw the digit 1 with this

#: Both kinds in one document: a ligature and a subscript, which fold back to
#: plain letters, and a private-use glyph, which cannot and must not.
SUBSTITUTED = (
    "<html><body><table>"
    f"<tr><td>Identi{LIGATURE_FI}ed Scope 1 emissions</td>"
    f"<td>9 559 tCO{SUBSCRIPT_2}e</td></tr>"
    f"<tr><td>E{PRIVATE_1}-6 GROSS EMISSIONS</td><td>1 234</td></tr>"
    "</table></body></html>"
).encode()


def substituted_blocks() -> list[Block]:
    return list(parse_report(SUBSTITUTED).blocks)


class TestSubstitutedGlyphs:
    """The Glaston defect's second face: text that is present but unsearchable.

    Five of the ten gold-set filings carry glyphs a converter wrote for ordinary
    characters. Two kinds, and the whole design turns on keeping them apart: a
    ligature is decodable and must be folded, a private-use codepoint is not and
    must be reported. Either one, left alone, ends the same way as the wrapped
    text above - a search comes back empty, the annotator reads that as "not
    disclosed", and the tool's blind spot enters the gold set as truth.
    """

    def test_a_ligature_is_found_by_its_plain_letters(self) -> None:
        assert find_from(substituted_blocks(), "identified", 0) is not None

    def test_a_subscript_unit_is_found_by_its_plain_form(self) -> None:
        """SKAGI prints ``tCO2e`` with a subscript two; ``/tCO2e`` must reach it."""
        assert find_from(substituted_blocks(), "tCO2e", 0) is not None

    def test_folding_changes_length_and_flattening_does_not(self) -> None:
        """The reason these are two functions and not one.

        NFKC turns one character into two. Anything that maps a position in the
        flattened text back into the raw block - `locate_reported` - would slide
        by exactly that much and slice the wrong substring, while every
        downstream check still passed.
        """
        raw = f"Identi{LIGATURE_FI}ed"
        assert len(fold(raw)) == len(raw) + 1
        assert len(flatten(raw)) == len(raw)

    def test_the_stored_value_is_still_literal_in_a_folded_block(self) -> None:
        """`value_reported` must survive as a substring of the snippet."""
        block = next(b for b in substituted_blocks() if "559" in b.text)
        located = locate_reported("9 559", block.text)
        assert located is not None
        assert located in block.text

    def test_the_contract_holds_end_to_end_through_a_ligature(self) -> None:
        all_blocks = substituted_blocks()
        index = next(i for i, b in enumerate(all_blocks) if "559" in b.text)
        stream = io.StringIO(f"{index + 1}\n9 559\nt CO2e\n\n\n")

        decision = annotate_row(row(), all_blocks, "[1/1]", stream)

        assert decision is not None
        assert decision.value == "9559"
        assert decision.value_reported in decision.snippet

    def test_a_private_use_glyph_is_never_guessed(self) -> None:
        """Folding must not invent the digit the font happens to draw."""
        heading = f"E{PRIVATE_1}-6"
        assert PRIVATE_1 in fold(heading)
        assert "E1-6" not in fold(heading)

    def test_private_use_glyphs_are_counted_so_a_miss_can_be_explained(self) -> None:
        carriers, glyphs = undecodable_blocks(substituted_blocks())
        assert carriers == 1
        assert glyphs == 1
        assert undecodable("plain text") == 0

    def test_an_ascii_search_still_cannot_reach_a_private_use_heading(self) -> None:
        """Pinned as a known residue, not a regression: it is unfixable here.

        Recovering the character would mean reading the embedded font's cmap.
        The honest behaviour is to miss it and say so, which is why
        `undecodable_blocks` exists and why the pager prints it up front.
        """
        assert find_from(substituted_blocks(), "E1-6", 0) is None
        assert undecodable_blocks(substituted_blocks())[0] > 0

    def test_the_candidate_list_shows_what_the_page_prints(self) -> None:
        """Matched folded, displayed flattened - never text the document lacks."""
        found = candidates(substituted_blocks(), "scope1")
        assert found, "the ligature block names Scope 1"
        assert LIGATURE_FI in found[0][1]


class TestCandidates:
    """Locating a discussion is Ctrl-F; choosing a figure is the judgement.

    This is the only part of the annotation a gold set can safely have done for
    it, and the boundary is exact: the list says where the concept is named and
    never which number in that place is the answer.
    """

    def test_it_finds_the_marker_hits(self) -> None:
        found = candidates(blocks(), "scope1")
        assert found
        assert all("Scope 1" in text for _, text in found)

    def test_the_plural_form_is_matched(self) -> None:
        """ "Gross Scopes 1, 2, 3" is an ordinary E1-6 heading, and the pattern
        used to miss it while already matching the French plural.

        50 blocks across the ten climate regions name a scope only this way.
        """
        assert CONCEPT_MARKERS["scope1"].search("Gross Scopes 1, 2, 3 and Total GHG")
        assert CONCEPT_MARKERS["scope1"].search("GHG emissions outside of scopes 1-3")
        assert CONCEPT_MARKERS["scope3"].search("Scopes 3 emissions were restated")
        # The singular must keep working, and an unrelated word must not match.
        assert CONCEPT_MARKERS["scope1"].search("Scope 1 GHG emissions (t CO2e)")
        assert not CONCEPT_MARKERS["scope1"].search("scoped 1 million")

    def test_an_enumerated_plural_is_reached_only_by_its_first_number(self) -> None:
        """ "Scopes 1, 2, 3" names three scopes and matches one of them.

        The numbers after the first are not adjacent to the word, so no pattern
        of this shape can reach them. Pinned because it bounds what the widening
        above bought: such a heading puts the block in `scope1`'s candidate list
        and in neither of the others'.
        """
        heading = "Gross Scopes 1, 2, 3 and Total GHG emissions"
        assert CONCEPT_MARKERS["scope1"].search(heading)
        assert not CONCEPT_MARKERS["scope3"].search(heading)

    def test_it_keeps_document_order(self) -> None:
        """Ranking would teach the annotator where a machine expects to look."""
        found = candidates(blocks(), "scope1")
        assert [index for index, _ in found] == sorted(index for index, _ in found)

    def test_hits_in_the_same_place_collapse_to_one(self) -> None:
        """Otherwise a table of Scope 1 rows offers a jump point per cell."""
        found = candidates(wrapped_blocks(), "scope1")
        assert len(found) == 1

    def test_no_hit_is_reported_as_no_hit_not_as_an_absence(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The markers are vocabulary; a filing may word a concept differently.

        Reading an empty list as "not disclosed" is exactly how a tool's blind
        spot becomes a gold-set label.
        """
        show_candidates(blocks(), "energy_total")
        printed = capsys.readouterr().out
        assert "not an absence" in printed

    def test_numeric_neighbourhoods_are_marked_not_promoted(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        show_candidates(blocks(), "scope1")
        printed = capsys.readouterr().out
        assert "with figures nearby" in printed
        assert "nothing ranked" in printed


class TestUnitFromLabel:
    """ESRS rows print their unit in the label, so it need not be retyped fifty
    times. It is still shown and still has to be accepted.
    """

    def label(self, text: str) -> str | None:
        html = (
            "<html><head><meta charset='utf-8'></head><body><table><tr>"
            f"<td>{text}</td><td>1 000</td></tr></table></body></html>"
        )
        parsed = list(parse_report(html.encode()).blocks)
        index = next(i for i, block in enumerate(parsed) if "1 000" in block.text)
        return unit_from_label(table_place(parsed, index))

    def test_a_trailing_unit_is_offered(self) -> None:
        assert self.label("Scope-1-THG-Bruttoemissionen (t CO2e)") == "t CO2e"

    def test_a_digit_inside_the_unit_does_not_disqualify_it(self) -> None:
        """CO2 contains a 2; rejecting on digits rejects the commonest unit."""
        assert self.label("Emissions (t CO2e)") == "t CO2e"

    def test_a_leading_unit_survives_a_trailing_sentence(self) -> None:
        assert self.label("Gesamtenergieverbrauch (MWh) (Summe der Zeilen 6, 7 und 11)") == "MWh"

    def test_a_leading_qualifier_does_not_win_over_the_unit(self) -> None:
        """Taking the first bracket returns 'Scope-3-' on this real label."""
        assert self.label("Gesamte indirekte (Scope-3-) THG-Bruttoemissionen (t CO2e)") == "t CO2e"

    def test_a_label_with_no_bracket_offers_nothing(self) -> None:
        assert self.label("Scope 1 emissions") is None

    def test_accepting_the_offer_records_it(self) -> None:
        """Enter at the unit prompt takes the offer rather than leaving it blank."""
        all_blocks = blocks()
        index = find_from(all_blocks, "12 345", 0)
        assert index is not None
        # The fixture's label carries no bracketed unit, so Enter must still be
        # refused there - the offer only exists when the document supplies one.
        stream = io.StringIO(f"{index + 1}\n12 345\n\ntCO2e\n\n\n")
        decision = annotate_row(row(), all_blocks, "[1/1]", stream)
        assert decision is not None and decision.unit_reported == "tCO2e"


class TestTableContext:
    """Cell positions come from the markup, so nobody has to count values.

    Measured on AT&S: the emissions row prints five figures under seven
    headings, and cells 13 and 15 carry unrelated text rather than being empty.
    Counting visible values to infer a column therefore slides, and the tell is
    that the anchor's own XPath already ends ``td[9]`` - the same index as the
    ``2025/26`` heading. The document knew; the annotator was being asked to
    guess.
    """

    def test_the_anchor_cell_is_marked(self) -> None:
        all_blocks = blocks()
        index = find_from(all_blocks, "12 345", 0)
        assert index is not None
        assert "*" in table_context(all_blocks, index)

    def test_the_heading_at_the_same_index_is_visible(self) -> None:
        """The whole point: read the column off the position, not off a count."""
        all_blocks = blocks()
        index = find_from(all_blocks, "12 345", 0)
        assert index is not None
        rendered = table_context(all_blocks, index)
        assert "2024" in rendered
        marked = next(line for line in rendered.splitlines() if "*" in line)
        position = marked.split("*")[0].rsplit("[", 1)[-1].rstrip("]")
        heading = next(line for line in rendered.splitlines() if "2024" in line and "*" not in line)
        assert f"[{position}] 2024" in heading

    def test_it_applies_no_header_rule_of_its_own(self) -> None:
        """It prints opening rows, it does not decide which row is a header."""
        rendered = table_context(blocks(), 1)
        assert "cell positions as the markup declares them" in rendered

    def test_a_block_outside_any_table_yields_nothing(self) -> None:
        """Most of the PDF-derived half has no table markup at all."""
        prose = next(i for i, b in enumerate(blocks()) if "mitigation" in b.text)
        assert table_context(blocks(), prose) == ""


class TestScaleProposal:
    """The silent-corruption case: a table in kt, a gold set in tonnes.

    Nothing downstream would catch it. The figure is plausible, the snippet
    matches, the XPath resolves - and the extractor gets scored as wrong for
    being right. So the scaling happens where the human can see it.
    """

    def test_kilotonnes_scale_to_tonnes(self) -> None:
        proposal, note = scale_proposal("12.3", "kt CO2e", "scope1")
        assert proposal == "12300"
        assert "12.3 -> 12300" in note

    def test_tonnes_pass_through_silently(self) -> None:
        assert scale_proposal("12345", "t CO2e", "scope1") == ("12345", "")

    def test_gigawatt_hours_scale_to_megawatt_hours(self) -> None:
        proposal, _ = scale_proposal("48.5", "GWh", "energy_total")
        assert proposal == "48500"

    def test_joules_are_refused_because_the_factor_is_not_a_power_of_ten(self) -> None:
        proposal, note = scale_proposal("850", "TJ", "energy_total")
        assert proposal is None
        assert "MWh" in note

    def test_an_energy_unit_on_a_scope_row_is_named_as_the_wrong_row(self) -> None:
        """The signal that matters, and it nearly got buried.

        In the field an annotator anchored the total energy consumption while
        the worksheet was asking for a Scope figure. The tool said only "unit
        not recognised - taken as already in tCO2e", which reads as a units
        quibble rather than the truth: the anchor is on the wrong concept.
        """
        proposal, note = scale_proposal("1023618.4", "MWh", "scope3")
        assert proposal is None
        assert "measures energy" in note
        assert "tCO2e" in note

    def test_a_ghg_unit_on_the_energy_row_is_caught_the_same_way(self) -> None:
        proposal, note = scale_proposal("36613.6", "t CO2e", "energy_total")
        assert proposal is None
        assert "MWh" in note

    def test_an_unrecognised_unit_says_so_instead_of_assuming(self) -> None:
        proposal, note = scale_proposal("12345", "Tonnen", "scope1")
        assert proposal == "12345"
        assert "not recognised" in note

    def test_a_scaled_proposal_is_still_accepted_by_the_evaluator(self) -> None:
        proposal, _ = scale_proposal("12.3", "kt CO2e", "scope1")
        assert proposal is not None
        parse_canonical_decimal(proposal)


class TestPager:
    def test_search_finds_a_later_block(self) -> None:
        found = find_from(blocks(), "scope 2", 0)
        assert found is not None
        assert "Scope 2" in blocks()[found].text

    def test_search_wraps_rather_than_missing_an_earlier_hit(self) -> None:
        all_blocks = blocks()
        found = find_from(all_blocks, "Scope 1", len(all_blocks) - 1)
        assert found is not None and "Scope 1" in all_blocks[found].text

    def test_numeric_blocks_are_marked(self) -> None:
        page = render(blocks(), 0)
        numeric = [line for line in page.splitlines() if "12 345" in line]
        assert numeric and numeric[0].split()[1] == "#"


class TestAnnotateRow:
    def test_an_anchored_value_produces_a_contract_compliant_decision(self) -> None:
        all_blocks = blocks()
        index = find_from(all_blocks, "12 345", 0)
        assert index is not None
        # ordinal, printed value, printed unit, accept the proposal, no notes
        stream = io.StringIO(f"{index + 1}\n12 345\ntCO2e\n\n\n")

        decision = annotate_row(row(), all_blocks, "[1/1]", stream)

        assert decision is not None
        assert decision.status == "present"
        assert decision.value == "12345"
        assert decision.unit == CANONICAL_UNITS["scope1"]
        assert decision.xpath.startswith("/")
        # The two constraints evaluate_gold enforces on a present fact.
        assert decision.value_reported in decision.snippet
        parse_canonical_decimal(decision.value)

    def test_a_grouped_decimal_survives_the_round_trip(self) -> None:
        all_blocks = blocks()
        index = find_from(all_blocks, "1.234,5", 0)
        assert index is not None
        stream = io.StringIO(f"{index + 1}\n1.234,5\ntCO2e\n\n\n")

        decision = annotate_row(row("scope2_market"), all_blocks, "[1/1]", stream)

        assert decision is not None
        assert decision.value == "1234.5"
        assert decision.value_reported == "1.234,5"

    def test_a_short_anchor_records_its_line_context(self) -> None:
        """A bare number is a useless snippet; the surrounding line goes in notes."""
        all_blocks = blocks()
        index = find_from(all_blocks, "6 000", 0)
        assert index is not None
        stream = io.StringIO(f"{index + 1}\n6 000\ntCO2e\n\n\n")

        decision = annotate_row(row(), all_blocks, "[1/1]", stream)

        assert decision is not None
        assert decision.notes.startswith("line context:")
        assert "Scope 1" in decision.notes

    def test_go_moves_without_committing(self) -> None:
        """Moving and anchoring must be different keys.

        A bare number anchors, so without ``g`` the only key that looks like
        "show me block 978" is the one that cannot be taken back.
        """
        all_blocks = blocks()
        stream = io.StringIO(f"g{len(all_blocks)}\ns\n")
        assert annotate_row(row(), all_blocks, "[1/1]", stream) is None

    def test_go_past_the_end_clamps_rather_than_failing(self) -> None:
        stream = io.StringIO("g99999\ns\n")
        assert annotate_row(row(), blocks(), "[1/1]", stream) is None

    def test_an_unrecognised_command_does_not_label_anything(self) -> None:
        """A pasted command often carries a stray character; it must be inert."""
        stream = io.StringIO("- /Scope 1\ns\n")
        assert annotate_row(row(), blocks(), "[1/1]", stream) is None

    def test_a_value_absent_from_the_block_is_refused(self) -> None:
        """Otherwise the worksheet would fail validation long after the session."""
        all_blocks = blocks()
        index = find_from(all_blocks, "12 345", 0)
        assert index is not None
        stream = io.StringIO(f"{index + 1}\n99999\ns\n")

        assert annotate_row(row(), all_blocks, "[1/1]", stream) is None

    def test_an_empty_unit_is_re_asked_not_accepted(self) -> None:
        """An empty unit passes here and fails validation later.

        `validate_gold_rows` requires every fact column on a present row, so
        accepting one ends the session looking complete over an invalid sheet.
        """
        all_blocks = blocks()
        index = find_from(all_blocks, "12 345", 0)
        assert index is not None
        # ordinal, value, blank unit (rejected), real unit, accept, no notes
        stream = io.StringIO(f"{index + 1}\n12 345\n\ntCO2e\n\n\n")

        decision = annotate_row(row(), all_blocks, "[1/1]", stream)

        assert decision is not None
        assert decision.unit_reported == "tCO2e"

    def test_a_figure_at_the_list_prompt_is_diagnosed(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The commonest way to get lost: backing out of an anchor unnoticed."""
        stream = io.StringIO("426.432,0\ns\n")
        assert annotate_row(row(), blocks(), "[1/1]", stream) is None
        assert "looks like a figure" in capsys.readouterr().out

    def test_backing_out_of_an_anchor_says_so(self, capsys: pytest.CaptureFixture[str]) -> None:
        all_blocks = blocks()
        index = find_from(all_blocks, "12 345", 0)
        assert index is not None
        stream = io.StringIO(f"{index + 1}\n\ns\n")
        assert annotate_row(row(), all_blocks, "[1/1]", stream) is None
        assert "nothing written" in capsys.readouterr().out

    def test_an_anchor_can_be_abandoned_after_the_value(self) -> None:
        """Past the value prompt there was no way back, and Enter *accepted*.

        An annotator who realises mid-anchor that they are on the wrong row had
        only Ctrl-C, which ends the whole session.
        """
        all_blocks = blocks()
        index = find_from(all_blocks, "12 345", 0)
        assert index is not None
        for script in (
            f"{index + 1}\n12 345\n!\ns\n",  # abandon at the unit
            f"{index + 1}\n12 345\ntCO2e\n!\ns\n",  # abandon at the canonical
        ):
            assert annotate_row(row(), all_blocks, "[1/1]", io.StringIO(script)) is None

    def test_absent_is_a_first_class_answer(self) -> None:
        decision = annotate_row(row(), blocks(), "[1/1]", io.StringIO("a\nnot disclosed\n"))
        assert decision == Decision(status="absent", notes="not disclosed")

    def test_quitting_raises_rather_than_returning_a_label(self) -> None:
        with pytest.raises(EOFError):
            annotate_row(row(), blocks(), "[1/1]", io.StringIO("q\n"))

    def test_end_of_input_is_a_quit_not_a_skip(self) -> None:
        with pytest.raises(EOFError):
            annotate_row(row(), blocks(), "[1/1]", io.StringIO(""))


class TestAutomaticValidation:
    """Checking per row, because a fault found at row 50 costs 50 rows.

    Nothing here can distinguish the one wrong row from the forty-nine right
    ones after the fact, so the check has to happen while the annotator is still
    looking at the table.
    """

    def test_a_clean_worksheet_reports_nothing(self) -> None:
        own, others = check_row(gold_rows(), 0, Path("data/documents.parquet"))
        assert own == [] and others == []

    def test_an_absent_row_carrying_provenance_is_caught(self) -> None:
        """No document is read: an absent row has no provenance to verify."""
        rows = gold_rows()
        rows[0].update(label_status="absent", value="1", annotator="A", review_status="single")
        own, _ = check_row(rows, 0, Path("no/such/documents.parquet"))
        assert any("absent fact must leave" in message for message in own)

    def test_a_provenance_fault_names_the_real_csv_line(self) -> None:
        """`verify_provenance` numbers by position in the list it is handed.

        A single-row call therefore always said "row 2", naming the wrong line
        at the one moment the annotator needs the right one.
        """
        rows = gold_rows()
        rows[30].update(
            label_status="present",
            value="1",
            unit="tCO2e",
            value_reported="1",
            unit_reported="t",
            xpath="/html/body/nope",
            snippet="1",
            annotator="A",
            review_status="single",
        )
        own, _ = check_row(rows, 30, Path("data/documents.parquet"))
        assert own
        assert all(message.startswith("row 32:") for message in own)

    def test_a_fault_in_another_row_never_touches_this_one(self) -> None:
        """Reverting someone else's row would destroy work this tool did not do."""
        rows = gold_rows()
        rows[7]["triage"] = "weak"
        own, others = check_row(rows, 0, Path("data/documents.parquet"))
        assert own == []
        assert any("triage" in message for message in others)

    def test_whole_set_complaints_are_not_attributed_to_a_row(self) -> None:
        """The filing count is a property of the sheet, not of any one row."""
        own, others = check_row(gold_rows(filings=3), 0, Path("data/documents.parquet"))
        assert own == []
        assert any("8-10 filings" in message for message in others)


class TestBlank:
    def test_it_clears_every_column_the_tool_may_write(self) -> None:
        row = dict.fromkeys(GOLD_COLUMNS, "written")
        blank(row)
        assert all(row[column] == "" for column in WRITABLE)

    def test_it_leaves_the_filing_identity_alone(self) -> None:
        """The safety property. A revert must never move a row to another document.

        Hashes, offsets and the source URL are worksheet metadata: this tool
        reads them and has no business writing them, so a bug in the revert path
        cannot silently repoint a row.
        """
        row = dict.fromkeys(GOLD_COLUMNS, "metadata")
        blank(row)
        untouched = set(GOLD_COLUMNS) - set(WRITABLE)
        assert untouched  # the test would be vacuous otherwise
        assert all(row[column] == "metadata" for column in untouched)
        for column in ("filing_id", "report_sha256", "region_start", "concept_key"):
            assert column in untouched


class TestSelected:
    """Revisiting one row had to be possible.

    `--redo` re-offers all fifty, which is not what anyone wants after the audit
    points at a single one.
    """

    def entry(self, **overrides: str) -> dict[str, str]:
        base = {
            "entity_name": "SKAGI HF.",
            "concept_key": "scope2_market",
            "filing_id": "filings.xbrl.org:24999",
        }
        base.update(overrides)
        return base

    def test_no_filter_selects_everything(self) -> None:
        assert selected(self.entry(), None)
        assert selected(self.entry(), "")

    def test_a_filer_substring_matches_case_insensitively(self) -> None:
        assert selected(self.entry(), "skagi")
        assert not selected(self.entry(), "petrol")

    def test_a_concept_alone_matches(self) -> None:
        assert selected(self.entry(), "scope2_market")
        assert not selected(self.entry(), "energy_total")

    def test_filer_and_concept_together_must_both_match(self) -> None:
        assert selected(self.entry(), "SKAGI:scope2_market")
        assert not selected(self.entry(), "SKAGI:energy_total")
        assert not selected(self.entry(), "OVS:scope2_market")

    def test_a_bare_concept_after_the_colon_ignores_the_filer(self) -> None:
        """`:scope1` reads as "this concept, whichever filer"."""
        assert selected(self.entry(concept_key="scope1"), ":scope1")

    def test_the_filing_id_is_matchable_too(self) -> None:
        assert selected(self.entry(), "24999")


class TestApply:
    def test_an_absent_row_leaves_every_fact_column_empty(self) -> None:
        """evaluate_gold rejects an absent row that carries provenance."""
        target = dict.fromkeys(
            (
                "label_status",
                "value",
                "unit",
                "value_reported",
                "unit_reported",
                "xpath",
                "snippet",
                "annotator",
                "review_status",
                "notes",
            ),
            "stale",
        )
        apply(target, Decision(status="absent"), "A. Nnotator")
        assert target["label_status"] == "absent"
        assert all(
            target[column] == ""
            for column in ("value", "unit", "value_reported", "unit_reported", "xpath", "snippet")
        )

    def test_review_status_is_single_so_scoring_stays_blocked(self) -> None:
        """One person labelling is not a reviewed gold set, and must not read as one."""
        target: dict[str, str] = {}
        apply(target, Decision(status="absent"), "A. Nnotator")
        assert target["review_status"] == "single"
        assert target["annotator"] == "A. Nnotator"
