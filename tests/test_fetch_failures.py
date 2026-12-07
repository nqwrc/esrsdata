"""What ``fetch_documents`` turns into a failure row and what it lets crash.

Bad input from the network (a corrupt archive served with 200, a dropped
connection, an unwritable cache) is a fact about the world and becomes a
:class:`FetchFailure`. A bug in this codebase is not, and must surface as a
traceback rather than as a row saying "unexpected error".
"""

from __future__ import annotations

import typing
from collections.abc import Callable
from pathlib import Path

import httpx
import pandas as pd
import pytest

import esrsdata.corpus.fetch as fetch_mod
from esrsdata.corpus.fetch import FetchFailure, fetch_documents
from esrsdata.corpus.package import ReportNotFoundError
from esrsdata.corpus.store import CorpusStore

#: What the ``serving`` fixture hands a test: a function that installs a
#: request handler. Spelled once because the full form is four nested
#: brackets and appears on every test in this module.
Serving = Callable[[Callable[[httpx.Request], httpx.Response]], None]


def _filings(url: str | None) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "filing_id": "filings.xbrl.org:1",
                "package_url": url,
                "report_url": None,
                "sha256_reported": None,
                "entity_identifier": "0" * 20,
                "entity_name": "Filer",
                "country": "DE",
                "fiscal_year": 2024,
                "fiscal_period_end": None,
            }
        ]
    )


@pytest.fixture
def serving(
    monkeypatch: pytest.MonkeyPatch,
) -> Serving:
    """Route the fetcher's own client through a MockTransport."""

    real_client = httpx.Client

    def install(handler: Callable[[httpx.Request], httpx.Response]) -> None:
        def client(**_kwargs: typing.Any) -> httpx.Client:
            return real_client(transport=httpx.MockTransport(handler))

        monkeypatch.setattr(httpx, "Client", client)

    return install


def test_corrupt_package_served_as_200_is_a_failure_not_a_crash(
    serving: Serving, tmp_path: Path
) -> None:
    serving(lambda _req: httpx.Response(200, content=b"<html>not a zip</html>"))
    documents, failures = fetch_documents(
        _filings("https://example.invalid/f.zip"), cache_dir=tmp_path, max_workers=1
    )
    assert documents == []
    assert len(failures) == 1
    assert isinstance(failures[0], FetchFailure)
    assert failures[0].reason.startswith("no report in package")


def test_transport_error_is_a_failure_not_a_crash(serving: Serving, tmp_path: Path) -> None:
    def refuse(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    serving(refuse)
    documents, failures = fetch_documents(
        _filings("https://example.invalid/f.zip"), cache_dir=tmp_path, max_workers=1
    )
    assert documents == []
    assert failures[0].reason.startswith("http:")


def test_a_bug_in_the_fetcher_is_not_disguised_as_a_failure(
    serving: Serving,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    serving(lambda _req: httpx.Response(200, content=b"<html/>"))

    def broken(*_args: typing.Any, **_kwargs: typing.Any) -> typing.Any:
        raise TypeError("programming error")

    monkeypatch.setattr(fetch_mod, "_document_from", broken)
    with pytest.raises(TypeError, match="programming error"):
        fetch_documents(
            _filings("https://example.invalid/f.xhtml"), cache_dir=tmp_path, max_workers=1
        )


def test_missing_urls_is_a_failure(tmp_path: Path) -> None:
    df = _filings(None)
    documents, failures = fetch_documents(df, cache_dir=tmp_path, max_workers=1)
    assert documents == []
    assert len(failures) == 1
    assert failures[0].reason == "filing exposes neither a package nor a report URL"


def test_integrity_error_is_a_failure(serving: Serving, tmp_path: Path) -> None:
    serving(lambda _req: httpx.Response(200, content=b"<html/>"))
    df = _filings("https://example.invalid/f.xhtml")
    df.loc[0, "sha256_reported"] = "wrong_hash"
    documents, failures = fetch_documents(df, cache_dir=tmp_path, max_workers=1)
    assert documents == []
    assert len(failures) == 1
    assert failures[0].reason.startswith("integrity:")


def test_os_error_is_a_failure(
    serving: Serving, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    serving(lambda _req: httpx.Response(200, content=b"<html/>"))

    def _fail_os(*_args: object, **_kwargs: object) -> typing.NoReturn:
        raise OSError("permission denied")

    monkeypatch.setattr(CorpusStore, "fetch", _fail_os)

    documents, failures = fetch_documents(
        _filings("https://example.invalid/f.xhtml"), cache_dir=tmp_path, max_workers=1
    )
    assert documents == []
    assert len(failures) == 1
    assert failures[0].reason.startswith("os:")


def test_report_not_found_error_is_a_failure(
    serving: Serving, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    serving(lambda _req: httpx.Response(200, content=b"<html/>"))

    def _fail_not_found(*_args: object, **_kwargs: object) -> typing.NoReturn:
        raise ReportNotFoundError("no report in package: <details>")

    monkeypatch.setattr(fetch_mod, "_document_from", _fail_not_found)

    documents, failures = fetch_documents(
        _filings("https://example.invalid/f.zip"), cache_dir=tmp_path, max_workers=1
    )
    assert documents == []
    assert len(failures) == 1
    assert failures[0].reason.startswith("no report in package:")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, 4), ("2", 2), ("4", 4), ("16", 4), ("0", 1), ("-3", 1), ("many", 4)],
)
def test_workers_from_env_never_exceeds_ceiling(raw: str | None, expected: int) -> None:
    from esrsdata.corpus.fetch import MAX_WORKERS_CEILING, _workers_from_env

    assert MAX_WORKERS_CEILING == 4
    assert _workers_from_env(raw) == expected
