"""Local corpus: fetching filings and keeping them addressable by hash."""

from __future__ import annotations

from esrsdata.corpus.fetch import (
    Document,
    FetchFailure,
    documents_frame,
    fetch_documents,
)
from esrsdata.corpus.package import (
    ReportNotFoundError,
    ReportPackage,
    is_archive,
    open_package,
)
from esrsdata.corpus.store import (
    DEFAULT_CACHE_DIR,
    Blob,
    CorpusStore,
    IntegrityError,
)

__all__ = [
    "DEFAULT_CACHE_DIR",
    "Blob",
    "CorpusStore",
    "Document",
    "FetchFailure",
    "IntegrityError",
    "ReportNotFoundError",
    "ReportPackage",
    "documents_frame",
    "fetch_documents",
    "is_archive",
    "open_package",
]
