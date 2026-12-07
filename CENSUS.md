# No filing in the archived filings.xbrl.org CSRD window reports a fact, dimension or unit in an ESRS namespace

## An exhaustive census of 5,087 filings

**Snapshot and observation date: 2026-07-28.** The archived scan attempted 25,308 filings
across 28 countries and retrieved 25,247 xBRL-JSON renditions. None reports a fact, dimension
or unit in an EFRAG, ESRS or VSME namespace. The CSRD-window audit is exhaustive within the
archived filings.xbrl.org snapshot: 5,073 JSON renditions plus all 14 filings that expose only
a report package, 5,087 filings in total, with zero target-taxonomy hits. Every headline census
number in this opening summary and the Results section is re-derived from the evidence shipped
with this document.

## Why this is worth measuring

The CSRD requires companies to publish a sustainability statement, and Article 29d of Directive
2013/34/EU provides for it to be marked up in a machine-readable taxonomy. The obligation is
suspended until the Commission adopts the marking-up rules by delegated regulation: undertakings
*"shall not be required to mark up their sustainability reporting"* until then. ESMA's
consultation on the enabling technical standard closed on 2025-03-31 and no final report has
been published. Directive (EU) 2026/470 left the suspension intact.

That is what the law says. This review found no prior evidence establishing what filers actually
did — whether any of them tagged voluntarily, and whether an analyst could build on tagged data
today.
Planning documents in this area routinely assume a tagged corpus exists. The audited European
filing infrastructure does not expose one, and the gap between "not mandatory" and "not found
in this infrastructure" is worth closing with evidence rather than inference.

## Method

filings.xbrl.org is a pan-European mirror of ESEF and national filings with a public JSON:API
and no authentication. The archived snapshot included with this release contains 25,640 distinct
filings: 25,365 expose an xBRL-JSON URL and 275 do not. The archived run selected 25,308 of the
JSON rows. The 57 JSON
URLs added outside that historical selection are all pre-2024 and therefore outside the
CSRD-window stratum.

For each filing the scan retrieved the **xBRL-JSON representation** the platform publishes and
read `documentInfo.namespaces` — 160,146 namespace entries in total, a median of 6 per filing.
Detection matched the substrings `efrag`, `esrs` and `vsme` against every namespace URI, which is
a deliberately wide net: every ESRS taxonomy URI contains "esrs".

**What that field actually is, stated precisely.** `documentInfo.namespaces` is not the filer's
list of declared prefixes. It is a prefix map the platform's processor builds from the QNames it
emits — the namespaces of the facts, dimensions and units actually reported. Two consequences,
both of which cut in favour of the instrument:

* The defensible claim is therefore narrower than "nothing declares ESRS". It is **"no filing
  reports a single XBRL fact, dimension or unit in an EFRAG, ESRS or VSME namespace"** — which is
  the claim that matters, since a declared-but-unused namespace tags nothing.
* The obvious objection is that conversion might drop a taxonomy it does not stock. Two controls
  address that risk. Arelle 2.43.0 converted a synthetic fact from an unbundled custom taxonomy
  and preserved both `ctrl:SyntheticMetric` and its namespace in xBRL-JSON. Separately, a live,
  hash-pinned filing contains 23 facts in the filer's extension namespace and the service JSON
  exposes the same namespace. These controls materially reduce, but do not eliminate, the risk
  that the operator's exact Arelle version, plugins or options behave differently. Confirmation
  from the operator is pending and the claim is scoped accordingly.

`documentInfo.taxonomy` was also read, but it carries only top-level `schemaRef`s — 25,301
filings list exactly one — so an entry point imported indirectly would be invisible there. That
half of the detector does no real work and the negative does not rest on it.

For the 14 CSRD-window filings without xBRL-JSON, the audit downloaded the hash-pinned package,
verified every registry digest and scanned every decompressed member for known literals plus
namespace-binding and schemaRef patterns. This is a separate whole-package byte instrument, not
an inference from the missing JSON.

An earlier pass over raw byte prefixes had a recall gap, filings placing `ix:header` beyond the
prefix, which is why the published figures come from this pass alone.

The scan ran at 16 requests/second for 1,567 seconds and received **no HTTP 429** and no
throttling of any kind.

## Results

All counts are over distinct filings. The archived output contains 58 duplicate rows; their
operational cause was not established. Counting rows instead inflates every figure here, which an
earlier version of this document did.

| | |
|---|---|
| Distinct filings in the platform snapshot | 25,640 |
| Snapshot rows exposing an xBRL-JSON URL | 25,365 |
| Distinct filings attempted | 25,308 |
| **Distinct filings retrieved and parsed** | **25,247** |
| Attempted but never read | 61 (HTTP 404 on the JSON) |
| JSON URLs outside the archived run | 57 (all pre-2024) |
| Coverage of snapshot rows exposing a JSON URL | **99.53%** (25,247 of 25,365) |
| Coverage of the whole platform | 98.47% (of 25,640) |
| Countries | 28 |
| Distinct entities attempted | 7,093 |
| Distinct entities retrieved | 7,055 |
| Namespace entries examined | 160,146 |
| **Filings reporting a fact in an EFRAG, ESRS or VSME namespace** | **0** |

**All 61 unreadable filings are Ukrainian, and none falls in the CSRD window.** The stratum that
matters was retrieved without a single failure.

### The stratum where reported target-namespace QNames would appear in this snapshot

| | |
|---|---|
| xBRL-JSON filings with `period_end` ≥ 2024-01-01, excluding Ukraine | **5,073** |
| Package-only filings in the same stratum | **14** |
| **Total filings exhaustively audited** | **5,087** |
| JSON namespace hits | **0** |
| Whole-package taxonomy-marker hits | **0** |

This stratum was checked exhaustively, not sampled.

## The detector was validated, not assumed

A scan that finds nothing is worthless without evidence that it *can* find something. The
controls are reported per pass, because the two passes use different detectors and conflating
them would overstate the evidence.

**Pass 2 — the detector behind every number above.** It reads `documentInfo.namespaces` and
`documentInfo.taxonomy` from the xBRL-JSON, joins the URIs, and matches the substrings `efrag`,
`esrs` and `vsme` — a deliberately wide net, since every ESRS taxonomy URI contains "esrs".

| Control | Result |
|---|---|
| **Synthetic positive** — xBRL-JSON binding an ESRS namespace and schemaRef | **Fires**: `efrag_hit=1`, `esrs_hit=1` |
| **Negative** — a real ESEF filing, live | Clean; parsed 6 namespaces (IFRS, ISO 4217, ISO 17442, an entity extension) |
| **Blind-spot check** — filings where the parser read *no* namespaces | **0 of 25,247**; 3–11 namespaces each, status note `ok` throughout |

The blind-spot check guards against a parser that silently returns nothing, which would produce
exactly this result for entirely the wrong reason. It is weaker than it looks, and the weakness
should be stated: an ESEF instance always carries boilerplate namespaces — `xbrli`, `iso4217`,
ISO 17442, `xbrl.org/2021` — so a floor of three or four is guaranteed and proves little on its
own. What it does establish is that the parse never failed silently. 25,218 of 25,247 filings
carry namespaces beyond that floor, including entity-specific extension namespaces, so the
instrument was reading filer-specific content and not just scaffolding.

**Pass 1 — the earlier byte-prefix read, superseded.** Its controls were EFRAG's own VSME-tagged
statement fetched live (fires: `xbrl.efrag.org` ×15, `vsme` ×202), a synthetic iXBRL root binding
ESRS Set 1 (fires on all six markers), and a plain ESEF report (clean). Pass 1 had a recall gap —
filings placing `ix:header` beyond the byte prefix — which is why Pass 2 exists and why the
published figures come from Pass 2 alone. The 64 loose `vsme` substring matches this pass
surfaced were inspected individually and are all base64-encoded font data.

**Conversion blind-spot controls.** The self-contained Arelle control emits one custom fact in
`https://example.invalid/taxonomy/esrs-unknown-control/2026`; the archived output contains the
namespace and `ctrl:SyntheticMetric`. The live-service control pins package SHA-256
`16577e043961ca362d6ff5ac33ddc642d29b5b2ec947369ff2c0f690778c7455`: the source contains
23 facts in `http://www.ovs.it/20260131`, and that URI appears in the service xBRL-JSON.

## What this does not show

**It is scoped to a filing infrastructure, not to the internet.** filings.xbrl.org mirrors ESEF
and national filings. A company that tagged a sustainability statement and published it only on
its own website would not appear here — EFRAG's own tagged specimen, the live positive control
above, is itself not in this index. The claim is that no filing in this archived
filings.xbrl.org snapshot reports a target-taxonomy fact, dimension or unit. That is the claim
relevant to anyone considering this infrastructure as a tagged-data source.

**It measures tagging, not content.** It says nothing about how many filings contain a
sustainability statement in narrative form. That was measured separately, below.

**Three countries are structurally absent** from the source: Germany and Ireland file nothing to
this platform, and the Swedish feed has been stalled since 2025-05-08.

**275 filings publish no xBRL-JSON at all.** Fourteen fall in the CSRD window, and all 14 were
fetched, hash-verified and scanned in full: 273,874,873 compressed bytes and 538,928,532
decompressed bytes, with zero namespace-binding, schemaRef or strong literal hits. The 447 loose
`vsme` substrings were audited separately: 395 are base64-like payload fragments and 52 are
ordinary Swedish-word fragments, not taxonomy evidence.

**The operator-configuration residual remains.** The Arelle and live-extension controls show
that unfamiliar custom namespaces can survive conversion, but they do not prove the exact
operator version and options for every historical conversion. A question for the operator is
prepared but has not yet been sent; until confirmation arrives, that residual risk belongs
beside the result rather than hidden.

## The companion finding: the statements are there, just not machine-readable

A random sample of 200 filings (fixed seed, drawn from the 3,600 FY2024-or-later EEA filings
that ship a report package) was downloaded in full and parsed:

| | |
|---|---|
| Name a GHG Protocol Scope — emissions figures expected | **65.0%** |
| Cite ESRS E1 but never name a Scope | 1.5% |
| No marker at all | 33.5% |

95% Wilson interval on the first row: **58.2% to 71.3%**, implying **2,094 to 2,566 filings**
in that population would carry the Scope-name marker. This is not a hand-verified count of
filings with a numeric disclosure.

Coverage varies sharply by country in ways worth knowing before anyone plans around the average:
Belgium 12/12, the Netherlands 11/11 and France 20/22 are close to universal, while **Denmark is
23/52** — and Denmark is the largest country in this sampling population, 843 of the 3,600.
(In the registry as a whole Denmark ranks third, behind Ukraine and Great Britain, both of which
are outside the CSRD scope this samples.)

The two findings together are the actual result. **The sustainability data likely exists at
scale and is machine-readable in no useful sense.** Roughly 2,300 European filings are estimated
to be marker-positive, not proven to contain a numeric disclosure. Any numbers they do report can
currently be reached by parsing narrative text and tables rather than tagged facts. An ESRS
marking-up obligation has no certain operative date; those untagged reporting years are not
recoverable later.

## A second, incidental finding

The registry's `period_end` attribute disagrees with the period encoded in the filenames it
serves for **124 of 24,600 comparable filings (0.50%)**. The disagreements are strange rather
than systematic: mostly ±1 year, but also single filings off by +2, +4, +7, +9, +10 and one by
**+2,150 years**. Anyone keying on that field should derive the period from the filename
instead. This corroborates an independent measurement of 0.65% made against a different field
(package filenames rather than JSON filenames) on a different extract of the same registry.

## Reproduce it

```bash
uv run python research/census/scan_json.py --output data/census-rerun.csv
uv run python research/census/scan_missing_json.py --output data/missing-json-rerun.csv
uv run --no-dev --extra xbrl python research/census/control_conversion.py --offline \
  --output data/conversion-control-rerun.json
uv run --no-dev --extra xbrl python scripts/verify_census.py
uv run python research/census/control_test.py  # superseded Pass-1 controls
```

`verify_census.py` recomputes the headline figures from the included release artifacts, checks the
historical selection against the platform snapshot, reruns the archived JSON detector, validates
all 14 package-only results, and reruns the self-contained Arelle conversion. It exits non-zero
unless every check passes.

The separate 65% companion estimate is not part of this census release. Reproducing it requires
the main repository's local filing index and downloads a fixed-seed sample of 200 source report
packages, which are deliberately not redistributed. From the main repository, run:

```bash
uv run python scripts/estimate_population.py --size 200
```

After downloading the six public payload artifacts plus `SHA256SUMS.txt` from the Zenodo record
(seven files total) into one directory, verify their identities before use:

```bash
sha256sum -c SHA256SUMS.txt
```

## Data

* `research/census/census.csv` — archived JSON scan output: 25,366 rows, including 58 duplicate
  rows of unestablished operational cause, representing 25,308 distinct filings.
* `research/census/filings_snapshot.csv` — the 25,640-row platform snapshot and exact
  `in_census_scan` selection flag.
* `research/census/missing_json_scan.csv` — one hash-pinned whole-package audit row for each of
  the 14 package-only CSRD-window filings.
* `research/census/conversion_control.json` — archived local-Arelle and live-service controls.
* `research/census/census.log` — the unedited archived run log.

## Suggested citation

> Pandolfi, Nicola. (2026). *No filing in the archived filings.xbrl.org CSRD window reports a
> fact, dimension or unit in an ESRS namespace: an exhaustive census of 5,087 filings*
> (Version 1.0.0) [Data set]. Zenodo.
> [https://doi.org/10.5281/zenodo.21651489](https://doi.org/10.5281/zenodo.21651489)

## Licence

This document and the census data: CC BY 4.0. The scanning code: Apache-2.0, with the rest of
this repository. No source documents are redistributed — filings.xbrl.org publishes no open
licence, so what is published here is measurements over the corpus, not the corpus.
