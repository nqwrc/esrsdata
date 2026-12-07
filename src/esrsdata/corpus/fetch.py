"""Turning index rows into local, hash-verified documents.

The unit that leaves this module is a :class:`Document`: one report, on disk,
with the identity needed to attribute every number later extracted from it. It
carries the hash of the exact bytes that will be parsed, so a published figure
can always be traced to a byte-identical source.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import httpx
import pandas as pd

from esrsdata._http import DEFAULT_DOWNLOAD_TIMEOUT, user_agent
from esrsdata._parse import parse_date, parse_int, parse_str
from esrsdata.corpus.package import ReportNotFoundError, is_archive, open_package
from esrsdata.corpus.store import Blob, CorpusStore, IntegrityError
from esrsdata.sources.base import hash_covers

__all__ = ["Document", "FetchFailure", "fetch_documents"]

#: Four is the ceiling everywhere in this project. The registry publishes no
#: rate limit, which is a reason for restraint rather than licence.
MAX_WORKERS_CEILING = 4


def _workers_from_env(raw: str | None) -> int:
    """Resolve ``ESRSDATA_MAX_WORKERS`` to a value in ``[1, MAX_WORKERS_CEILING]``.

    The variable can lower the default; it can never lift the ceiling, and an
    unparsable value falls back to the ceiling rather than failing import.
    """
    try:
        requested = int(raw) if raw is not None else MAX_WORKERS_CEILING
    except ValueError:
        return MAX_WORKERS_CEILING
    return max(1, min(requested, MAX_WORKERS_CEILING))


@dataclass(frozen=True)
class Document:
    """One report on disk, with the identity to attribute its contents."""

    filing_id: str
    entity_identifier: str | None
    entity_name: str | None
    country: str | None
    fiscal_year: int | None
    fiscal_period_end: date | None
    #: The URL actually downloaded, which may be the package rather than the report.
    source_url: str
    #: SHA-256 of the downloaded bytes, verified against the registry when possible.
    sha256: str
    verified: bool
    path: Path
    #: ``esef_package`` when the report lives inside an archive, ``esef_report``
    #: when the registry served the document directly.
    kind: str
    member: str | None = None
    located_by: str | None = None

    def read_report(self) -> bytes:
        """The report document itself, unwrapped from its archive if needed."""
        if self.kind == "esef_package":
            assert self.member is not None
            return open_package(self.path).read_report()
        return self.path.read_bytes()


@dataclass(frozen=True)
class FetchFailure:
    """A filing that could not be turned into a document, and why.

    Failures are returned rather than raised: a corpus run that dies on filing
    412 of 900 is useless, and a run that silently drops it is worse.
    """

    filing_id: str
    url: str | None
    reason: str


def _target(row: pd.Series) -> tuple[str | None, str | None, str]:
    """Which URL to download, its expected digest, and what kind of thing it is.

    The registry's digest covers the package when there is one and the report
    otherwise, so the choice of URL and the choice of digest are one decision.

    The coverage rule is re-derived here rather than read from the row's
    ``sha256_covers`` column. Depending on that column would mean an index
    harvested by an older version - one written before the column existed -
    silently disables integrity checking for every filing in it, which is the
    one failure this whole mechanism exists to prevent.
    """
    package_url = parse_str(row.get("package_url"))
    report_url = parse_str(row.get("report_url"))
    digest = parse_str(row.get("sha256_reported"))
    covers = hash_covers(digest, package_url)

    if package_url:
        return package_url, digest if covers == "package" else None, "esef_package"
    if report_url:
        return report_url, digest if covers == "report" else None, "esef_report"
    return None, None, "unknown"


def _document_from(row: pd.Series, blob: Blob, kind: str) -> Document:
    member: str | None = None
    located_by: str | None = None
    if kind == "esef_package" and is_archive(blob.path):
        located = open_package(blob.path)
        member, located_by = located.member, located.located_by

    return Document(
        filing_id=str(row["filing_id"]),
        entity_identifier=parse_str(row.get("entity_identifier")),
        entity_name=parse_str(row.get("entity_name")),
        country=parse_str(row.get("country")),
        fiscal_year=parse_int(row.get("fiscal_year")),
        fiscal_period_end=parse_date(row.get("fiscal_period_end")),
        source_url=blob.source_url,
        sha256=blob.sha256,
        verified=blob.verified,
        path=blob.path,
        kind=kind,
        member=member,
        located_by=located_by,
    )


def fetch_documents(
    filings: pd.DataFrame,
    *,
    cache_dir: Path | str | None = None,
    max_workers: int = MAX_WORKERS_CEILING,
    timeout: float = DEFAULT_DOWNLOAD_TIMEOUT,
    user_agent_override: str | None = None,
    progress: Callable[[int, int], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> tuple[list[Document], list[FetchFailure]]:
    """Download the filings in ``filings``, returning documents and failures.

    Downloads already present in the cache are not re-fetched, so re-running a
    corpus costs nothing beyond what is new.
    """
    if filings.empty:
        return [], []

    store = CorpusStore(cache_dir)
    documents: list[Document] = []
    failures: list[FetchFailure] = []
    total = len(filings)

    headers = {"User-Agent": user_agent_override or user_agent()}
    with (
        httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as client,
        ThreadPoolExecutor(max_workers=max_workers) as pool,
    ):
        try:
            futures = {
                pool.submit(_fetch_one, store, client, row, cancel): row
                for _, row in filings.iterrows()
            }
            for done, future in enumerate(as_completed(futures), start=1):
                if cancel and cancel():
                    pool.shutdown(wait=False, cancel_futures=True)
                    raise InterruptedError("cancelled")
                outcome = future.result()
                if isinstance(outcome, Document):
                    documents.append(outcome)
                else:
                    failures.append(outcome)
                if progress:
                    progress(done, total)
        except KeyboardInterrupt:
            pool.shutdown(wait=False, cancel_futures=True)
            raise

    return documents, failures


def _fetch_one(
    store: CorpusStore,
    client: httpx.Client,
    row: pd.Series,
    cancel: Callable[[], bool] | None = None,
) -> Document | FetchFailure:
    filing_id = str(row.get("filing_id", "<unknown>"))
    url, expected, kind = _target(row)
    if url is None:
        return FetchFailure(filing_id, None, "filing exposes neither a package nor a report URL")

    suffix = Path(url).suffix.lower()
    try:
        blob = store.fetch(client, url, expected_sha256=expected, suffix=suffix, cancel=cancel)
        return _document_from(row, blob, kind)
    except IntegrityError as exc:
        return FetchFailure(filing_id, url, f"integrity: {exc}")
    except ReportNotFoundError as exc:
        return FetchFailure(filing_id, url, f"no report in package: {exc}")
    except httpx.HTTPError as exc:
        return FetchFailure(filing_id, url, f"http: {exc!r}")
    except InterruptedError:
        raise
    except OSError as exc:
        return FetchFailure(filing_id, url, f"os: {exc}")


DOCUMENT_COLUMNS = (
    "filing_id",
    "entity_identifier",
    "entity_name",
    "country",
    "fiscal_year",
    "source_url",
    "sha256",
    "verified",
    "kind",
    "member",
    "path",
)


def documents_frame(documents: list[Document]) -> pd.DataFrame:
    """Tabular view of fetched documents, for inspection and for joins.

    Columns are fixed so an empty corpus still writes a file with a header,
    which is what a downstream join or a schema check expects to find.
    """
    return pd.DataFrame(
        [
            {
                "filing_id": doc.filing_id,
                "entity_identifier": doc.entity_identifier,
                "entity_name": doc.entity_name,
                "country": doc.country,
                "fiscal_year": doc.fiscal_year,
                "source_url": doc.source_url,
                "sha256": doc.sha256,
                "verified": doc.verified,
                "kind": doc.kind,
                "member": doc.member,
                "path": str(doc.path),
            }
            for doc in documents
        ],
        columns=list(DOCUMENT_COLUMNS),
    )
