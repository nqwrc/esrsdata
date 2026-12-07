# Why the extractor reaches 12 documents out of 19

**2026-08-06.** The deterministic smoke run produces 75 facts from 12 of the 25 sampled filings.
Nineteen of those are `strong` — they name a GHG Protocol Scope — so seven filings that certainly
discuss emissions returned nothing. This note establishes why, because the answer decides what to
build next and it is not what it first appears.


> **Superseded 2026-08-07, and again 2026-08-08.** These figures predate the encoding fix in `documents.xhtml`. Undeclared XHTML was being read as ISO-8859-1 rather than the XML default of UTF-8, corrupting 730 of the 14,050 blocks in the ten gold-set climate regions - 699 of Floridienne's 1,225 alone. With accented text parsing correctly the same run yielded **87 facts from 14 documents, grounding 87/87**, and 25/25 hashes still verify; the 2026-08-08 climate-region ranking fix then added Cabka as a fact-yielding document, and the run has been **107 facts from 15 documents, grounding 107/107** since (re-measured 2026-09-03). The reasoning below is unaffected; only the counts move, and they move up. Every "75 facts from 12 documents" below is the 2026-08-06 figure, left as written; 107/15 is the current one throughout.


Everything below was measured on the 25-filing corpus, not inferred.

## It is not a rules problem. It is a markup problem.

**Twelve of the nineteen `strong` filings contain no scope-labelled table row at all**, and seven
of those twelve nonetheless produced facts by other means. The split is structural:

| Population | Filings | What the emissions figures sit in |
|---|---:|---|
| Native XHTML with semantic `<table>` | 7 | real `<tr>`/`<td>` markup; `detect_tables` recovers rows and headers |
| PDF-derived XHTML | 12 | a flat run of positioned `<div>` elements; no table markup anywhere |

Bunker Holding is the clean example: 43 blocks in its climate region mention a Scope, and **zero**
of them sit inside a `<table>`. Their XPaths are all of the form
`/html/body/div[1]/div[20]/div[1]/div[11]`. The visual table a reader sees is not a table in the
document.

## The geometry is there, in a stylesheet the parser throws away

The positioned divs carry no inline coordinates. They carry classes:

```
class="t m0 xbd h34 y46c ff4 fs25 fc0 sc0 ls7d ws0"
```

which resolve in the document's own `<style>` block:

| Class | Rule |
|---|---|
| `.y46c` | `bottom: 639.573450px` |
| `.xbd` | `left: 103.956150px` |
| `.h34` | `height: 21.118400px` |
| `.fs25` | `font-size: 26.800000px` |

Bunker Holding's stylesheet is 931,787 characters and defines **14,192 vertical position classes
and 1,034 horizontal ones**. This is the class-encoding scheme PDF-to-HTML converters emit.

So the visual structure is fully recoverable: cluster on `bottom` to get rows, on `left` to get
columns. That is the standard reconstruction for this kind of output. **But
`esrsdata.documents.xhtml.parse_report` strips `<style>` and keeps no attributes**, so the model
discards exactly the information needed.

## A second fragmentation source — measured, and it does not matter

Text is also split by inline XBRL continuation:

```
/html/body/div[1]/div[20]/div[1]/div[11]/ix:continuation
  id="pp-value-3-13-1"  continuedat="pp-value-3-14-1"
```

This looked like a second thing to fix. It is not. Counted across all nineteen `strong` filings:

| | |
|---|---|
| `ix:continuation` elements | 35,940 |
| of those, containing digits | 11,173 |
| of those, mentioning a Scope | 43 |
| **`ix:nonFraction` facts carrying `continuedAt`** | **0** |

Continuation splits *narrative* facts, which is what the specification intends; numeric facts are
never continued. **Following continuation chains would buy nothing for emissions extraction**, and
the step was dropped from the build order rather than built. Recorded here because the assumption
was reasonable and the measurement was cheap.

The line-by-line fragmentation is real, but it comes from the converter's positioned divs — *"for
the majority of Bunker Holding's emissions,"* and *"the plan focuses on portfolio diversification
and"* are two blocks because they are two lines on the page — and that is what the layout channel
addresses.

## What this means for the zero-yield filings

Run `python scripts/diagnose_zero_yield.py` to reproduce. Of the seven that produced nothing, six
have **no scope-labelled table rows to read**. Only Rémy Cointreau has scope rows, and inspecting
them shows the extractor was right to stay silent:

```
Scope 3.1 | 122 900 | 92 175 | -25% | 72 511 | -41% | ...
header:      2020   |  2030  | Réduc-tion | 2035 | ...
```

That is a decarbonisation trajectory: a 2020 baseline followed by targets to 2050. Its Scope 1 and
2 figures are combined — `Scopes 1 & 2 – Scénario 1.5 °C (tCO2eq) … 9 559` — so reporting `9 559`
as Scope 1 would be wrong twice over. **Silence there is correct behaviour, not missing recall.**
The same holds for ALSTOM's rows, whose headers read `Valeur de départ / Année de départ / 2024-25
/ Résultats / Cible / Année cible`: baseline, result and target in one row, distinguishable only
once the header is attached.

That last point is the argument for the row model that already exists in
`esrsdata.extract.tables`: without column headers, a target and a reported figure are the same
digits.

## Step 1 is built and verified

`esrsdata.documents.layout` now parses the stylesheet before it is stripped, resolves the position
classes, and attaches a `Layout` to every block that declares one. Provenance is untouched: XPaths,
character offsets and text are produced exactly as before, and a block with no resolvable class
simply carries `layout=None`.

Measured on Bunker Holding, the filing that produced nothing: **2,333 of 2,333 blocks in the
climate region now carry geometry**, all with a vertical coordinate. Clustering them recovers 1,223
visual lines across 27 pages, and the rows read as rows:

```
Scope 3   | By 2028 | Invest a min. of USD 50 million by 2028 | USD invested | $11.6M
Scope 1+2 | By 2030 | Reduce emissions by 50% (offices, terminals, travel) | % reduction in tCO2e | 45%
Scope 2   | By 2030 | Service operations on 100% renewable energy | % renewable | 61%
```

**Coordinates are page-relative, and getting this wrong is silent.** Each page is its own
positioned container and `bottom` is measured inside it, so the same value recurs on every page.
The first attempt clustered on the coordinate alone and produced lines that spliced an emissions
table together with a governance paragraph twelve pages away — plausible-looking rows made of
unrelated text. Always group by `(page_key(xpath), vertical)`; `layout.page_key` derives the page
from the XPath prefix.

Note also that these rows are again *targets*, not an inventory. The same discipline applies:
column semantics first, extraction second.

## Step 2 is built and verified

`detect_layout_tables` clusters positioned blocks into visual rows and returns them through the
same `Table` / `TableRow` / `TableCell` interface as markup tables, so the extractor keeps one code
path. `detect_all_tables` picks the channel: markup when the document has any, because a real `<tr>`
states the author's intent while geometry only infers it, and layout otherwise.

`TableRow` gained one optional field rather than a parallel type. A geometric row's `xpath`
addresses the page container — **a real, resolvable XPath, never a synthetic identifier** — and its
`vertical` carries the coordinate it was clustered on. Consumers that read only `cells` cannot tell
the two apart.

Measured across the nineteen `strong` filings, counting rows that carry both a Scope label and a
number. **The first version of this table said 17 of 19 and was inflated**, because roughly half the
newly visible rows came from pages whose geometry cannot be trusted — see the admission gate below.
The corrected figures:

| | Filings with at least one usable such row |
|---|---|
| Markup only, as before | **7 of 19** |
| With the layout fallback, before the geometry gate | 17 of 19 |
| **With the layout fallback, unreliable pages refused** | **16 of 19** |

Per filing, rows before and after the gate: Incap 29 → 29, Bunker Holding 28 → 28, Petrol 47 → 13,
What's Cooking 36 → 16, SIT 13 → 4, KN Energies 12 → 1, SKAGI 7 → 4, Holland Colours 4 → 2,
SA Floridienne 3 → 3, Vilkyškių 7 → 0. Two filings remain at zero in both channels — Glaston, which
nonetheless yields facts from prose, and Tatry.

So the honest gain is smaller than it first looked, and concentrated: Incap and Bunker Holding are
fully readable, Petrol and What's Cooking partly, and the rest contribute little. That is the
correct outcome, not a disappointing one — the alternative was counting rows that are nonsense.

**Extraction output is unchanged: still 75 facts from 12 documents (107 from 15 at today's count, see the banner atop this file), all grounding checks passing.**
That is the point. This step made the input visible; it did not touch what the rules do with it.

## Two defects found by adversarial review of steps 1 and 2

Both were **silent**: no exception, no failing test, plausible output.

**The CSS cascade was resolved by attribute order, not definition order.** Converters emit
`class="t m0 x1 h2 y1 ff1 fs0"` where the leading utility class `.t` sets `font-size: 1px` and the
trailing `.fs0` sets the real size. Taking the first class that mentioned a property collapsed
`font_size` to `1.0` for **every** positioned block in two filings — 2,333 and 1,476 blocks, one
distinct value between them. The docstring had even rationalised it as "not the CSS rule but stable
and adequate". It was not adequate; it destroyed the field. `parse_stylesheet` now records a
definition ordinal per property and `resolve` lets the later rule win, which fixes every property at
once rather than special-casing font size. After the fix: Bunker Holding 29 distinct sizes, Petrol
24, Incap 15 — and the typography signal, which one prototype could not evaluate because it was
measuring a constant, becomes available.

**Line clustering depended on traversal order.** Each block was assigned to the first existing key
within tolerance as the document was walked, so whether two coordinates 3.5px apart shared a line
depended on which block was seen first. Clustering now sorts the distinct coordinates and grows
groups with a hard width cap, making the result a property of the page. Verified: document order and
reversed order now agree, and a run at 100.0 / 103.5 / 107.0 stays two lines rather than chaining
into one 7px-tall row.

The review that found these described the second as "chaining". It is not — the original produced
two rows there, not one. The real defect was order dependence, which is worse because it is not
reproducible. Recorded accurately rather than as received.

Both are pinned by named regression tests.

## A third defect, and the reason the coverage figure was inflated

`page_key` takes two nesting levels. A table wrapped in a *further* nested positioned container is
measured from that container's origin instead of the page's, so its rows land in a band near zero
while the page body runs in the hundreds or thousands. Clustering then mixes two coordinate systems,
and the damage is silent: the rows look entirely reasonable and splice unrelated content.

Verified by page, with the tell being a vertical range that starts at 1–3 px:

| Filing | Pages refused |
|---|---|
| Petrol | 14 of 23 |
| KN Energies | 13 of 15 |
| SIT | 14 of 26 |
| Vilkyškių | 10 of 11 |
| What's Cooking | 22 of 47 |
| Bunker Holding | 1 of 27 |

`geometry_is_reliable` refuses such a page rather than repairing it, on two tells: two or more cells
of one clustered row sharing an identical `left`, or the coordinates splitting into two bands with
the lower one at the origin **and holding at least two rows**. That last condition was forced by a
test: a lone element at `bottom: 3px` is a page footer and must be left alone.

`detect_layout_tables` still returns refused pages, flagged, so a diagnostic can count what was
dropped; `detect_all_tables` filters them out so the extraction path never sees them. **This turns
four filings that produced plausible nonsense into loud, countable abstention.**

## Header identification, and why it returns a stack

> **Round 4: this whole section describes `_candidate_header_stack`, not the published path.** Every
> number below - the 26-table measurement, the 280/136/72/64 markup-table breakdown, "258 reliable
> layout pages, 0 headers returned" - was true of `find_headers` when written. As of round 4,
> `find_headers` (and `find_header`) abstain unconditionally on every table, markup or layout alike;
> the machinery measured here survives only as `_candidate_header_stack`, unpublished. See item 4,
> round 4, below for why and for the corrected, climate-region-scoped numbers.

`esrsdata.extract.headers` finds the rows that name a table's columns. The classification is about
*shape*, not vocabulary — a data row is one whose cells end in numbers — which is what lets the
same rules work across fourteen report languages without a lexicon each.

**It returns a stack, not a row, and measurement is what forced that.** A single-row version was
scored against the `<th>` rows authors declare, over the 26 corpus tables that have both a `<th>`
and a real body. It agreed 21 times. Reading the disagreements showed they were not errors:

```
SOITEC  <th>  : Donnée de référence | Données | Variation | Jalons et cibles
        found : 2020 | 2025 | 2024 | 2023 | N / N-1 | 2026 | 2030
```

Both rows are headers, at different levels. The grouping row says which columns are results and
which are targets; the year row says *which* year. Keep either alone and the figure is still
ambiguous, so the ambiguity the module exists to remove would survive. Returning the stack lifted
agreement on that subset from 21 to 22 of 26, and took SOITEC from 3/5 to 5/5.

### The honest operational numbers, which are worse than that

"22 of 26" was measured only on tables that carry an author-declared `<th>` — the well-formed
subset. Across every markup table in the corpus regions:

| | |
|---|---|
| Markup tables | 280 |
| with at least one data row | 136 |
| a header stack was found | **72 (53%)** |
| **abstained** | **64 (47%)** |
| of those with an author `<th>`, the `<th>` row is in the stack | 24 of 28 (86%) |

So: when it answers on a well-formed table it is right 86% of the time, and it declines to answer
on nearly half of all tables with a body. Abstention is the safe direction and the project's posture
prefers it, but the figure belongs next to the agreement rate rather than behind it.

Row classification over markup tables runs 37% header, 37% data, 26% prose. A third of rows reading
as "header" is implausibly high and reflects a permissive fallback: any short non-prose row that is
not data becomes a header candidate. It is bounded by the fact that only rows *above the first data
row* are ever considered, but it is a known looseness rather than a designed one.

### One defect the tests caught

`"Scope 1"` ends in a digit. Counting that as a value made a header row reading
`| Scope 1 | Scope 2 | Scope 3 |` profile as *data*, which would have put the header search below
the header. A small bare integer following a word in the same cell is now part of the label: real
figures carry separators, decimals, signs or units, or stand alone in their cell.

### The two failure modes that remain, characterised not fixed

**Letter ratings.** A table whose values are `A`, `A-`, `B` profiles as headers throughout, because
the classifier keys on numeric shape. Harmless in practice — such a table holds no numeric figure to
extract — but it is a real limit and it is pinned by a test.

**Long descriptive headers.** A header of more than twelve caption words reads as prose and is
rejected. ALSTOM has one. The alternative, raising the cap, absorbs genuine data rows into the
header, which the review measured as happening in 38 of 50 markup tables. The cap stays.

### Layout tables are refused outright, and this was nearly a silent disaster

Header identification is validated on **markup** tables only. A layout table is a whole *page*, so
"the row above the first data row" means nothing there — and the module did not know that. Measured
before the guard existed:

| Filing | Reliable pages | Pages given a "header" | What the stack looked like |
|---|---|---|---|
| Bunker Holding | 26 | 0 | — |
| Incap | 18 | 7 | `CCM 7.5 13,302 6,2 % EL N/EL // buildings // T` |
| What's Cooking | 25 | **22** | `Fuel/energy // products // related` |

Those are wrapped label fragments, not headers, and on What's Cooking it produced them for 22 pages
out of 25 — confidently. Attaching one to a real value would have published a figure under a made-up
column name, which is precisely the failure the whole module exists to prevent.

`Table` now carries `segmented`, false for layout tables, and `find_headers` returns nothing for an
unsegmented table. **Measured after: 258 reliable layout pages, 0 headers returned.** The guard is
structural rather than advisory, and it lifts by itself when band splitting turns pages into tables.

Nothing is wired into the extractor yet. This is a component with a measured agreement rate and a
measured abstention rate, and the smoke run is still 75 facts from 12 documents with grounding
75/75 (107 from 15 at today's count, see the banner atop this file).

## What to build next, in order

1. ~~Carry layout into the document model.~~ **Done.** `documents/layout.py`, 20 tests.
2. ~~Cluster into visual rows behind the existing interface.~~ **Done.** `detect_layout_tables` and
   `detect_all_tables` in `extract/tables.py`, 11 tests. Row visibility 7/19 → 17/19.
3. ~~Follow `ix:continuation` chains.~~ **Dropped, with evidence.** Zero numeric facts are continued
   anywhere in the corpus; see the measurement above.
4. ~~Segment layout rows into tables and identify their headers.~~ **Segmentation done, then
   fix-rounded.** Round 1 (12 tests, not the 13 its own commit and this file both originally
   miscounted) shipped `segment_layout_table`, wired into `detect_all_tables`. Adversarial review
   rejected it: it over-detected (Bunker Holding's running page header alone produced 25 of 36
   climate-region "tables"; Petrol produced 4, none real), it over-claimed headers (a segmented
   layout band could still hand `find_headers` a stack of wrapped-line fragments - the exact
   `Fuel/energy // products // related` disaster this file already named as the reason
   unsegmented tables are refused, see above), `_grow_upward` could climb unboundedly through
   header rows, and none of its 12 tests loaded a real document. See the round-1 review for the
   full list.

   **Round 2, fix-rounded, 14 new tests loading real filings (`tests/test_extract_tables_
   corpus.py`).** Three changes, each corpus-measured:
   - `page_furniture` computes, per document, which row signatures (page numbers made
     transparent) recur on at least 3 pages' first or last row, and `segment_layout_table` and
     `detect_all_tables` exclude them before banding. This alone took Bunker Holding from 25
     false one-row tables to 0, and Petrol's footer from seeding a false data row on What's
     Cooking's Capex page to being excluded outright.
   - A bare one-, two- or three-digit number (a footnote mark or a page number in every
     instance found) no longer corroborates another bare number into a false table on its own -
     see `_is_isolated_number_row`. This is what actually stops Petrol's div[239] false table
     (two footnote marks, "112" and "113"); the row-gap threshold alone never did, and the
     comment that used to claim otherwise was wrong.
   - `_grow_upward` is bounded (`_MAX_GROW_ROWS = 6`), so a distant multi-cell row - such as a
     running header at the top of a page - can no longer rescue a band through
     `_MIN_BAND_WIDE_CELLS` from arbitrarily far away.

   `find_headers` gained one guard of its own: a candidate stack built entirely of single-cell
   layout rows - the wrapped-fragment shape - is refused rather than returned. Measured on a
   12-filing subset (climate region, geometry-reliable pages): before this round, 78 segments and
   34 non-empty header stacks; after, 45 segments and 13, and the named `Fuel/energy // products //
   related` page now segments to nothing at all (its only "data" row was its own running footer).
   **Round 4 correction:** that "12" was never the whole corpus and did not grow into "16" between
   rounds - the corpus had already been 25 blobs, 16 markup-free filings, since 2026-07-28, before
   this round was written. Round 2's "12" silently excluded A/S United Shipping & Trading Company,
   TERME Čatež, Ion Beam Applications and Ölgerðin Egill Skallagríms without saying so; it is a
   named, frozen subset (kept as the scope for `_MAX_BAND_GAP_ROWS`'s own comment in `tables.py`,
   for continuity with these numbers), not a fact about the corpus's size at the time. See round 4
   below for the corrected history and the separate scope bug this hid.
   Rule widening is still unaffected: nothing in `extract/rules.py` reads `detect_all_tables` yet,
   so none of this can move the smoke run's fact count - measured unchanged, 107 facts from 15
   documents, grounding 107/107.
   (The "75 facts" figure atop this file was its own, pre-existing staleness; the banner there now
   carries the 107/15 figure, corrected 2026-09-03.)

   **Round 3, fix-rounded again.** Adversarial review of round 2 found the header guard was
   backwards: it refused a stack only when *every* row was a wrapped fragment, so a single real
   row laundered any number of fragments through, and it had no defence at all against a data row
   or a split caption being classified `"header"` in the first place. It also found
   `_MIN_BAND_WIDE_CELLS`'s corroboration counted the anchor row and prose sentences toward its
   own width, not just real header/data neighbours - rescuing two bands that were not tables.

   - `find_headers` now returns a stack only when *every* row in it clears three checks:
     `classify_row` already called it `"header"`, `_is_wrapped_fragment` says no, and a new
     `_is_data_shaped` says no - half or more of the row's cells end in a real value, or any one
     cell ends in a run of two or more values back to back (see `headers.py` for both functions
     and the false headers they were measured against: Incap's `div[1]/div[69]` mid-sentence
     fragment, both of What's Cooking's `div[58]`/`div[59]` split-caption cases, Bunker Holding's
     `div[41]` percentage row, SA Floridienne's `div[104]` trailing-figure rows - though Incap's
     fragment is gone for a different reason, see `headers.py`'s own docstring: the corroboration
     fix below drops its whole band, so this guard is never even called on it). Measured on the
     current 16 markup-free filings (climate region, geometry-reliable pages - **round 4 finds
     this scope claim false for 2 of the 16, see round 4 below**): 41 stacks before
     this guard, 9 after. Reading all 9 survivors by hand: 2 correctly name their table's columns
     (What's Cooking's EU-taxonomy unit row, SA Floridienne's `div[103]` GHG-emissions unit/year
     pair) - **round 4 finds this "2" false too, 1 not 2 (What's Cooking's is a units row, not a
     names row), see round 4 below**; the other 7 do not. Six are on A/S United Shipping & Trading Company's
     financial-statement pages - that filing's PDF prints a running section-tab sidebar down every
     page ("BOARDS", "GENERAL INFORMATION", ...) too irregularly for `page_furniture`'s
     page-edge-only scope to catch, plus font-decoding artifacts (private-use-area glyphs) that
     read as ordinary words to every shape check here. The seventh is a different failure: SA
     Floridienne's `div[98]`, a French sentence wrapped across three cells that is neither
     single-cell nor numeric-tailed, so it passes both shape checks while still being prose.
     Neither failure mode is what this guard was built to catch, and neither is fixed by it - a
     known, stated limitation, not a silent one.
   - `segment_layout_table`'s `_MIN_BAND_WIDE_CELLS` comparison now excludes the anchor row
     (`cluster[0]`, the row that seeded the band) and any sentence-shaped `"prose"` row - not a
     genuine wide header merely long enough to misclassify, see the comment at that comparison -
     from the width it measures. This closes the two false tables the review named: Bunker
     Holding's `div[1]/div[39]` band (survived on `max_cells=3` read off its own one-row anchor,
     "2026/27 | 0.9% | Waste", paired with an unrelated spill-response sentence as its "header")
     and Incap's `div[1]/div[66]` band (survived on `max_cells=3` read off the prose sentence
     fragment above it, "and 2) | achieve them | and 2 emissions and") - both now correctly
     segment to nothing. Corpus-wide (16 markup-free filings, same scope as above **- round 4
     correction: 72 of these 108 segments are not climate-region scoped at all, see below**): 120
     segments before this fix, 108 after - 12 fewer, not just the two named. Reading all 12 by hand rather
     than assuming the rest are false too: six are that same shape - a one- or two-cell data row
     bridged to an unrelated prose sentence with no real connection between them - counting the
     two named cases (Bunker Holding's `div[39]` band and both of Incap's `div[66]` bands) plus
     one more on A/S United Shipping & Trading Company's `div[10]` ("10 | Shipping &") and one
     each on What's Cooking's `div[65]` and `div[80]`; four are
     real table rows that lost their only rescue and are now correctly abstained from rather than
     published under a made-up pairing - Bunker Holding's other `div[35]` policy-table row ("Group
     Fleet Policy | Sets out the requirements ... | Executive Management | 1 | 4"), TERME Čatež's
     `div[35]` cash-flow adjustments row (both its own rows carry real amounts), Incap's `div[67]`
     "Reduction of | Value chain 33,835 | 26% increase" row, and Incap's `div[69]` "Gross
     location-based Scope 2 greenhouse gas emissions 7,037* 5,108 -27%" row (its own preceding
     "header" is boilerplate naming the gases a GHG inventory covers, not a caption for this
     figure - the row itself matches the format of the real Scope 2 rows a few bands over); the
     remaining two are genuinely ambiguous on inspection (Incap's other `div[67]` row and A/S
     United Shipping & Trading Company's other `div[10]` row, "6.9 | 2.9", both chart-legend-
     shaped fragments this file cannot call either way with confidence). 125 of 843 data rows
     landed in no segment before this fix, 137 after -
     twelve more, matching the twelve segments lost. Dropping a real row is a real, measured cost
     of a tighter corroboration test, the same trade-off already named for `_MAX_BAND_GAP_ROWS`'s
     own comment - not a cost this fix pretends away, and not one that changes which two false
     tables it was built to close.

   Rule widening is still unaffected by round 3, for the same reason as round 2: nothing in
   `extract/rules.py` reads `detect_all_tables`, so the smoke run's fact count cannot move -
   measured unchanged, 107 facts from 15 documents, grounding 107/107. Full suite, ruff and mypy
   status for this round are recorded in STATUS.md.

   **Two cases re-scoped rather than recovered**, both corpus-anchored in
   `tests/test_extract_tables_corpus.py` so a future fix changes a test deliberately instead of
   surprising one:
   - *Bunker Holding, `/html/body/div[1]/div[20]`* - a real "ESG Target Overview" table. Once its
     running header is excluded as furniture, the page has exactly one row `classify_row` calls
     "data" ("Other Annually | % of tonnage vetted 81.4%"), with no second data row and no wide
     row within `_MAX_GROW_ROWS` to corroborate it. The other candidate rows on the page - "By
     2030 Reduce own carbon intensity by 2% ... 30%" and similar - end in a real trailing `%`
     value each, but `classify_row`'s "data" path needs two such values, or a caption six words
     or shorter, before one is enough; a single value on an otherwise many-worded row falls
     through to the twelve-word caption cap and reads as `"prose"` instead - the same known
     limitation named in the Header identification section above. Recovering this table needs
     that classification gap closed, not a constant re-tuned here.
   - *SA Floridienne, `/html/body/div[1]/div[97]`* - a real double-materiality impacts/risks/
     opportunities matrix, six visual columns, entirely qualitative: every cell is descriptive
     French prose, so `classify_row` finds no "data" row anywhere on the page. Segmentation is
     anchored on numeric shape by this item's original design - measured, before round 1 was
     written, to be the one signal trustworthy on raw layout rows; cell count and the
     header/prose split both misfire constantly on ordinary prose - so a table with no numeric
     row has no anchor to grow a band from at all. A fix needs a second anchor signal - a wide,
     multi-column row shape, say - which is new design work, not something round 2's constants
     can reach.

   Dropping real data rows is a real, measured cost, not a "safe" one - see the honest
   corpus-wide count next to `_MAX_BAND_GAP_ROWS` in `tables.py`.

   **Round 4: `find_headers` abstains entirely, a scope bug is fixed, and two false claims are
   corrected.** Adversarial review of round 3 rejected it, not for a new mechanical defect but for
   the claim that publishing 2 of the 9 surviving stacks was defensible. It was not, for three
   reasons, in order of severity.

   *The scoping was wrong, and it hid most of the corpus's contamination.*
   `find_climate_region` returns `None` on A/S United Shipping & Trading Company and TERME Čatež -
   two of the 16 markup-free filings - and `detect_layout_tables(document, None)` responds by
   scanning `document.blocks`, the *whole annual report*, not the climate region the "16
   markup-free filings, climate region" scope claimed everywhere it was cited. That is not a
   rounding error: of round 3's 108 segments and 843 data rows, 72 segments and 557 data rows came
   from those two filings' equity statements, intangibles notes and other climate-irrelevant pages,
   and 6 of round 3's 9 header-stack survivors were on A/S United Shipping & Trading Company alone.
   The honest posture, adopted here: `tests/test_extract_tables_corpus.py`'s `_reliable_pages`
   helper (and any future caller doing the same corpus-wide sweep) now skips a filing outright when
   `find_climate_region` returns `None`, matching what `RulesExtractor.extract` already does in
   production (`selected_region is None` returns `[]` there too - this was never a live bug in the
   extraction path, only in how the corpus was *measured and described*, since nothing in `src/` or
   `scripts/` reads `detect_all_tables` yet). Re-measured on the resulting 14 filings: **36
   segments, 3 non-empty header stacks, 286 data rows, 85 landing in no surviving segment** - not
   108/9/843/137. Every segment and stack count cited above for round 3, and in STATUS.md, predates
   this fix and includes the unscoped whole-report scan; this paragraph is the correction.

   *The corpus's own history was misstated.* Round 2's text (this section, above) said the corpus
   "has since grown to 16 markup-free filings," implying growth between round 2 and round 3. It did
   not grow: `data/documents.parquet` and every blob it points at are dated 2026-07-28, and every
   item-4 commit is 2026-08-21 or later - the corpus was already 25 blobs, 16 markup-free filings,
   before round 1 was written. Round 2's "12" was an undisclosed subset (16 minus A/S United
   Shipping & Trading Company, TERME Čatež, Ion Beam Applications and Ölgerðin Egill Skallagríms),
   not the corpus at an earlier size. Fixed above where the false "grown to 16" sentence stood.

   *The self-assessment over-stated what survived, on top of the scope bug.* Re-reading the 3
   genuine (climate-region-scoped) survivors by hand: only **1**, not round 3's claimed "2 of 9",
   actually names its table's columns - SA Floridienne's `div[103]` GHG-emissions unit/year pair.
   What's Cooking's `div[70]` is a 2-cell *units* row ("EUR'000 % EUR'000 % ...") set against an
   ~18-column table: it gives units, not names, and aligns to no column - the 18-cell row that
   *does* name the columns classifies `"prose"` and is dropped by the same cap named above. Calling
   the units row correct directly contradicts this module's own stated standard (`headers.py`'s
   docstring: "a header stack missing its grouping or its year row is exactly as ambiguous as
   having none"). Separately, STATUS.md's "7 of the 9 [Bunker Holding] segments are real
   reported-figure tables" is also an over-count: 2 of the 9 are `div[35]` policy-overview segments
   STATUS itself calls a "policy-table row" two paragraphs later, and their rows are spliced prose
   ("our environmental footprint while", "They define our commitments, outline", "starting in
   2025.") interleaved with policy metadata, not reported figures. **5** of Bunker Holding's 9
   segments are real reported-figure tables, 2 are policy-overview segments, and 2 are the
   already-conceded SDG icon index (`div[26]`) and materiality legend (`div[29]`).

   Given all three, `find_headers` now abstains unconditionally: it always returns `()`. Even under
   the corrected scope, no shape-only signal measured tells a genuine header from a units row or an
   unrelated wrapped sentence cleanly enough to publish behind - the corpus-wide sample is small (3
   survivors) and one-third correct at best, and the two adversarial fixes tried against the
   original, unscoped contamination (private-use-area glyph rejection, document-wide furniture
   exclusion) each closed some of it while destroying real signal elsewhere (furniture exclusion
   alone would have deleted SA Floridienne's one genuinely correct stack along with 418 real A/S
   United Shipping & Trading Company rows). The candidate-finding heuristic itself - the shape rules
   that decide what *might* be a header - is kept, unpublished, as `_candidate_header_stack` in
   `headers.py`, fully tested and fully documented, because column-aware row reconstruction will
   need it; what round 4 removes is only the leap from finding a candidate to trusting one. See
   `headers.py`'s module docstring and `find_headers`'s own docstring for the code-level statement
   of this, and `tests/test_extract_headers.py` for the abstention-contract tests this now requires.

   Mechanical, same round: `tables.py`'s `_MAX_BAND_GAP_ROWS` comment said 59 data rows land in no
   surviving segment on the (unrelated, still 12-filing) subset scope; round 3's own corroboration
   fix changed that count and the comment was never re-measured. Re-measured and confirmed: 68.
   `_is_wrapped_fragment`'s docstring described the reverted round-2 guard ("is *every* row ...
   this shape?"); the guard - now living in `_candidate_header_stack` - refuses when *any* row is.
   Both fixed at their sites.
5. **Only then point the rules at `detect_all_tables` and widen them**, and not before the gold set
   exists to measure whether widening helps or hurts. Recall is limited by what the extractor can
   see, not by how it decides. Loosening the rules before fixing the input would trade correct
   abstentions for wrong values, which is the one failure this project cannot afford.

## What this does not change

The facts already extracted - 75 when this was written, 107 today - are all byte-anchored and hash-verified. The conservatism that
produced them is a feature: on this corpus the extractor's silence has so far been right wherever
it could be checked. Nothing here suggests loosening it — only that it is being starved of input
on more than half the corpus.

Accuracy remains unmeasured and stays that way until the FY2024/25 gold set is hand-labelled and
independently reviewed.
