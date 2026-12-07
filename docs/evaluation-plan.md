# Evaluation decision and workflow

Verified against the live primary artifacts on 2026-07-28.


> **Superseded 2026-08-07.** These figures predate the encoding fix in `documents.xhtml`. Undeclared XHTML was being read as ISO-8859-1 rather than the XML default of UTF-8, corrupting 730 of the 14,050 blocks in the ten gold-set climate regions - 699 of Floridienne's 1,225 alone. With accented text parsing correctly the same run yielded **87 facts from 14 documents, grounding 87/87**, and 25/25 hashes still verify; the 2026-08-08 climate-region fix took it to **107 facts from 15 documents, grounding 107/107**, the current figure (re-measured 2026-09-03), with 15 basis-specific Scope 2 candidates and 4 of unknown basis where the 2026-07-28 run had 8 and 0. The reasoning below is unaffected; only the counts move, and they move up.


## Decision

Use two evaluation tracks and do not combine their scores.

1. Use the corporate-sustainability-tracker manual annotations only for parser
   mechanics: reported-string preservation, numeric magnitude, and unit
   normalisation. These reports predate CSRD, the OSF node has no licence, and
   the two annotators disagree on material parts of the Scope subset. No result
   from this track is an ESRS-era extractor accuracy number.
2. Build the real pilot from 8-10 independently human-labelled FY2024/25
   filings whose local triage is `strong`. Score Scope 1, Scope 2
   location-based, Scope 2 market-based, Scope 3 total, and total energy. A
   model must not generate the labels. The 8-10 filing set is an engineering
   pilot, not a publishable benchmark; expand it to at least 25 filings across
   the planned country and language strata before making an external accuracy
   claim.

GIST is not used. Its CC BY-NC-ND 1.0 terms and password-protected archive do
not support the open, reusable evaluation contract this project needs.

## Primary-source inspection

The source node is
[OSF q2jpv](https://osf.io/q2jpv/), with metadata at the
[OSF API node endpoint](https://api.osf.io/v2/nodes/q2jpv/). The API returned
`node_license: null` on 2026-07-28. Public download access is not permission to
redistribute. The MIT licence in the companion GitHub repository covers its
code and must not be represented as a licence for the OSF data.

Pinned artifacts:

| Artifact | OSF file | Rows x columns | Bytes | SHA-256 |
|---|---|---:|---:|---|
| `manual_validation_set.csv` | [file page](https://osf.io/q2jpv/files/osfstorage/68766de8a6cfface415a9acb), [download](https://osf.io/download/fnyw8/) | 210 x 10 | 58,282 | `be06934a2718d1979d536acfe6466038c48ecd59890a85de93dea3f2b6691099` |
| `manual_validation_set_annotator2.csv` | [file page](https://osf.io/q2jpv/files/osfstorage/68766deac2c0258f75d32eeb), [download](https://osf.io/download/y967m/) | 210 x 10 | 37,463 | `d03e3670fe2d996822c81434ccacbbe65090b9e9624e9e5c2a37655a47771877` |
| `companies.csv` | [file page](https://osf.io/q2jpv/files/osfstorage/687de1e419f866318202c1e8), [download](https://osf.io/download/mpts4/) | 6,000 x 6 | 568,219 | `39959171586f001b59c1009537149f5bfb90aed109925b82f2f81381c731d383` |

The main file has the documented ten columns:
`data_point_id`, `company_year`, `data_point_description`,
`corporate_reports`, `search_keywords`, `value`, `unit`,
`value_reported`, `unit_reported`, and `comment`. The second-annotator file
also has ten columns, but its final header is empty rather than `comment`.
`companies.csv` has `firm`, `isin`, `name`, `country`,
`primary_sics_sector`, and `year`.

Both annotator files have the same 210 unique
`(data_point_id, company_year)` keys. Splitting `company_year` at its last
underscore produces a canonical UUID and four-digit year. `companies.csv` is
unique on `(firm, year)`, and all 210 rows from each annotator join
many-to-one with zero unmatched rows. The annotations cover ten distinct
company-years from 2015, 2016, 2018, 2019, 2021, 2022, and 2023.

A case-insensitive `Scope [123]` match selects 40 rows from each annotator:

- 10 Gross Scope 1 rows;
- 10 Gross market-based Scope 2 rows;
- 10 Gross Scope 3 total rows;
- 10 Scope 3 Category 6 business-travel rows.

There is no location-based Scope 2 item in this subset. In the main file, 36
of the 40 rows have a complete normalised value/unit pair and 18 have a
complete reported value/unit pair. In the second-annotator file the counts are
29 and 29. The annotators agree on presence for 31 of 40 rows. Both provide a
complete normalised pair on 28 rows, and only 23 of those pairs are exact
string-and-unit matches. These disagreements are another reason not to call
the material a gold set.

The companion repository's
[README](https://github.com/forsterkerstin/corporate-sustainability-tracker)
calls `manual_validation_set.csv` the primary manual validation file and the
other file the consistency check. The mechanics scorer follows that upstream
designation; it does not imply that the primary file was adjudicated.

## Reproduce the mechanics inspection

Run:

```text
python scripts/prepare_evaluation_data.py \
  --output data/evaluation/osf-summary.json
```

The script downloads only missing files, pins their sizes and SHA-256 hashes,
validates the schemas, checks the annotator key sets, validates every UUID-year
join, and emits aggregates only. Re-run without network access using:

```text
python scripts/prepare_evaluation_data.py --offline
```

All originals stay in `data/evaluation/osf-q2jpv/`. The repository's anchored
`/data/` ignore rule keeps them out of version control. Do not copy a subset of
their rows into tests or published examples while the node has no licence.

To score parser output, provide:

```text
data_point_id,company_year,value,unit,value_reported,unit_reported
```

Then run:

```text
python scripts/evaluate_mechanics.py data/evaluation/mechanics_predictions.csv
```

The scorer evaluates the 36 complete primary normalised pairs and separately
the 18 complete reported pairs. Missing upstream labels remain unscored. Its
JSON output is explicitly classified as parser mechanics, not extractor
accuracy.

### Local mechanics result (2026-07-28)

The repository's locale and unit normalisers were run only on the 18 Scope rows
that contain both a reported value and a reported unit. They reproduced 18 of
18 normalised value/unit pairs and preserved 18 of 18 reported pairs. This is
50% coverage of the 36 rows with an upstream normalised pair because the other
18 do not publish the reported representation from which this parser starts;
it is not evidence of a 50% parser error rate. The matched-row mechanics score
is 100%, but it remains a pre-CSRD, non-licensed, non-extractor test and must
not be reported as model or extractor accuracy. The generated prediction and
score files remain below gitignored `data/evaluation/`.

## Reproduce the rules grounding smoke

The deterministic backend has a separate, fully offline grounding workflow:

```text
python scripts/run_rules_smoke.py
python scripts/bridge_rules_predictions.py \
  data/evaluation/rules_smoke.parquet \
  data/documents.parquet \
  data/evaluation/rules_predictions.csv \
  --summary data/evaluation/rules_prediction_bridge_summary.json
```

The runner reconstructs the 25 cached `Document` values, pins the input-table
hashes and extraction timestamp, verifies each downloaded source hash and exact
report-member hash, then verifies every value, snippet, XPath and character
offset against the local parsed bytes. It exits non-zero if any grounding or
hash check fails. Its JSON labels itself an unlabelled grounding and coverage
smoke test and sets accuracy `measured=false`, with precision and recall null.

The 2026-07-28 run produced 75 candidates from 12 documents, with zero failures
and 75/75 grounded facts (superseded, see the banner atop this file). It produced
eight basis-specific Scope 2 candidates and zero unknown-basis candidates. The conservative bridge emitted 12
unambiguous current-period rows; it abstained on four keys containing nine
competing rows, excluded 19 comparative rows without a current `period_end`,
and excluded 35 facts whose concepts do not exactly match the five-item gold
contract. These are coverage and abstention counts, not accuracy measurements.

## Prepare the human gold pilot

Run:

```text
python scripts/prepare_gold_set.py --size 10
```

The command joins `data/sections.parquet`, `data/documents.parquet`, and
`data/sample.parquet`; admits only verified FY2024/25 `strong` filings; and
selects deterministically in country round-robin order. It writes 50 blank
concept rows to `data/evaluation/fy2024_2025_gold_working.csv`. A size from
8 through 10 is accepted. No extraction output is consulted.

The 10-filing worksheet was generated and validated on 2026-07-28: 50 rows,
all deliberately unlabelled, structurally valid with `complete=false`.

## Status of the shipped worksheet, and what it does not license

**Annotation is complete as of 2026-08-08 — 50 of 50 rows, ten filings.**
`evaluate_gold --validate-only --documents` reports `complete: true`,
`valid: true` and `provenance_verified_against_local_bytes: true`: every XPath
resolves in the cached report bytes and every snippet is present at it.

**It has no independent review, and that is deliberate.** All 50 rows carry
`review_status: single`. `evaluate_gold` scores them by default and reports the
review-status counts; with `--require-independent-review`,
`require_independent_review` refuses to score them.
One person labelled the whole set; no second reader has checked any part of it.
Anyone computing precision or recall against this worksheet is measuring an
extractor against a single annotator's unreviewed judgement, and should say so.

Three further limitations belong with any number derived from it:

- **19 of the 50 rows sit outside table markup**, in filings whose converters
  emit no `<table>` element. For those the audit cannot check the column, the
  row label or the arithmetic. Counting the rest, **31 of the 49 present rows
  had their reporting-year column verified by a human only.** This is the shape
  of the corpus, not a defect in the set.
- **`audit_gold` exits 1 on three rows by design.** One is an absence whose
  market-based figure is derivable from the filing but never printed; two are
  rows whose label sits in a spanning header the row check cannot see through.
  Each carries an annotator's note. A clean audit run is not the expected state.
- **The verbatim content is bounded by construction.** Snippets total 729
  characters across 49 rows, median 9, longest 55, against a 500-character
  per-snippet limit enforced on every write. The worksheet quotes; it does not
  redistribute source reports, and no source report or filing package is
  included here.

Human annotation is therefore done; **independent review remains required before
any precision or recall is computed**, and relaxing that requirement is a
deliberate act that must be recorded alongside whatever numbers it produces.

The committed
`tests/gold/fy2024_2025.template.csv` is header-only. It is a schema contract,
not a labelled fixture. Once humans have completed and reviewed a set, a
separate rights review should decide whether its annotations can be committed.
Source documents must never be committed.

For every filing, annotate all five concept rows. Use `present` or `absent`;
do not turn an unresolved judgement into an absence. Resolve it or keep the
working sheet incomplete. For `present`:

- select the current reporting-period fact, not a comparative;
- store `value` as an ungrouped decimal;
- use canonical `tCO2e` for Scope facts and `MWh` for total energy;
- preserve the exact displayed strings in `value_reported` and
  `unit_reported`;
- record an absolute XPath and a verbatim snippet that contains
  `value_reported`;
- retain `source_sha256` for the downloaded package and `report_sha256` for
  the exact report member bytes.

Set `review_status` to `single`, `reviewed`, or `adjudicated`. A reviewed or
adjudicated row requires a different named reviewer. Validation permits
`single` while work is in progress. By default the scorer computes precision
and recall over single-reader labels; with `--require-independent-review` it
refuses until every row is independently `reviewed` or `adjudicated`. Any
accuracy report must disclose the review-status counts.

Validate a blank or partially filled working sheet:

```text
python scripts/evaluate_gold.py \
  data/evaluation/fy2024_2025_gold_working.csv \
  --validate-only --allow-incomplete
```

Validate completed labels and verify each report hash, XPath, and snippet
against the local bytes:

```text
python scripts/evaluate_gold.py tests/gold/fy2024_2025.csv \
  --validate-only --documents data/documents.parquet
```

Prediction files have:

```text
filing_id,concept_key,period_end,value,unit,value_reported,unit_reported,report_sha256,xpath,snippet
```

Score them with:

```text
python scripts/evaluate_gold.py tests/gold/fy2024_2025.csv \
  data/evaluation/predictions.csv \
  --documents data/documents.parquet
```

The scorer reports presence precision/recall separately from exact-fact
precision/recall. A wrong value, unit, or period is both a false positive and a
false negative in the exact-fact score. Predictions on a gold-labelled
`absent` row are false positives. Predictions for filings outside the pilot
are excluded and counted. Provenance is reported as verified only when
`--documents` is supplied and every declared hash, XPath, and snippet resolves
against the local report bytes.
