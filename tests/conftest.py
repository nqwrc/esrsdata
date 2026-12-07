"""Fixtures shared by the gold-set tests.

`gold_rows` wraps `tests.shared.gold.build_gold_rows` as a fixture so a test can
ask for a different filing count without importing anything. The builder itself
is imported directly by the tests that only need the default; the docstring here
used to claim that was impossible because tests/ is not a package, which
`tests/shared/` disproves - it has been importable since it was added.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from esrsdata.corpus import Document
from tests.shared.gold import build_gold_rows


@pytest.fixture
def gold_rows() -> Callable[..., list[dict[str, str]]]:
    """The builder itself, so a test can ask for a different filing count."""
    return build_gold_rows


@pytest.fixture
def document_builder() -> Callable[..., Document]:
    """Provides a builder for Document instances with sensible defaults."""

    def builder(**kwargs: Any) -> Document:
        doc_kwargs: dict[str, Any] = {
            "filing_id": "example:1",
            "entity_identifier": "529900T8BM49AURSDO55",
            "entity_name": "Example SE",
            "country": "NL",
            "fiscal_year": 2025,
            "fiscal_period_end": None,
            "source_url": "https://example.invalid/report.xhtml",
            "sha256": "0" * 64,
            "verified": True,
            "path": Path("dummy"),
            "kind": "esef_report",
        }
        doc_kwargs.update(kwargs)
        return Document(**doc_kwargs)

    return builder
