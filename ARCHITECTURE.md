# Architecture of esrsdata

The `esrsdata` project provides a pipeline for extracting European CSRD/ESRS sustainability data from ESEF (European Single Electronic Format) documents. Currently, the primary data source consists of narrative text and tables encoded in ESEF XHTML rather than tagged XBRL data. The core design principles emphasize data provenance, transparent error handling, and robust hash-based integrity.

## System Data Flow

The core user flow follows three sequential phases, each mapping to a CLI command and core module:

```text
  [External Registries] (e.g., filings.xbrl.org)
           |
           |  1. esrsdata search
           v
  [esrsdata.sources] ---------------------->  [Filing Index (DataFrame)]
                                                       |
                                                       |  2. esrsdata fetch
                                                       v
  [esrsdata.corpus]  <--------------------->  [Local Content-Addressed Cache]
                                                       |
                                                       |  [Document Manifest (DataFrame)]
                                                       |
                                                       |  3. esrsdata extract
                                                       v
  [esrsdata.documents]  <--- XHTML Parsing & Section Segmentation
           |
  [esrsdata.extract]    <--- Rules-based Extraction (Tables & Text)
           |
  [esrsdata.normalise]  <--- Number & Unit Normalization
           |
  [esrsdata.vocab]      <--- ESRS Concept Mapping
           |
           v
  [Extracted Facts (DataFrame)]
```

## Directory Structure

### `src/esrsdata/`
The core application code.

- **`cli/`**: The command-line interface, one `argparse` subcommand per module (`search.py`, `fetch.py`, `extract.py`, `sources.py`) with shared argument types in `types.py` and dispatch in `__init__.py`. Was a single `cli.py` file; split into this package by #136.
- **`sources/`**: Adapters for remote filing registries (e.g., `filings_xbrl_org.py`, `esap.py`). These turn a remote registry into a standard tabular *filing index*.
- **`corpus/`**: Manages the local content-addressed cache. Handles fetching zip packages, verifying SHA-256 hashes, extracting the correct report files, and yielding `Document` objects.
- **`documents/`**: Deals with XHTML parsing and layout. This is where large XHTML reports are parsed into manageable segments and regions of interest (like climate sections) are located based on marker density.
- **`extract/`**: The extraction backends. Currently implements a deterministic `rules` backend that extracts facts from semantic tables (`tables.py`) and bounded text, keeping strict provenance.
- **`normalise/`**: Normalization utilities for numbers and units, handling diverse typographic representations (e.g., non-breaking spaces, differing decimal separators).
- **`vocab/`**: Manages the versioned ESRS concept taxonomy data (`.json`). The EFRAG taxonomy is used as an output ontology.
- **`_http.py`, `validation.py`**: Shared HTTP client/retry concerns and input validation used across the packages above.

### `scripts/`
Utility scripts for testing, evaluation, and repository maintenance. Includes the local gate script `check.ps1` for Windows, benchmarking, and profiling scripts like `profile_index.py`.

### `data/` & `research/`
Directories containing local dataset outputs, caches, evaluation sets, and published research figures. These are typically git-ignored or contain anchored files.

### `tests/`
The pytest test suite.

## Key Concepts

- **DataFrames as Interfaces:** The pipeline steps pass pandas DataFrames between them (Filing Index -> Document Manifest -> Extracted Facts). This allows easy inspection, saving/loading via Parquet or CSV, and clear schema contracts.
- **Provenance:** Every extracted fact carries exact reporting bounds (SHA-256 of the report, XPath, verbatim snippet, etc.). If an output cannot be traced back to its text, it is considered invalid.
- **Defensive Design:** Missing network calls or failed parsing produce structured failures (e.g., `FetchFailure`, `ExtractionFailure`) instead of exceptions that halt a batch run.
