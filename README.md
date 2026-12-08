# esrsdata

Tidy, provenance-carrying datasets from European CSRD/ESRS sustainability statements.

**Status: pre-alpha.** The library API is unstable. The namespace census is versioned
separately; see [CENSUS.md](CENSUS.md) for its release status, data and limits.

**Namespace census DOI:** [10.5281/zenodo.21651489](https://doi.org/10.5281/zenodo.21651489).

---

## Read this before you assume what it does

The obvious assumption about this library is wrong, so it is worth stating plainly.

**There is no corpus of ESRS-tagged iXBRL to read.** Article 29d of Directive 2013/34/EU
suspends the tagging obligation until the Commission adopts the marking-up rules through a
delegated regulation, and it has not done so: undertakings *"shall not be required to mark up
their sustainability reporting"*. The ESMA consultation on the enabling technical standard
closed on 2025-03-31 and no final report has appeared. Directive (EU) 2026/470 (the Omnibus)
left the suspension intact.

This is not inference. A census of **25,247 filings across 28 countries** — 99.5% of everything
on filings.xbrl.org with a retrievable JSON representation, 160,146 namespace entries examined —
found **zero** reporting a fact, dimension or unit in an EFRAG, ESRS or VSME namespace. The
2024-onwards stratum is exhaustive in the archived snapshot: 5,073 xBRL-JSON renditions and all
14 package-only filings, 5,087 in total, are also empty.
Method, data, detector controls and limits: **[CENSUS.md](CENSUS.md)**.

EFRAG itself analysed 905 assured FY2025 sustainability statements for its *State of Play 2026*
using a bespoke generative-AI engine with manual validation of every result, because there was
nothing to query with XBRL.

**But the statements are there.** On a random sample of 200 FY2024+ EEA filings, **65%**
(95% CI 58–71%) name a GHG Protocol Scope inside the ESEF XHTML — a marker that an emissions
figure is expected, not a hand-verified count of numeric disclosures. The interval implies roughly
2,100–2,600 filings in the sampled population. The data exists at scale and is machine-readable
in no useful sense. An ESRS marking-up obligation has no certain operative date; every untagged
reporting year created before it becomes operational is not reconstructible afterwards.

**ESAP distribution is a separate timeline, not an ESRS tagging trigger.** What began on
2026-07-10 was collection bodies
transmitting to ESMA. The public platform is due by 2027-07-10, and CSRD sustainability
statements enter it from 2028-01-10 under Art. 33a of Directive 2013/34/EU. Regulation (EU)
2023/2859 Art. 8(2) additionally permits cost-based fees for bulk access, so free bulk
download is not guaranteed even then.

So this library currently extracts candidate numbers by parsing **narrative text and tables in
ESEF XHTML** and is explicit about that on every row it produces. A PDF extraction path is not
built.

## The design that follows from this

**The EFRAG taxonomy is the output ontology, not a parsing contract.** ESRS concept QNames
(`esrs:GrossScope1GreenhouseGasEmissions`, `esrs:GrossMarketBasedScope2GreenhouseGasEmissions`)
are the canonical keys regardless of how a value was obtained. When tagged filings finally
exist, an XBRL backend fills the same schema and downstream code keeps working. The QNames
live in versioned JSON data files, never in code, because EFRAG ships a new taxonomy by
December 2026 and the simplified ESRS cuts over 70% of datapoints. (Checked 2026-12-08: EFRAG
released the Draft XBRL Taxonomy for the revised ESRS on 2026-09-17; its public consultation
closed on 2026-11-11, and EFRAG intends to submit the final taxonomy to ESMA and the Commission
"by the end of 2026". The same release states that "digital tagging of ESRS disclosures is not
yet mandatory", and EFRAG's explanatory note of 2026-08-28 states that the 2024 taxonomy "never
went into force". None of this touches the Article 29d suspension.)

**Provenance is the product, not a feature.** With XBRL a number authenticates itself. With
narrative extraction, provenance is the only thing that makes an output defensible when it is
challenged. Every current XHTML row carries the downloaded package/source SHA-256, selected report
member, exact report SHA-256, source URL, XPath and character offsets, verbatim snippet,
extraction method, and extractor version. If you cannot use those fields to land on text that
contains the displayed value, the number should not be in the dataset. Page and bounding-box
locators belong to a future PDF backend.

**Uncertainty is represented, not smoothed away.** Scope 2 is reported on two bases and
market-based figures are typically far lower, so a `basis` column carries a first-class
`unknown` value and nothing is imputed. Scope 3 categories come in two mutually
unconvertible schemes (GHG Protocol and ISO 14064-1) and are never silently mapped between.

## What works today

```bash
esrsdata sources                      # registries and their licence status
esrsdata search --country IT --fy 2025
esrsdata search -o data/index.parquet # the full pan-EEA index
```

```python
import esrsdata

filings = esrsdata.search(country="IT", fiscal_year=2025)
documents, failures = esrsdata.fetch(filings.head(10))
facts = esrsdata.extract(documents, min_confidence=0.8)
```

The rules backend is deterministic and deliberately conservative. It extracts Scope 1,
Scope 2 location-based, Scope 2 market-based, Scope 3 total, total GHG and energy-consumption
facts from located XHTML climate regions using semantic table rows plus a bounded regex fallback.
An unlabelled Scope 2 value is never imputed to either basis: it uses the project-local
esrsdata:GrossScope2GreenhouseGasEmissions concept with basis="unknown" and lower confidence.
Per-document failures remain in facts.attrs["failures"].

This is a pre-alpha extractor, not a measured accuracy claim. A 25-document local smoke run
(re-measured 2026-09-03) emits 107 candidate facts from 15 of the 25 reports - 14 of the 19
strong-triage reports and one weak one - with zero document failures. The versioned offline
runner verifies all 25 downloaded package/source hashes, all 25 selected package members, all
107 fact-level report hashes, and all 107 values, snippets and XPaths against the cached bytes.
(The run was 75 facts from 12 documents before the 2026-08-07 encoding fix and 87 from 14 before
the 2026-08-08 climate-region fix; the rules themselves have not been widened since.)
It emitted 15 basis-specific Scope 2 candidates and 4 whose basis it could not determine, held
under the project's own `esrsdata:GrossScope2GreenhouseGasEmissions` key rather than forced into
an ESRS one; that 4/19 is a smoke-run observation, not an accuracy estimate. Reproduce it with
`python scripts/run_rules_smoke.py`.

The conservative evaluation bridge emits 12 unambiguous current-period prediction rows from the
75 candidates. It abstains on four keys containing nine competing rows and excludes concepts that
do not exactly match the five-item gold contract. The FY2024/25 human gold worksheet is a
10-filing, 50-row pilot. **Limit: the 50 rows of the FY2024/25 pilot have a single reading.**
One person labelled all of them and nobody has independently reviewed them
(`review_status: single`), so they are one annotator's judgement, not a reviewed reference.
`scripts/evaluate_gold.py` scores them by default and prints the review-status counts; pass
`--require-independent-review` to make it refuse any row that lacks a distinct reviewer. A
25-filing benchmark can follow only after the pilot. The licence-safe evaluation design and commands are in
[docs/evaluation-plan.md](docs/evaluation-plan.md). Until the gold set is independently
reviewed, report coverage and grounding checks, not precision or recall.

## Measured, not assumed

Claims about the corpus should be numbers anyone can reproduce, so they come from
`scripts/profile_index.py` run over a full harvest (25,640 filings, 2026-07-28) rather than
from anyone's recollection. This is the whole indexed population, a different measurement
from the CSRD-window census in [CENSUS.md](CENSUS.md) (25,308 attempted / 25,247 retrieved /
5,087 exhaustively audited): the index is everything found, the census is the CSRD-relevant
subset checked for ESRS namespace hits.

| Measurement | Result |
|---|---|
| Filings indexed | 25,640 |
| EEA filings (excluding UA and GB) | 13,099 |
| FY2025, EEA, with a downloadable package | **1,141** |
| Filings with a package at all | 15,996 (62.4%) — the rest are report-only |
| Entity identifiers that are valid LEIs | 15,996; the other 9,644 are Ukrainian national numbers |
| Per-country counts vs the registry's published figures | exact match on DK, FR, IT, DE, IE |

**One correction to the received wisdom.** The registry's `period_end` attribute is widely
described as systematically disagreeing with the dates in the filenames it serves. Measured:
of 15,373 filings where both dates exist, **100 disagree — 0.65%**. It is a rare defect, not a
systematic one. The disagreements are worth knowing about anyway, because they are strange:
51 are off by exactly +1 year, 18 by −1, 26 differ only within the same year, and a handful
are off by 7, 9, 10 and one by 2,150 years. The loader therefore records every candidate date,
resolves to the filename, and flags disagreement in `period_dates_agree` rather than silently
picking one.

**What the documents are actually like.** Measured over the 25-filing working corpus with
`scripts/locate_sections.py`:

| Measurement | Result |
|---|---|
| Report sizes | median 58 MB, max 154 MB, 1.46 GB for 25 filings |
| Parse cost | ~1s for the 154 MB report, into 36,000 elements holding 6.6 MB of text |
| Filings using `h1`-`h6` at all | **3 of 25** — section detection cannot use document structure |
| Filings naming a Scope (gold-set material) | 19 of 25 |
| Filings citing ESRS E1 but never a Scope | 3 |
| Filings with no sustainability content at all | 3 |
| Text discarded by locating the climate section | **92%** |

The files are enormous because they embed images and fonts as base64, not because they are
structurally deep, so a plain whole-document parse is the right approach and streaming would
buy nothing.

Section location works on **marker density**, not headings: "ESRS E1", "E1-6", "Scope 1/2/3"
and "CO2e" appear untranslated in Slovenian, Icelandic, Lithuanian and Slovak filings alike,
because they name a standard rather than words in a language. A cluster containing a Scope
reference always wins over a denser cluster of standard references — the latter is usually an
index of disclosure requirements, and pointing an extractor at it means reading a table of
contents while the emissions table sits elsewhere.

**Three levels of triage, not a boolean.** A filing that cites ESRS E1 and never names a Scope
is not the same as one below the CSRD threshold, and neither is the same as one reporting
emissions. Scoring zero on a filing with nothing to find is correct behaviour; averaging those
into a recall figure understates the extractor by however many the corpus happens to contain.

The `sha256` attribute covers the **package** when a filing has one, and the **report** when it
does not. This is not documented anywhere; it was established by downloading both and hashing
them. Getting it backwards means either rejecting every valid download or, worse, appearing to
verify while verifying nothing.

## Data sources and what you may do with them

| Registry | Coverage | Licence |
|---|---|---|
| filings.xbrl.org | ~25,600 filings, pan-EEA, LEI-keyed | **None.** Site states no usage restrictions but asserts copyright and reserves the right to withdraw access. |
| AMF / info-financiere.gouv.fr | France, ~19,000 annual reports | Etalab Open Licence 2.0 |
| GLEIF | Entity resolution, 3.4m LEI records | CC0 |
| ESAP | Nothing until 2027-07-10 | Unknown; fees permitted |

**This project never redistributes source documents.** filings.xbrl.org publishes no open
licence, so published datasets contain extracted numbers plus URL and SHA-256 pointers only.
Anyone can re-fetch and verify; nobody receives a mirror of the corpus from us.

Known coverage holes, stated rather than buried: **Germany and Ireland are absent** from the
primary registry, and the Swedish feed has been stalled since 2025-05-08.

## Configuration

The library reads the following environment variables:

* `ESRSDATA_USER_AGENT`: Sets the contact address in the HTTP client to let registries reach you (default: `esrsdata/<version>`).
* `ESRSDATA_MAX_WORKERS`: Sets maximum concurrent downloads in fetch, bounded between 1 and 4 (default: `4`).
* `ESRSDATA_CACHE_DIR`: Location for the downloaded document cache (default: `~/.cache/esrsdata`).
* `ESRSDATA_MAX_RETRIES`: Maximum total attempts for HTTP operations (default: `4`).
* `ESRSDATA_MAX_RETRY_WAIT`: Maximum wait time in seconds between HTTP retries (default: `60.0`).
* `ESRSDATA_API_TIMEOUT`: Timeout in seconds for API requests like index queries (default: `60.0`).
* `ESRSDATA_DOWNLOAD_TIMEOUT`: Timeout in seconds for file downloads (default: `300.0`).
* `ESRSDATA_XBRL_ORG_URL`: Base URL for the filings.xbrl.org registry API (default: `https://filings.xbrl.org`).
* `ESRSDATA_EFRAG_URL`: Base URL for the EFRAG taxonomy used by `scripts/build_vocab.py` (default: `https://xbrl.efrag.org/taxonomy/esrs`).

If you harvest in bulk, set a contact address so the registry can reach you before it decides
to block you:

```bash
export ESRSDATA_USER_AGENT="esrsdata/0.1 (you@example.org)"
```

## Checking a change

See [AGENTS.md](AGENTS.md) for the verify commands, the full local gate (`scripts/check.ps1`),
and what CI checks.

## Licence

Apache-2.0. See [LICENSE](LICENSE).
