"""Tidy, provenance-carrying datasets from European CSRD/ESRS sustainability statements.

A word on what this library actually does, because the obvious assumption is
wrong. There is no corpus of ESRS-tagged iXBRL to read. Article 29d of Directive
2013/34/EU suspends the tagging obligation until the Commission adopts the
marking-up rules, and it has not: undertakings "shall not be required to mark up
their sustainability reporting". So the current backend extracts candidates from narrative
ESEF XHTML, not from XBRL facts. A PDF extraction backend is not implemented.

The EFRAG taxonomy is still the backbone, but as the *output* ontology rather
than a parsing contract: ESRS concept QNames are the canonical keys regardless
of how a value was obtained. When tagged filings eventually exist, an XBRL
backend fills the same schema and downstream code keeps working.

Because the numbers come from prose, provenance is not a nicety - it is the
product. Every extracted row carries the exact parsed report-member hash, source
URL, a locator into the document and the verbatim snippet it came from.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from importlib.metadata import PackageNotFoundError, version

import pandas as pd

from esrsdata.corpus import Document, FetchFailure, documents_frame, fetch_documents
from esrsdata.extract import DEFAULT_INDICATORS, extract_documents
from esrsdata.sources import SOURCES, FilingsXbrlOrg
from esrsdata.sources.base import INDEX_SCHEMA
from esrsdata.validation import (
    validate_backend,
    validate_country,
    validate_fiscal_year,
    validate_lei,
    validate_limit,
    validate_max_workers,
    validate_min_confidence,
    validate_model,
    validate_source,
)
from esrsdata.vocab import DEFAULT_VERSION

try:
    __version__ = version("esrsdata")
except PackageNotFoundError:  # running from a source tree without an install
    import tomllib
    from pathlib import Path

    try:
        _pyproject = Path(__file__).parent.parent.parent / "pyproject.toml"
        with _pyproject.open("rb") as _f:
            __version__ = tomllib.load(_f)["project"]["version"]
    except Exception:
        __version__ = "0.0.0.dev0"

__all__ = [
    "DEFAULT_INDICATORS",
    "INDEX_SCHEMA",
    "SOURCES",
    "Document",
    "FetchFailure",
    "__version__",
    "documents_frame",
    "extract",
    "fetch",
    "search",
]

DEFAULT_SOURCE = FilingsXbrlOrg.name


def search(
    *,
    country: str | list[str] | None = None,
    fiscal_year: int | list[int] | None = None,
    lei: str | list[str] | None = None,
    entity_name: str | None = None,
    source: str = DEFAULT_SOURCE,
    limit: int | None = None,
    progress: Callable[[int, int], None] | None = None,
    cancel: Callable[[], bool] | None = None,
    **adapter_kwargs: object,
) -> pd.DataFrame:
    """Find filings, returning an index frame conforming to :data:`INDEX_SCHEMA`.

    Only ``country`` is pushed down to the registry. ``fiscal_year`` and ``lei``
    are applied here, on the returned frame, because the primary registry answers
    filters it does not support with an empty result set rather than an error -
    a silent zero is worse than a slow harvest.

    ``fiscal_year`` labels a period by the calendar year it mostly falls in, so a
    filer with a March year-end lines up with the December year-end filers it is
    being compared against.

    :param country: An ISO 3166-1 alpha-2 country code or a list of such codes.
    :param fiscal_year: A fiscal year (between 1900 and 2200) or a list of years.
    :param lei: A valid Legal Entity Identifier or a list of LEIs.
    :param entity_name: A substring to search for in entity names (case-insensitive).
    :param source: The data source to query, defaults to filings.xbrl.org.
    :param limit: The maximum number of filings to return. Must be positive.
    :param progress: A callback function for reporting progress.
    :param cancel: A callback function returning True to cancel the operation.
    :param adapter_kwargs: Additional arguments passed to the source adapter.
    :return: A DataFrame containing the filtered index of filings.
    :raises ValueError: If limit is not positive, fiscal_year is out of bounds, country code is invalid, LEI is invalid, or source is unknown.
    """

    validate_limit(limit)
    validate_fiscal_year(fiscal_year)
    validate_country(country)
    validate_lei(lei)
    validate_source(source, SOURCES)

    client_side = fiscal_year is not None or lei is not None or entity_name is not None
    adapter = SOURCES[source].factory(**adapter_kwargs)
    frame: pd.DataFrame = adapter.index(
        country=country,
        limit=None if client_side else limit,
        progress=progress,
        cancel=cancel,
    )

    if fiscal_year is not None:
        wanted_years = [fiscal_year] if isinstance(fiscal_year, int) else list(fiscal_year)
        frame = frame[frame["fiscal_year"].isin(wanted_years)]
    if lei is not None:
        wanted_leis = [lei] if isinstance(lei, str) else list(lei)
        frame = frame[frame["entity_identifier"].isin(wanted_leis)]
    if entity_name is not None:
        frame = frame[
            frame["entity_name"].str.contains(entity_name, case=False, na=False, regex=False)
        ]

    if limit is not None:
        frame = frame.head(limit)
    return frame.reset_index(drop=True)


def fetch(
    filings: pd.DataFrame,
    *,
    cache_dir: str | None = None,
    max_workers: int | None = None,
    progress: Callable[[int, int], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> tuple[list[Document], list[FetchFailure]]:
    """Download filings into the local content-addressed cache.

    Returns the documents that were retrieved and, separately, the filings that
    could not be. Failures are values rather than exceptions because a corpus
    run that aborts partway is useless and one that drops rows quietly is worse.

    :param filings: A DataFrame of filings to fetch, as returned by :func:`search`.
    :param cache_dir: The local directory for caching downloads.
    :param max_workers: The maximum number of concurrent downloads. Must be positive.
    :param progress: A callback function for reporting progress.
    :param cancel: A callback function returning True to cancel the operation.
    :return: A tuple containing a list of successfully fetched :class:`Document` objects and a list of :class:`FetchFailure` objects for those that failed.
    :raises ValueError: If max_workers is not positive.
    """
    import os

    from esrsdata.corpus.fetch import MAX_WORKERS_CEILING, _workers_from_env

    if max_workers is None:
        resolved_workers = _workers_from_env(os.environ.get("ESRSDATA_MAX_WORKERS"))
    else:
        validate_max_workers(max_workers)
        resolved_workers = max(1, min(max_workers, MAX_WORKERS_CEILING))

    return fetch_documents(
        filings,
        cache_dir=cache_dir,
        max_workers=resolved_workers,
        progress=progress,
        cancel=cancel,
    )


def extract(
    documents: Sequence[Document],
    *,
    indicators: Sequence[str] = DEFAULT_INDICATORS,
    backend: str = "rules",
    model: str | None = None,
    vocab: str = DEFAULT_VERSION,
    min_confidence: float = 0.0,
    progress: Callable[[int, int], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> pd.DataFrame:
    """Extract grounded ESRS climate facts from fetched XHTML documents.

    Per-document failures are retained in the returned dataframe attributes.

    :param documents: A sequence of :class:`Document` objects to extract facts from.
    :param indicators: A sequence of indicator QNames to extract.
    :param backend: The extraction backend to use (only "rules" is implemented).
    :param model: The model to use for the LLM backend (not currently supported).
    :param vocab: The taxonomy version to use.
    :param min_confidence: The minimum confidence score (0.0 to 1.0) for an extracted fact to be included.
    :param progress: A callback function for reporting progress.
    :param cancel: A callback function returning True to cancel the operation.
    :return: A DataFrame containing the extracted facts, with per-document failures in its attributes.
    :raises ValueError: If min_confidence is out of bounds, an unsupported backend is specified, or model is provided when using the rules backend.
    """

    validate_min_confidence(min_confidence)
    validate_backend(backend)
    validate_model(model)
    return extract_documents(
        documents,
        indicators=indicators,
        vocab_version=vocab,
        min_confidence=min_confidence,
        progress=progress,
        cancel=cancel,
    ).frame()
