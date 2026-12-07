"""Telling a reported figure from a target, by finding the column header.

Without a header the same digits mean different things and there is no way to
know which. Both examples are from the corpus:

    ALSTOM   "Scope 3 …" | 4,6 | 2021/22 | 3,9 | 3,7 | 2,6 | 2029/30
    header               | Valeur de départ | Année | 2024/25 | Résultats | Cible | Année cible

    REMY     "Scope 3.1" | 122 900 | 92 175 | -25% | 72 511 | -41% | …
    header                   2020  |  2030  | Réduction | 2035 | Réduction | …

Publishing 122 900 as Rémy Cointreau's reported Scope 3.1 would be publishing a
2020 baseline lifted from a decarbonisation trajectory. The extractor currently
abstains on rows like these, correctly. Header association is what would let it
act instead of abstain - and where no header can be found, abstention remains
the answer rather than a guess.

The classification below is deliberately about *shape*, not vocabulary: a data
row is one whose cells end in numbers, a header row is one that does not. Words
only break ties. That is what lets the same rules work across the fourteen
report languages in the corpus without a lexicon per language.

**Round 4: the published path, :func:`find_headers`, abstains entirely.** A
shape-only heuristic for *finding* candidate header rows - built, guarded
twice more (rounds 2 and 3) and corpus-measured - is not the same thing as a
heuristic for *trusting* one, and adversarial review of round 3 found no shape
signal left to close that gap: see :func:`find_headers`'s own docstring for
the measurement and :func:`_candidate_header_stack` for the machinery this
kept, unpublished, for whoever builds column-aware row reconstruction next.
"""

from __future__ import annotations

import re

from esrsdata.extract.tables import (
    _FOOTNOTE,
    _PERIOD,
    _SHORT_NOISE,
    _UNIT,
    _VALUE,
    RowKind,
    RowProfile,
    Table,
    TableRow,
    _tokens,
    caption_words,
    classify_row,
    row_profile,
)

__all__ = [
    "RowKind",
    "RowProfile",
    "classify_row",
    "find_header",
    "find_headers",
    "row_profile",
]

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


def _header_score(row: TableRow) -> float:
    profile = row_profile(row)
    score = min(profile.periods, 4) * 1.0
    if any(_UNIT.match(token) for cell in row.cells for token in _tokens(cell.text)):
        score += 0.8
    if _HEADER_WORDS.search(row.text):
        score += 0.6
    if profile.cells > 1:
        score += 0.4
    score -= 0.5 * profile.values
    score -= 0.06 * max(0, caption_words(row) - 6)
    return score


def _is_wrapped_fragment(row: TableRow) -> bool:
    """Whether ``row`` is the shape a PDF converter's line-wrap leaves behind.

    ``row.vertical`` is only ever set on a layout-derived row (see
    :class:`esrsdata.extract.tables.TableRow`); a single cell on such a row
    means the converter put exactly one run of text on that visual line. A
    caption several words long that happens to wrap - "Fuel/energy",
    "products", "related" on three consecutive lines - produces a run of rows
    with exactly this shape, each individually short enough to pass
    :func:`classify_row`'s caption-word cap. Nothing here can tell such a run
    apart from three genuinely independent one-word headers by shape alone;
    see its use in :func:`_candidate_header_stack`, which refuses the whole
    candidate stack the moment *any* row in it is this shape - not only when
    *every* row is, which is what let a single real row launder any number of
    fragments through before round 3 (see that function's docstring).
    """
    return row.vertical is not None and len(row.cells) == 1


def _trailing_number_run(cell_text: str) -> int:
    """How many tokens run consecutively off the end of ``cell_text`` as bare values.

    Skips units, footnote markers and short decoding noise the same way
    :func:`esrsdata.extract.tables._tail_class` does, but does *not* carry that
    function's single-small-integer exception for a trailing ordinal ("Scope
    1" stays a label because ``1`` is alone). Two or more real values in a
    row, not one, is what turns a cell into a measurement rather than a label
    that happens to end in a number - SA Floridienne's ``div[104]`` band
    reads ``"... Holding t CO2 eq 12 13"`` as a single wordy cell, and the
    lone-ordinal exception would wave the trailing ``13`` through as it does
    for ``"Scope 1"``; asking for a *run* of two catches the pair a single
    exception cannot. See :func:`_is_data_shaped`, its only caller.

    Stops, rather than counting, on a token :func:`esrsdata.extract.tables.
    _tail_class`'s own ``_PERIOD`` check would call a year - the same
    priority order that function uses, and for the same reason its own
    comment gives: "a column headed '2024' is a header, a cell containing
    '2024' is not a measurement." Without this a genuine two-year header cell
    like USTC's ``"DKK '000 Note 2026 2025"`` reads as a run of two bare
    values and gets called data-shaped by mistake; the slashed form
    (``"2025/26"``) already escapes on its own only because ``/`` sits
    outside :data:`esrsdata.extract.tables._VALUE`'s character class, which
    is punctuation doing semantic work by accident, not by design.
    """
    run = 0
    for token in reversed(_tokens(cell_text)):
        if _UNIT.match(token) or _FOOTNOTE.match(token) or _SHORT_NOISE.match(token):
            continue
        if _PERIOD.match(token):
            break
        if _VALUE.match(token):
            run += 1
            continue
        break
    return run


def _is_data_shaped(row: TableRow) -> bool:
    """Whether ``row`` reads as data even though :func:`classify_row` called it a header.

    ``classify_row``'s "data" test needs two value-tailed cells, or a caption
    six words or shorter, before it calls a row data (see its own docstring) -
    a margin that lets a single trailing figure on an otherwise wordy row read
    as a caption instead. That is exactly the shape of two measured false
    headers: Bunker Holding's ``div[41]`` band publishes "GHG emissions from
    regulated emission trading schemes (%) | 0.0% 0.0% 0.0% 0% | Grid
    electricity | 85.8% No -" as a header, where the second cell alone carries
    four real percentages; What's Cooking's ``div[59]`` publishes a full KPI
    row - "Guard Employee Safety RIFR ... 17.84 18.14 17.11 2025 16.87" - the
    same way. Two independent, shape-only checks catch rows like these: half
    or more of the row's cells end in a real value
    (:attr:`RowProfile.values`, which already grants "Scope 1"-style labels
    their exception), or any single cell ends in a run of two or more values
    back to back (:func:`_trailing_number_run`, which does not grant that
    exception - see its own docstring for why one trailing ordinal and two
    trailing values need different answers).
    """
    profile = row_profile(row)
    if profile.cells and profile.values * 2 >= profile.cells:
        return True
    return any(_trailing_number_run(cell.text) >= 2 for cell in row.cells)


def _candidate_header_stack(table: Table) -> tuple[TableRow, ...]:
    """Every row *shape* alone says names this table's columns, outermost first.

    **Not published.** This is the heuristic :func:`find_headers` retired in
    round 4 - see that function's docstring for why, and the module docstring
    for the one-line version. Kept, tested and documented here rather than
    deleted because column-aware row reconstruction (:mod:`esrsdata.extract`
    has none yet) will need exactly this candidate-finding machinery; it is
    the *trusting* of a candidate that round 3's review found no shape-only
    fix for, not the *finding* of one.

    **A stack, not a row.** Measuring a single-row version against the ``<th>``
    rows authors declare showed why: real tables stack their headings. SOITEC
    puts ``Donnée de référence | Données | Variation | Jalons et cibles`` above
    ``2020 | 2025 | 2024 | 2023 | N / N-1 | 2026 | 2030``, and both levels carry
    meaning that the other does not. The grouping row says which columns are
    results and which are targets; the year row says *which* year. Discard
    either and a figure is still ambiguous, so the ambiguity this module exists
    to remove would survive.

    An empty result is a real answer. A table whose columns cannot be named
    should yield nothing rather than a value whose meaning is a guess.

    **Unsegmented tables are refused outright.** A layout table is a whole page,
    not a table, and "the row above the first data row" means nothing there.
    Measured before the guard existed: on What's Cooking this returned a stack
    for 22 of 25 pages, and the stacks were wrapped label fragments -
    ``Fuel/energy // products // related`` - not headers. Confident nonsense is
    worse than silence, so the refusal is structural rather than advisory.

    **A stack is returned only when every row in it clears three checks.**
    The first cut - refuse unless *all* rows were wrapped fragments - let one
    real row launder any number of fragments through, and independently
    published data rows and split captions as if they were headers: measured
    on the 16 markup-free filings in the corpus (see
    ``docs/corpus-structure.md`` item 4), most of the stacks that shape ever
    returned were wrong. The guard now runs the other way: a row survives only
    if :func:`classify_row` already called it ``"header"`` (guaranteed by
    construction, see below), :func:`_is_wrapped_fragment` says no - a
    genuinely independent header can still be one cell wide in a single-column
    PDF layout, but the run of fragments named above cannot be told apart from
    it by shape, so both are refused together, abstention over a coin flip -
    and :func:`_is_data_shaped` says no. The *stack* is returned only if every
    row in it clears all three; otherwise the whole stack is refused, not
    trimmed down to whatever survives, because a header stack missing its
    grouping or its year row is exactly as ambiguous as having none.

    **Round 4 correction, and the number that actually matters.** Every count
    above and in ``docs/corpus-structure.md``'s round-3 entry was measured
    with a scope bug: :func:`esrsdata.documents.segment.find_climate_region`
    returns ``None`` on two of the 16 markup-free filings (A/S United
    Shipping & Trading Company, TERME Čatež), and passing that ``None``
    through to :func:`esrsdata.extract.tables.detect_layout_tables` makes it
    scan the *whole annual report*, not the climate region the "16
    markup-free filings" scope claims - see ``docs/corpus-structure.md`` item
    4, round 4, for the full accounting. Rerun with that bug fixed (filings
    with no locatable climate region skipped, 14 of 16 remain): 36 segments,
    28 pre-guard candidate stacks, 3 after this guard - not 108/41/9. Reading
    all 3 survivors by hand, only **one** genuinely names its table's columns
    (SA Floridienne's ``div[103]`` GHG-emissions unit/year pair); What's
    Cooking's ``div[70]`` is a 2-cell *units* row ("EUR'000 % EUR'000 % ...")
    against an 18-column table - it gives units, not names, and aligns to no
    column, so counting it as correct (as round 3 did, "2 of 9") was itself
    wrong; SA Floridienne's ``div[98]`` is the French sentence described
    above. All six of round 3's A/S United Shipping & Trading Company
    survivors - the section-tab-sidebar and font-decoding contamination
    described below - are gone in this count because that filing is now
    skipped outright, not because anything here changed.

    The pre-fix, contaminated numbers are kept below because they are what
    the guard was actually built and reviewed against, and because they are
    the corpus's residual failure modes at their most concentrated: reading
    the original 9 survivors by hand, 8 do not genuinely name their table's
    columns (round 3 counted only 7 as wrong, having wrongly credited What's
    Cooking's ``div[70]`` as the second good one - see above). Six of those
    are on A/S United Shipping & Trading Company - that filing's PDF prints a
    running section-tab sidebar down every page ("BOARDS", "GENERAL
    INFORMATION", ...) that recurs too irregularly for
    :func:`esrsdata.extract.tables.page_furniture`'s page-edge-only scope to
    catch, and font-decoding artifacts (private-use-area glyphs) that read as
    ordinary words to every shape check here - and that filing should never
    have been scanned this way at all (see above). Round 3's own review tried
    two adversarial mechanisms, scored against its own (uncorrected) count of
    7 wrong survivors (the six just named, plus SA Floridienne's ``div[98]``
    sentence, described next), and neither cleanly discriminated the good
    stack from the bad: rejecting rows containing a private-use-area glyph
    closed 2 of that 7, and excluding document-wide (not just page-edge)
    repeated-signature furniture closed 1 of the 7 while also destroying SA
    Floridienne's ``div[103]`` - the one stack that is genuinely correct even
    after this docstring's own correction above - and deleting 418
    otherwise-real A/S United Shipping & Trading Company rows along with it.
    No mechanism measured leaves a clean win. What's Cooking's units row is
    the one failure this docstring's correction adds to round 3's original 7
    - round 3 wrongly counted it as good rather than as an eighth wrong
    survivor - and is already described above; SA Floridienne's ``div[98]``
    sentence was already correctly counted among the original 7.

    This was a deliberately conservative posture and it was measured, not
    assumed - but "most segments abstain" was never the same claim as "the
    segments that do not abstain can be trusted", and round 3's own count of
    how many survivors were trustworthy (2 of 9) was itself wrong (1, not 2 -
    see above). :func:`find_headers`, the published entry point, no longer
    calls this function at all; see its own docstring for the full ruling.
    """
    if not table.segmented:
        return ()
    kinds = [classify_row(row) for row in table.rows]
    try:
        first_data = kinds.index("data")
    except ValueError:
        return ()

    stack = tuple(table.rows[index] for index in range(first_data) if kinds[index] == "header")[-3:]
    if stack and all(not (_is_wrapped_fragment(row) or _is_data_shaped(row)) for row in stack):
        return stack
    return ()


def find_headers(table: Table) -> tuple[TableRow, ...]:
    """Every row that names this table's columns, outermost first.

    **Round 4: this abstains unconditionally. It always returns ``()``.**

    Three rounds built, reviewed and re-guarded a shape-only heuristic for
    *finding* a candidate header stack on a layout-derived table (kept,
    unpublished, as :func:`_candidate_header_stack` - read its docstring for
    the machinery and the full measurement). Round 3's adversarial review
    found the harder problem was never solved: *trusting* a candidate once
    found.

    Two measurements, at two scopes, agree on that. Round 3 scored 9 stacks -
    but 6 of those 9 came from a filing (A/S United Shipping & Trading
    Company) :func:`_candidate_header_stack`'s docstring shows should never
    have been scanned there at all, an unscoped, whole-annual-report sweep
    round 3 mistook for "the climate region" (see that docstring's own "Round
    4 correction" section). Of those 9, only 1 genuinely named its table's
    columns, not round 3's claimed 2. Correcting the scope shrinks the
    corpus-wide sample to 3 non-empty stacks, and the answer does not change:
    still only 1 of them is genuine. Separately, against the 7 non-genuine
    stacks round 3 itself counted at the *unscoped* measurement (before this
    scope correction), the two adversarial discriminators tried each closed
    only part of the problem: rejecting private-use-area glyphs closes 2 of
    those 7, and excluding document-wide (not just page-edge) repeated
    furniture closes 1 of the 7 while also destroying the one genuinely
    correct stack and 418 real data rows along with it. No shape-only
    mechanism measured, at either scope, discriminates a real header from a
    wrapped fragment, a units row or an unrelated sentence cleanly enough to
    publish behind. Confident nonsense is worse than silence for exactly the
    reason the module docstring gives, so the published path abstains
    entirely rather than gamble on a stack this module cannot vouch for - not
    "abstains on the ones we can't verify", which is what rounds 2 and 3
    tried and re-measured as still wrong, but abstains on all of them, until
    column-aware row reconstruction gives this module a real way to check a
    candidate rather than only find one.

    Nothing in ``src/`` or ``scripts/`` calls this function - checked
    directly, see ``docs/corpus-structure.md`` item 4 - so this changes no
    published behaviour anywhere; it makes the already-true "this cannot be
    trusted yet" explicit rather than something a future caller could
    accidentally rely on.
    """
    return ()


def find_header(table: Table) -> TableRow | None:
    """The single most informative header row, or ``None``.

    A convenience over :func:`find_headers` for callers that genuinely need
    one row. Prefer the stack: this discards levels, and the discarded level
    is sometimes the one that says whether a column is an actual or a target.

    Inherits :func:`find_headers`'s round-4 abstention: since that function
    always returns ``()``, this always returns ``None``. :data:`_header_score`
    - the scoring :func:`max` would use to pick a level - is unreachable from
    here for the same reason and is kept only as tested, importable machinery
    for whoever revisits :func:`_candidate_header_stack`.
    """
    stack = find_headers(table)
    return max(stack, key=_header_score) if stack else None
