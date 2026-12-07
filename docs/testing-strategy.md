# Testing Strategy

This document outlines the testing strategy for the `esrsdata` project, a Python-based ESRS sustainability data processing pipeline involving corpus annotation and taxonomy work.

## What kinds of tests exist

The project primarily uses `pytest` for unit and integration testing. The tests are designed to be run locally without external network dependencies, heavily relying on mocking for network calls. The kinds of tests include:

1.  **Integrity and Fetch Tests (`test_corpus.py`, `test_fetch_failures.py`):** These ensure that the content-addressed store properly verifies downloaded files using SHA-256 hashes and handles corruptions, missing files, or network failures defensively. The core philosophy is that integrity checking must never switch itself off quietly.
2.  **Extraction Tests (`test_extract_rules.py`, `test_extract_tables_corpus.py`):** These are end-to-end and component tests for the XHTML data extraction logic. They verify deterministic, grounded extraction of ESRS concepts from document sections.
3.  **Boundary and Export Tests (`test_export_public.py`):** Crucial for preventing data leaks. These enforce that files under `private/` are absolutely never published in the public dataset export.
4.  **Gold-set Audit Tests (`test_audit_gold.py`, `test_annotate_gold.py`, `test_survey_gold.py`):** These test the human annotation tools and the evaluation bridge, ensuring that when annotations disagree with the document text or are misaligned, the tools flag the discrepancy instead of silently passing.
5.  **Parsing Tests (`test_documents.py`, `test_layout.py`):** Verifies the XHTML parsing, element layout, and text extraction logic.

## How to run them

Setup (`uv sync`), the four verify commands, and the full `scripts/check.ps1` gate - including
why a fresh clone's `manifest` check is expected to FAIL - are owned by
[AGENTS.md](../AGENTS.md); run those, not a hand-picked subset.

## What to test

1.  **Test the Negative Space:** A recurring theme in the repository's test suites is that tests that only check the happy path are mere decorations. Tests *must* verify that failures occur when invariants are breached. For example, if an integrity check fails, it must raise `IntegrityError`; if a private file is included in the tree, the public export must refuse it.
2.  **Isolation:** Tests should not rely on external networks. HTTP calls must be mocked. When testing code that relies on environment variables, use `unittest.mock.patch.dict(os.environ, {...}, clear=True)` to ensure isolation.
3.  **Realistic Documents:** When testing XHTML parsing, use valid byte strings with proper `charset` declarations (e.g., `b"<html><head><meta charset='utf-8'></head>...</html>"`), rather than plain strings that the parser might interpret incorrectly (like Latin-1 instead of UTF-8).
4.  **No Extraneous Verification:** Do not attempt browser, screenshot, or end-to-end ESEF verifications on live sites as part of standard local tests.

## How to add new tests

- Place new tests in the `tests/` directory, mirroring the structure of the `src/` modules when applicable.
- Prefix test filenames with `test_`.
- Use the `pytest` framework (e.g., fixtures, assertions).
- **Fixtures:** Shared fixtures and constants (like `gold_rows`) should be placed in `tests/conftest.py` so they are accessible to all test files.
- **Temporary Files:** Use the built-in `tmp_path` pytest fixture for secure and isolated temporary file generation during testing. Ensure you clean up manually if you use `tempfile` directly in the source code.

## Examples of good test patterns

### 1. Mocking HTTP requests with `httpx.MockTransport`

Instead of hitting external servers, provide a mock handler to an `httpx.Client`:

```python
import httpx

def client_serving(payload: bytes = b"<html><body>a report</body></html>") -> httpx.Client:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=payload)
    return httpx.Client(transport=httpx.MockTransport(handler))

# In a test:
def test_fetch_success(tmp_path: Path):
    with client_serving() as client:
        # Pass the mock client to your fetch function
        pass
```

### 2. Testing failure modes (Negative Testing)

Explicitly test that bad data raises the appropriate exceptions.

```python
import pytest
from esrsdata.corpus.store import IntegrityError

def test_rejects_a_mismatched_digest_and_keeps_nothing(tmp_path: Path) -> None:
    store = CorpusStore(tmp_path)
    wrong = "0" * 64
    with client_serving() as client, pytest.raises(IntegrityError):
        store.fetch(client, "https://example.invalid/r.xhtml", expected_sha256=wrong)

    # Assert that no partial files were left behind
    assert list(store.blobs.rglob("*.part")) == []
```

### 3. Using realistic inline byte fixtures for parsing

When testing layout or parsing, provide complete mini-documents as bytes to ensure encoding is handled correctly.

```python
REPORT = (
    b"<html><head><meta charset='utf-8'></head><body><table>"
    b"<tr><th></th><th>2023/24</th><th>2024/25</th><th>Ver\xc3\xa4nderung</th></tr>"
    b"<tr><td>Scope 1 emissions (t CO2e)</td><td>1 000,0</td><td>1 100,0</td>"
    b"<td>10,0 %</td></tr>"
    b"</table></body></html>"
)

def test_parser():
    # Parse the realistic byte string to verify extraction works on complex characters
    pass
```
