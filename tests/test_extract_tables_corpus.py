"""Corpus-anchored regression tests: real filings, not synthetic reconstructions.

Every other test in this package builds its rows from a handful of ``<div>``
elements written by hand. That is fast and exact, but it can only prove the
code does what the test's author imagined - it cannot prove the code does the
right thing with what a real converter actually produced, wrapped labels,
running headers and all. These tests load the real filings named in
``docs/corpus-structure.md`` item 4 from the local corpus cache and pin the
measured, current behaviour on each one.

The cache (``data/documents.parquet`` plus the blob store its ``path`` column
points at) is machine-local and untracked, like the rest of this project's
fetched corpus - see ``docs/corpus-structure.md``. Every test here skips
cleanly, with a named reason, when it is not present rather than failing the
suite on a machine that never fetched the corpus.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pandas as pd
import pytest

from esrsdata.documents.segment import find_climate_region
from esrsdata.documents.xhtml import ParsedDocument, parse_report
from esrsdata.extract.headers import (
    _candidate_header_stack,
    _is_data_shaped,
    _is_wrapped_fragment,
    find_header,
    find_headers,
)
from esrsdata.extract.tables import (
    Table,
    _furniture_signature,
    classify_row,
    detect_layout_tables,
    page_furniture,
    segment_layout_table,
)

#: Anchored to this file, not the working directory: pytest can be invoked from
#: anywhere, and a relative path would silently skip every test below - never
#: failing, never explaining why - the moment the working directory is not the
#: repository root.
_DOCUMENTS = Path(__file__).resolve().parent.parent / "data" / "documents.parquet"

pytestmark = pytest.mark.skipif(
    not _DOCUMENTS.exists(),
    reason="data/documents.parquet is untracked local corpus metadata; see docs/corpus-structure.md",
)


def _load(entity_substring: str) -> ParsedDocument:
    """Parse the one cached filing whose entity name contains ``entity_substring``."""
    documents = pd.read_parquet(_DOCUMENTS)
    matches = documents[
        documents["entity_name"].str.contains(entity_substring, case=False, na=False)
    ]
    if matches.empty:
        pytest.skip(f"no cached filing matches {entity_substring!r}")
    row = matches.iloc[0]
    blob = Path(row["path"])
    if not blob.exists():
        pytest.skip(f"corpus blob for {row['entity_name']} is not in the local cache: {blob}")
    with zipfile.ZipFile(blob) as archive:
        content = archive.read(row["member"])
    return parse_report(content)


def _reliable_pages(document: ParsedDocument) -> tuple[Table, ...]:
    """Every geometry-reliable layout page in the document's climate region.

    Matches how ``detect_all_tables`` itself scopes and filters pages, so a
    page pulled out here segments exactly as it would in the real pipeline.

    **Round 4 fix.** When ``find_climate_region`` returns ``None``,
    ``detect_layout_tables(document, None)`` does not refuse - it scans
    ``document.blocks``, the *whole annual report*. Passing that ``None``
    straight through (as this helper used to) silently broke the "climate
    region" half of every scope claim built on it: two of the corpus's 16
    markup-free filings (A/S United Shipping & Trading Company, TERME Čatež)
    have no locatable climate region, so every count that used this helper
    included 72 whole-report segments and 557 whole-report data rows never
    scoped to anything climate-related at all - see ``docs/corpus-structure.md``
    item 4, round 4. A document with no located region returns nothing here
    now, matching what ``RulesExtractor.extract`` already does in production
    (``selected_region is None`` returns ``[]`` there too).
    """
    region = find_climate_region(document)
    if region is None:
        return ()
    return tuple(
        table for table in detect_layout_tables(document, region) if table.geometry_reliable
    )


def _page(pages: tuple[Table, ...], xpath: str) -> Table:
    for page in pages:
        if page.xpath == xpath:
            return page
    pytest.fail(f"{xpath!r} is not a reliable layout page here; have {[p.xpath for p in pages]!r}")


class TestBunkerHoldingRealPage:
    """div[1]/div[20], the ESG Target Overview page.

    Before furniture exclusion, this page's running header - "1 2 3 |
    Management's Review | Bunker Holding Annual Report 2025/26 | 20" - was
    itself the page's only "data" row (a bare page number, alone in its
    cell) and became a one-row false table. That was 25 of Bunker Holding's
    36 climate-region "tables" corpus-wide (docs/corpus-structure.md item 4).
    """

    def test_the_running_header_does_not_become_a_table(self) -> None:
        """Also case 4, re-scoped rather than fixed - see docs/corpus-structure.md item 4.

        Once the running header is excluded as furniture, this page's one
        remaining real data row - "Other Annually | % of tonnage vetted
        81.4%" - has no second data row and no wide row within
        :data:`_MAX_GROW_ROWS` to corroborate it, so the page segments to
        nothing rather than recovering the real ESG target table it holds.
        Pinned here as a known, re-scoped limitation rather than a silent
        regression: if a future change recovers it, this test should change
        too, deliberately.
        """
        document = _load("Bunker Holding")
        pages = _reliable_pages(document)
        furniture = page_furniture(pages)
        page = _page(pages, "/html/body/div[1]/div[20]")
        assert segment_layout_table(page, furniture) == ()

    def test_no_page_in_this_filing_yields_a_one_row_table(self) -> None:
        """Corpus-wide regression for the named 25-of-36 disaster."""
        document = _load("Bunker Holding")
        pages = _reliable_pages(document)
        furniture = page_furniture(pages)
        segments = [seg for page in pages for seg in segment_layout_table(page, furniture)]
        assert segments
        assert all(len(segment.rows) > 1 for segment in segments)


class TestPetrolRealPage:
    """div[1]/div[239]: two footnote-reference numbers, "112" and "113",
    each rendered on its own visual line on a page of pure narrative. Before
    the isolated-number corroboration fix, this bridged into a 5-row false
    table - one of Petrol's 4 climate-region "tables", none of them real.
    """

    def test_footnote_numbers_do_not_seed_a_table(self) -> None:
        document = _load("Petrol")
        pages = _reliable_pages(document)
        furniture = page_furniture(pages)
        page = _page(pages, "/html/body/div[1]/div[239]")
        assert segment_layout_table(page, furniture) == ()

    def test_this_filings_climate_region_yields_no_layout_tables(self) -> None:
        document = _load("Petrol")
        pages = _reliable_pages(document)
        furniture = page_furniture(pages)
        segments = [seg for page in pages for seg in segment_layout_table(page, furniture)]
        assert segments == []


class TestWhatsCookingRealPages:
    def test_div71_gives_exactly_two_disjoint_tables(self) -> None:
        """Verified clean in round 1; re-pinned against the real page here."""
        document = _load("Cooking")
        pages = _reliable_pages(document)
        furniture = page_furniture(pages)
        page = _page(pages, "/html/body/div[71]/div[1]")
        segments = segment_layout_table(page, furniture)
        assert len(segments) == 2
        assert set(segments[0].rows).isdisjoint(segments[1].rows)
        assert any("Total Turnover" in row.text for row in segments[0].rows)
        assert any("Total Opex" in row.text for row in segments[1].rows)

    def test_div72_capex_page_recovers_the_total_but_still_drops_two_rows(self) -> None:
        """Case 4's real page (docs/corpus-structure.md item 4), re-scoped.

        Furniture exclusion (dropping the running footer, which used to be
        misread as this page's own data) and the isolated-number
        corroboration fix (letting "134" - a real "Sum of alignment per
        objective" total - corroborate "Total Capex 4.9% 22,223 ..." instead
        of being read as a footnote mark) together recover a table that
        previously lost its own total row. Two genuinely isolated data rows -
        "5.2 100% 98 100% ..." and "for electric vehicles | 7.4 100% ..." -
        remain more than :data:`_MAX_GROW_ROWS`/:data:`_MAX_BAND_GAP_ROWS`
        from any row that corroborates them and are not recovered. Measured,
        not silent - see the corpus-wide count next to ``_MAX_BAND_GAP_ROWS``
        in tables.py.
        """
        document = _load("Cooking")
        pages = _reliable_pages(document)
        furniture = page_furniture(pages)
        page = _page(pages, "/html/body/div[72]/div[1]")
        segments = segment_layout_table(page, furniture)
        recovered = {row.text for segment in segments for row in segment.rows}

        assert "4.19 100% 30 100% 100% 100% 100%" in recovered
        assert "134" in recovered
        assert "Total Capex 4.9% 22,223 0.6% 0.2% 0.4% 0.6% 0.6%" in recovered
        assert not any("Annual report 2025" in text for text in recovered), (
            "the running footer is page furniture, not a data row"
        )
        assert "5.2 100% 98 100% 100% 100% 100%" not in recovered
        assert not any("for electric vehicles" in text for text in recovered)


class TestTheDisasterStackNeverReturns:
    """The exact case headers.py's own docstring names: "Fuel/energy //
    products // related" on What's Cooking's div[47]/div[1] - three physical
    lines of one wrapped caption that used to become a confident, false
    header stack. Corpus-anchored so nobody has to take the docstring's word
    for it.
    """

    def test_the_named_disaster_page_yields_no_table_at_all(self) -> None:
        """Its only "data" row was the running footer; excluding that as
        furniture leaves the page with no anchor to segment from, which is
        itself the fix - the disaster stack cannot return from a page that
        never reaches find_headers."""
        document = _load("Cooking")
        pages = _reliable_pages(document)
        furniture = page_furniture(pages)
        page = _page(pages, "/html/body/div[47]/div[1]")
        assert segment_layout_table(page, furniture) == ()

    def test_the_guard_actually_fires_on_a_real_segment(self) -> None:
        """A positive case, not just an absence: div[71]/div[1]'s Turnover
        band (see TestWhatsCookingRealPages.test_div71_gives_exactly_two_
        disjoint_tables) has a real pre-guard stack - "Sum of" / "alignment"
        / "per objective", three physical lines of one wrapped caption
        immediately above "Total Turnover" - that :func:`_is_wrapped_fragment`
        refuses. Without this test, loosening or deleting the guard would
        still pass every other test here: div[47], the named disaster page,
        segments to nothing for an unrelated reason (its only "data" row is
        furniture), so it never reaches the guard at all. This is the test
        that actually exercises it.

        Checks :func:`_candidate_header_stack`, not the published
        :func:`find_headers` - round 4 made the latter abstain
        unconditionally, so ``find_headers(turnover_band) == ()`` would pass
        no matter what this guard did, proving nothing about it."""
        document = _load("Cooking")
        pages = _reliable_pages(document)
        furniture = page_furniture(pages)
        page = _page(pages, "/html/body/div[71]/div[1]")
        segments = segment_layout_table(page, furniture)
        turnover_band = next(
            s for s in segments if any("Total Turnover" in row.text for row in s.rows)
        )

        kinds = [classify_row(row) for row in turnover_band.rows]
        first_data = kinds.index("data")
        pre_guard_stack = tuple(
            turnover_band.rows[i] for i in range(first_data) if kinds[i] == "header"
        )[-3:]
        assert [row.text for row in pre_guard_stack] == [
            "Sum of",
            "alignment",
            "per objective",
        ]
        assert all(_is_wrapped_fragment(row) for row in pre_guard_stack)

        assert _candidate_header_stack(turnover_band) == ()
        assert find_headers(turnover_band) == (), "the published path abstains regardless"

    def test_the_wrapped_fragment_guard_fires_on_every_such_stack_in_this_filing(
        self,
    ) -> None:
        """Corpus-wide, falsifiable version of the same guarantee: for every
        segment this filing's real layout pages produce, if the *pre-guard*
        candidate stack contains a wrapped fragment,
        :func:`_candidate_header_stack` refuses it outright rather than
        returning something trimmed. Loosen or delete the guard and this
        breaks - some segment on this filing would then return a stack
        containing a wrapped fragment.

        Replaces the original
        ``test_no_segment_in_this_filings_climate_region_returns_a_wrapped_
        fragment_stack``, which asserted ``not all(_is_wrapped_fragment(row)
        for row in stack)`` against a stack the guard had *already* filtered -
        a check that could not fail no matter what the guard did, vacuous
        under any name it was given."""
        document = _load("Cooking")
        pages = _reliable_pages(document)
        furniture = page_furniture(pages)
        checked_a_wrapped_pre_guard_stack = False
        for page in pages:
            for segment in segment_layout_table(page, furniture):
                kinds = [classify_row(row) for row in segment.rows]
                try:
                    first_data = kinds.index("data")
                except ValueError:
                    continue
                pre_guard_stack = tuple(
                    segment.rows[i] for i in range(first_data) if kinds[i] == "header"
                )[-3:]
                if any(_is_wrapped_fragment(row) for row in pre_guard_stack):
                    checked_a_wrapped_pre_guard_stack = True
                    assert _candidate_header_stack(segment) == ()
                assert find_headers(segment) == (), "the published path abstains regardless"
        assert checked_a_wrapped_pre_guard_stack, (
            "this filing should still produce at least one wrapped-fragment pre-guard stack"
        )


class TestKNEnergiesRealPages:
    """Verified clean in round 1 (both pages already segment to ``()``);
    re-pinned against the real corpus pages rather than a synthetic copy."""

    def test_div45_false_positive_data_row_does_not_segment(self) -> None:
        """div[2]/div[45], v=170.8: "session of KNE Strategy 2050." classifies
        "data" only because a bare year followed by a period matches the
        value regex, with ordinary prose on both sides."""
        document = _load("KN Energies")
        pages = _reliable_pages(document)
        furniture = page_furniture(pages)
        page = _page(pages, "/html/body/div[2]/div[45]")
        assert segment_layout_table(page, furniture) == ()

    def test_div52_pure_narrative_page_has_no_data_rows(self) -> None:
        document = _load("KN Energies")
        pages = _reliable_pages(document)
        furniture = page_furniture(pages)
        page = _page(pages, "/html/body/div[2]/div[52]")
        assert segment_layout_table(page, furniture) == ()


class TestSAFloridienneRealPage:
    """Case 5, re-scoped rather than fixed - see docs/corpus-structure.md item 4.

    div[1]/div[97] holds a real table: a double-materiality impacts/risks/
    opportunities matrix with six visual columns (sub-topic, location in the
    value chain, time horizon, division, positive/negative incidence,
    description). Every cell is descriptive French prose - segmentation is
    anchored on ``classify_row(row) == "data"`` by this item's own design
    (see ``segment_layout_table``'s docstring), and a table with no numeric
    row has no anchor to grow a band from. Recovering it needs a different
    anchor signal entirely, not a tuning of this round's constants, so it is
    re-scoped here rather than attempted.
    """

    def test_the_qualitative_iro_table_has_no_data_row(self) -> None:
        """The page's only "data"-shaped row is its own running header - "Rapport
        annuel Floridienne 2025 | 95", a bare page number alone in its cell -
        which is furniture, not the table. Excluding it leaves nothing: every
        remaining cell is descriptive prose, with no numeric shape anywhere."""
        document = _load("Floridienne")
        pages = _reliable_pages(document)
        furniture = page_furniture(pages)
        page = _page(pages, "/html/body/div[1]/div[97]")
        assert page.rows
        real_rows = [row for row in page.rows if _furniture_signature(row) not in furniture]
        assert real_rows
        assert all(classify_row(row) != "data" for row in real_rows)

    def test_it_therefore_segments_to_nothing(self) -> None:
        document = _load("Floridienne")
        pages = _reliable_pages(document)
        furniture = page_furniture(pages)
        page = _page(pages, "/html/body/div[1]/div[97]")
        assert segment_layout_table(page, furniture) == ()


class TestFindHeadersAbstainsOnRealCorpusData:
    """Round 4: the published :func:`find_headers`/:func:`find_header`
    abstain unconditionally, even here - the one segment in the whole
    corrected-scope corpus where :func:`_candidate_header_stack` gets it
    genuinely right. SA Floridienne's div[1]/div[103] GHG-emissions table has
    a real two-level header (unit row, then the year each column reports);
    every synthetic case in ``tests/test_extract_headers.py`` could in
    principle differ from what a real filing does - this one cannot, because
    it is a real filing.
    """

    def test_a_genuinely_correct_real_candidate_is_still_refused(self) -> None:
        document = _load("Floridienne")
        pages = _reliable_pages(document)
        furniture = page_furniture(pages)
        page = _page(pages, "/html/body/div[1]/div[103]")
        segments = segment_layout_table(page, furniture)
        segment = next(s for s in segments if any("Émissions de GES" in row.text for row in s.rows))

        stack = _candidate_header_stack(segment)
        assert len(stack) == 2
        assert "Unité" in stack[0].text
        assert "2025" in stack[1].text

        assert find_headers(segment) == ()
        assert find_header(segment) is None


class TestRound3DataShapedGuard:
    """Round 3: ``_candidate_header_stack`` refuses a stack unless *every* row
    clears three checks (see its own docstring), not the round-2 guard's "not
    everything is a wrapped fragment". This pins a case the round-2 guard
    could not catch, to prove the difference rather than assume it.
    """

    def test_bunker_div41_percentage_row_would_have_survived_the_round_2_guard(
        self,
    ) -> None:
        """div[1]/div[41]'s candidate stack has three rows; only the middle
        one ("Scope 1 emissions") is a wrapped fragment, so the round-2 guard
        - which refused a stack only when *every* row was one - would have
        returned it, publishing "GHG emissions from regulated emission
        trading schemes (%) | 0.0% 0.0% 0.0% 0% | Grid electricity | 85.8% No
        -" (four real percentages) as a header. The new guard's
        _is_data_shaped check refuses it instead.

        Checks :func:`_candidate_header_stack`, not the published
        :func:`find_headers` - round 4 made the latter abstain
        unconditionally, so ``find_headers(segment) == ()`` would pass no
        matter what ``_is_data_shaped`` did, proving nothing about it."""
        document = _load("Bunker Holding")
        pages = _reliable_pages(document)
        furniture = page_furniture(pages)
        page = _page(pages, "/html/body/div[1]/div[41]")
        segments = segment_layout_table(page, furniture)
        segment = next(
            s for s in segments if any("Type of electricity purchase" in row.text for row in s.rows)
        )
        kinds = [classify_row(row) for row in segment.rows]
        first_data = kinds.index("data")
        pre_guard_stack = tuple(segment.rows[i] for i in range(first_data) if kinds[i] == "header")[
            -3:
        ]
        assert not all(_is_wrapped_fragment(row) for row in pre_guard_stack), (
            "the round-2 guard would have returned this stack"
        )
        assert any(_is_data_shaped(row) for row in pre_guard_stack)
        assert _candidate_header_stack(segment) == ()
        assert find_headers(segment) == (), "the published path abstains regardless"


class TestRound3CorroborationFix:
    """Round 3: _MIN_BAND_WIDE_CELLS's corroboration no longer counts a
    band's own anchor row or a sentence-shaped prose row toward its own
    rescue - see the comment at that comparison in segment_layout_table.
    """

    def test_bunker_div39_prose_anchor_pair_does_not_survive(self) -> None:
        """Band [59, 60]: a spill-response sentence immediately above
        "2026/27 | 0.9 % | Waste", an unrelated figure. Before this fix,
        max_cells=3 read off the anchor row itself rescued this pair into a
        false two-row table."""
        document = _load("Bunker Holding")
        pages = _reliable_pages(document)
        furniture = page_furniture(pages)
        page = _page(pages, "/html/body/div[1]/div[39]")
        segments = segment_layout_table(page, furniture)
        assert not any("0.9 % | Waste" in row.text for segment in segments for row in segment.rows)

    def test_incap_div66_prose_anchor_pairs_do_not_survive(self) -> None:
        """Two bands on this page, each a prose sentence fragment immediately
        above a lone isolated figure. Before this fix, max_cells=3 read off
        the prose row itself rescued both pairs into false two-row tables."""
        document = _load("Incap")
        pages = _reliable_pages(document)
        furniture = page_furniture(pages)
        page = _page(pages, "/html/body/div[1]/div[66]")
        segments = segment_layout_table(page, furniture)
        flat_text = " ".join(row.text for segment in segments for row in segment.rows)
        assert "approximately 4%" not in flat_text
        assert "to 0.38" not in flat_text
