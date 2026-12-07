"""Content-addressed local cache for downloaded filings.

Addressing blobs by their SHA-256 is not an optimisation here, it is the
provenance mechanism. Every number this library eventually publishes cites the
hash of the document it came from, and that citation is only worth anything if
the bytes behind the hash are exactly the bytes that were parsed. Storing by
hash makes the two impossible to drift apart, and makes re-fetching idempotent.

Each blob gets a sidecar JSON recording where it came from and when, because the
hash alone cannot tell you that, and "which URL was this?" is the first question
anyone auditing a published figure will ask.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from esrsdata._http import DEFAULT_DOWNLOAD_TIMEOUT, MAX_RETRIES, MAX_RETRY_WAIT, RETRY_STATUS

__all__ = ["DEFAULT_CACHE_DIR", "Blob", "CorpusStore", "IntegrityError"]

DEFAULT_CACHE_DIR = Path(os.environ.get("ESRSDATA_CACHE_DIR", Path.home() / ".cache" / "esrsdata"))

logger = logging.getLogger(__name__)

#: Read size for streaming downloads. ESEF reports run to tens of megabytes -
#: one observed report XHTML is 46 MB - so nothing here buffers a whole file in
#: memory before it is hashed.
_CHUNK = 1 << 20


class IntegrityError(RuntimeError):
    """A download did not match the digest the registry declared for it."""


@dataclass(frozen=True)
class Blob:
    """A stored document, addressed by the hash of its own bytes."""

    sha256: str
    path: Path
    size: int
    source_url: str
    fetched_at: datetime
    #: True only when a registry-declared digest was supplied *and* matched.
    #: A blob with ``verified=False`` is usable but its provenance is weaker,
    #: and anything published from it should say so.
    verified: bool

    def read_bytes(self) -> bytes:
        return self.path.read_bytes()


class CorpusStore:
    """A directory of blobs keyed by content hash."""

    def __init__(self, root: Path | str | None = None) -> None:
        self.root = Path(root).expanduser() if root else DEFAULT_CACHE_DIR
        self.blobs = self.root / "blobs"

    # -- layout ----------------------------------------------------------

    def path_for(self, digest: str, suffix: str = "") -> Path:
        """Two levels of fan-out keeps directories small on every filesystem."""
        if not isinstance(digest, str):
            raise ValueError(f"digest must be a string, not {type(digest).__name__}")
        if len(digest) < 4:
            raise ValueError("digest must be at least 4 characters long")
        if len(digest) > 128:
            raise ValueError("digest is too long")
        path = self.blobs / digest[:2] / digest[2:4] / f"{digest}{suffix}"
        if not path.resolve().is_relative_to(self.blobs.resolve()):
            raise ValueError("path traversal detected")
        return path

    def _meta_path(self, blob_path: Path) -> Path:
        return blob_path.with_suffix(f"{blob_path.suffix}.json")

    def contains(self, digest: str, suffix: str = "") -> bool:
        try:
            return self.path_for(digest, suffix).exists()
        except ValueError:
            return False

    def get(self, digest: str, suffix: str = "") -> Blob | None:
        """Return a cached blob without touching the network."""
        try:
            path = self.path_for(digest, suffix)
        except ValueError:
            return None
        if not path.exists():
            return None
        meta_path = self._meta_path(path)
        meta: dict[str, Any] = {}
        if meta_path.exists():
            try:
                loaded = json.loads(meta_path.read_text("utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                logger.warning("Corrupted metadata at %s: %s", meta_path, exc)
            else:
                if isinstance(loaded, dict):
                    meta = loaded
        return Blob(
            sha256=digest,
            path=path,
            size=path.stat().st_size,
            source_url=meta.get("source_url", ""),
            fetched_at=datetime.fromisoformat(meta["fetched_at"])
            if meta.get("fetched_at")
            else datetime.fromtimestamp(path.stat().st_mtime, UTC),
            verified=bool(meta.get("verified", False)),
        )

    # -- acquisition -----------------------------------------------------

    def fetch(
        self,
        client: httpx.Client,
        url: str,
        *,
        expected_sha256: str | None = None,
        suffix: str = "",
        rehash_cached: bool = False,
        cancel: Callable[[], bool] | None = None,
    ) -> Blob:
        """Download ``url`` into the store, verifying against ``expected_sha256``.

        A cache hit on the expected digest skips the network entirely, which is
        what makes re-running a whole corpus cheap.

        A blob found *by* its expected digest counts as verified: this store only
        ever writes a file under a digest it computed from the bytes itself, so
        the path is a statement about the content. Pass ``rehash_cached=True`` to
        re-read and re-hash anyway, which is worth doing before publishing a
        dataset if the cache has been sitting on disk between runs.
        """
        if expected_sha256 and (cached := self.get(expected_sha256, suffix)):
            if rehash_cached:
                actual = self._hash_file(cached.path)
                if actual != expected_sha256:
                    raise IntegrityError(
                        f"cached blob {cached.path} has drifted: hashes to {actual}, "
                        f"expected {expected_sha256}"
                    )
            return replace(cached, verified=True)

        if cancel and cancel():
            raise InterruptedError("cancelled")
        digest, size, temp_path = self._stream_to_temp(client, url, suffix, cancel)

        if expected_sha256 and digest != expected_sha256:
            temp_path.unlink(missing_ok=True)
            raise IntegrityError(
                f"{url} hashed to {digest} but the registry declares {expected_sha256}"
            )

        final_path = self.path_for(digest, suffix)
        final_path.parent.mkdir(parents=True, exist_ok=True)

        blob = Blob(
            sha256=digest,
            path=final_path,
            size=size,
            source_url=url,
            fetched_at=datetime.now(UTC),
            verified=expected_sha256 is not None,
        )

        # Another worker may have finished the same download first; its bytes
        # hash the same, so whoever lost the race simply discards its copy.
        if final_path.exists():
            temp_path.unlink(missing_ok=True)
        else:
            try:
                temp_path.replace(final_path)
            except OSError:
                if final_path.exists():
                    temp_path.unlink(missing_ok=True)
                    return blob
                raise

            # Write meta sidecar only if we actually wrote the blob, to avoid
            # concurrent write corruption of the metadata. Use a temporary file
            # and atomic replace.
            meta_json = json.dumps(
                {
                    "source_url": blob.source_url,
                    "fetched_at": blob.fetched_at.isoformat(),
                    "size": blob.size,
                    "verified": blob.verified,
                },
                indent=1,
            )
            temp_meta = temp_path.with_suffix(".meta.part")
            try:
                temp_meta.write_text(meta_json, "utf-8")
                temp_meta.replace(self._meta_path(final_path))
            except BaseException:
                temp_meta.unlink(missing_ok=True)
                raise

        return blob

    @staticmethod
    def _hash_file(path: Path) -> str:
        hasher = hashlib.sha256()
        try:
            with path.open("rb") as handle:
                while chunk := handle.read(_CHUNK):
                    hasher.update(chunk)
        except OSError as exc:
            raise IntegrityError(f"could not read {path} for hashing: {exc}") from exc
        return hasher.hexdigest()

    def _stream_to_temp(
        self, client: httpx.Client, url: str, suffix: str, cancel: Callable[[], bool] | None = None
    ) -> tuple[str, int, Path]:
        self.blobs.mkdir(parents=True, exist_ok=True)

        last_error: Exception | None = None

        for attempt in range(MAX_RETRIES):
            if cancel and cancel():
                raise InterruptedError("cancelled")
            hasher = hashlib.sha256()
            size = 0
            handle, temp_name = tempfile.mkstemp(dir=self.blobs, suffix=f"{suffix}.part")
            temp_path = Path(temp_name)

            should_retry = False
            wait_time: float = 0.0

            try:
                with (
                    os.fdopen(handle, "wb") as out,
                    client.stream("GET", url, timeout=DEFAULT_DOWNLOAD_TIMEOUT) as response,
                ):
                    if response.status_code in RETRY_STATUS:
                        should_retry = True
                        try:
                            wait_time = float(response.headers.get("Retry-After") or 2**attempt)
                        except (ValueError, TypeError):
                            wait_time = 2**attempt
                        last_error = httpx.HTTPStatusError(
                            f"{response.status_code} {response.reason_phrase}",
                            request=response.request,
                            response=response,
                        )
                    else:
                        response.raise_for_status()
                        for chunk in response.iter_bytes(_CHUNK):
                            if cancel and cancel():
                                raise InterruptedError("cancelled")
                            hasher.update(chunk)
                            size += len(chunk)
                            if size > 500 * 1024 * 1024:
                                raise ValueError(f"download exceeded size limit (500MB): {url}")
                            out.write(chunk)
                        return hasher.hexdigest(), size, temp_path
            except httpx.RequestError as exc:
                should_retry = True
                wait_time = 2**attempt
                last_error = exc
            except BaseException:
                temp_path.unlink(missing_ok=True)
                raise

            temp_path.unlink(missing_ok=True)

            if should_retry and attempt < MAX_RETRIES - 1:
                sleep_time = min(wait_time, MAX_RETRY_WAIT)
                end_time = time.time() + sleep_time
                while time.time() < end_time:
                    if cancel and cancel():
                        raise InterruptedError("cancelled")
                    time.sleep(max(0.0, min(0.1, end_time - time.time())))
            elif should_retry:
                if last_error:
                    raise last_error
                raise RuntimeError(f"giving up on {url} after {MAX_RETRIES} attempts")

        if last_error:
            raise last_error
        raise RuntimeError(f"giving up on {url} after {MAX_RETRIES} attempts")
