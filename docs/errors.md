# ESRS Data Pipeline Errors

This document catalogues the error types raised across the `esrsdata` pipeline, explaining what triggers them, what they indicate, and how to resolve them. The pipeline relies heavily on strict validation; guessing or proceeding with malformed data usually results in compounding errors downstream, so early failure is a design feature.

## Custom Exceptions

These are domain-specific errors defined within the pipeline.

### `ReportNotFoundError` (extends `RuntimeError`)

- **What it means:** An archive was downloaded or provided, but the system could not locate a valid inline XBRL (`.xhtml`, `.html`, `.htm`) report inside it. It can also occur if the archive itself is structurally invalid (e.g., a corrupt zip file).
- **What triggers it:** Raised in `src/esrsdata/corpus/package.py` when inspecting the contents of an ESEF filing archive. This happens if the archive is empty, contains only viewer scaffolding (`ixbrlviewer.html`), or cannot be opened using `zipfile`.
- **How to resolve it:** Ensure the filing archive is intact and is a valid ESEF filing. If relying on a registry, verify that the filing published by the issuer actually contains the report (some test or placeholder filings do not).

### `IntegrityError` (extends `RuntimeError`)

- **What it means:** A downloaded or cached file's content hash does not match the expected SHA-256 digest. This prevents the pipeline from silently accepting corrupted data or files that have drifted from their registry declarations.
- **What triggers it:** Raised in `src/esrsdata/corpus/store.py` during fetching or when validating a cache hit (`rehash_cached=True`). It occurs when the computed SHA-256 of the downloaded blob does not match the digest expected by the index.
- **How to resolve it:** Clear the specific cached blob from the local cache directory (`~/.cache/esrsdata`) to force a fresh download. If the issue persists, the registry may have modified the file in-place without updating the index digest, and the discrepancy must be reported upstream.

### `NumberParseError` (extends `ValueError`)

- **What it means:** A numeric token found in the report text cannot be safely interpreted as a floating-point number under the document's previously inferred formatting convention.
- **What triggers it:** Raised in `src/esrsdata/normalise/numbers.py`. Triggers include malformed thousands groupings (e.g. irregular group sizes), multiple decimal separators, invalid space grouping, or an entirely unparseable string.
- **How to resolve it:** Because guessing risks invisible magnitude errors, the pipeline refuses to parse ambiguous tokens. If this occurs on valid text, the extraction logic or tokenizing regex in `normalise/numbers.py` may need updating to accommodate a new formatting edge case.

## Standard Exceptions with Domain Context

The pipeline uses standard Python exceptions extensively for strict data validation and IO errors.

### `ValueError`

- **What it means:** A function received an argument of the correct type but an inappropriate value. Used across the pipeline as a strict gate against malformed data.
- **What triggers it:**
  - **Inputs & Parameters:** Invalid ISO 3166-1 country codes, negative limits/workers, out-of-range fiscal years, or requesting unimplemented features (e.g., LLM backend) in `src/esrsdata/__init__.py`.
  - **Data Validation:** Invalid SHA-256 digest formats, inconsistent character offsets in extraction snippets, timezone-naive datetimes, or un-sorted dimensions in `src/esrsdata/extract/base.py` and `src/esrsdata/extract/rules.py`.
  - **Parsing:** Document parsing failures in `src/esrsdata/documents/xhtml.py` when an XHTML file is completely malformed even in recovery mode.
- **How to resolve it:** Provide the correct input data, ensure parameters meet domain constraints (e.g., valid country codes, positive limits), and verify the data being passed is correctly formatted.

### `RuntimeError`

- **What it means:** A general execution failure, typically related to network instability or IO operations.
- **What triggers it:**
  - Network exhaustion: Failing to successfully download a file after maximum retries in `src/esrsdata/corpus/store.py` and `src/esrsdata/sources/filings_xbrl_org.py`.
  - Taxonomy loading: Failing to read or load a taxonomy version from disk or registry due to corruption in `src/esrsdata/vocab/registry.py`.
- **How to resolve it:** Check network connectivity and try again. For taxonomy errors, verify that the local taxonomy cache or registry structure is intact.

### `KeyError`

- **What it means:** A requested dictionary or registry key does not exist.
- **What triggers it:** Primarily raised in `src/esrsdata/vocab/registry.py` when attempting to access an ESRS concept key that is not defined in the specified taxonomy version.
- **How to resolve it:** Check the provided concept key string against the official taxonomy definitions for the specified version.

### `argparse.ArgumentTypeError`

- **What it means:** Command-line argument validation failed.
- **What triggers it:** Raised in `src/esrsdata/cli.py` when user-provided string arguments cannot be safely parsed into domain types (e.g. non-positive integers for `--limit`, invalid strings for `--fy` or `--country`).
- **How to resolve it:** Correct the CLI flags passed to the program to adhere to the expected formats.

### `NotImplementedError`

- **What it means:** The requested functionality is deliberately not implemented.
- **What triggers it:** Raised by the ESAP source backend in `src/esrsdata/sources/esap.py` to indicate that the source is not yet operational.
- **How to resolve it:** Use a different registry backend, such as `filings.xbrl.org`, for the `search` and `fetch` commands.
