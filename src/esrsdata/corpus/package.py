"""Locating the actual report inside a downloaded filing.

An ESEF filing arrives as a ZIP archive with no single guaranteed layout. Two
conventions are in circulation:

* the taxonomy-package layout, ``<name>/META-INF/taxonomyPackage.xml`` alongside
  ``<name>/reports/<name>.xhtml``, which is what the registry serves today; and
* the newer xBRL Report Package layout, which adds ``META-INF/reportPackage.json``
  and is what ``.xbri`` files use.

Both are handled, plus the bare case where a registry serves a report document
with no archive around it at all.

One trap worth naming: packages frequently contain ``ixbrlviewer.html``, a
JavaScript viewer shell that looks like a report and contains none of the
content. Picking it instead of the report yields an empty extraction that fails
silently, so it is excluded explicitly rather than by size ranking alone.
"""

from __future__ import annotations

import json
import zipfile
from dataclasses import dataclass
from pathlib import Path

__all__ = ["ReportNotFoundError", "ReportPackage", "is_archive", "open_package"]

_REPORT_SUFFIXES = (".xhtml", ".html", ".htm")
_VIEWER_NAMES = ("ixbrlviewer.html", "ixbrlviewer.xhtml")
_ARCHIVE_SUFFIXES = (".zip", ".xbri")


class ReportNotFoundError(RuntimeError):
    """An archive contained nothing that looks like an inline XBRL report."""


@dataclass(frozen=True)
class ReportPackage:
    """A filing archive and the report document located inside it."""

    path: Path
    member: str
    member_size: int
    #: How the member was chosen, kept so a surprising extraction can be traced
    #: back to the decision that selected the document.
    located_by: str

    def read_report(self) -> bytes:
        with zipfile.ZipFile(self.path) as archive:
            return archive.read(self.member)


def is_archive(path: Path | str) -> bool:
    return Path(path).suffix.lower() in _ARCHIVE_SUFFIXES


def _is_report_candidate(name: str) -> bool:
    if name.endswith("/"):
        return False
    lowered = name.lower()
    if lowered.rsplit("/", 1)[-1] in _VIEWER_NAMES:
        return False
    return lowered.endswith(_REPORT_SUFFIXES)


def _from_report_package_json(archive: zipfile.ZipFile) -> str | None:
    """Honour an explicit declaration when the package makes one."""
    for name in archive.namelist():
        if name.rsplit("/", 1)[-1] != "reportPackage.json":
            continue

        info = archive.getinfo(name)
        if info.file_size > 10 * 1024 * 1024:
            return None

        try:
            manifest = json.loads(archive.read(name))
        except (ValueError, KeyError):
            return None
        if not isinstance(manifest, dict):
            return None
        document_info = manifest.get("documentInfo", {})
        if not isinstance(document_info, dict):
            return None
        documents = document_info.get("documents")
        if isinstance(documents, list):
            for entry in documents:
                if isinstance(entry, str) and _is_report_candidate(entry):
                    resolved = entry.lstrip("./")
                    if resolved in archive.namelist():
                        return resolved
        return None
    return None


def open_package(path: Path | str) -> ReportPackage:
    """Find the inline XBRL report in a filing archive.

    Raises :class:`ReportNotFoundError` rather than guessing when nothing in the
    archive qualifies, because a wrong guess here surfaces much later as an
    inexplicably empty extraction.
    """
    path = Path(path)
    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise ReportNotFoundError(f"could not open {path.name} as a zip archive: {exc}") from exc

    with archive:
        if declared := _from_report_package_json(archive):
            info = archive.getinfo(declared)
            return ReportPackage(path, declared, info.file_size, "reportPackage.json")

        candidates = [name for name in archive.namelist() if _is_report_candidate(name)]
        if not candidates:
            raise ReportNotFoundError(f"no inline XBRL report found in {path.name}")

        # Prefer the conventional reports/ directory; fall back to the whole
        # archive. Within either set the largest document is the report - the
        # remainder are cover pages, fragments and viewer scaffolding.
        in_reports_dir = [name for name in candidates if "/reports/" in f"/{name}"]
        pool, located_by = (
            (in_reports_dir, "reports/ directory")
            if in_reports_dir
            else (candidates, "largest candidate")
        )
        member = max(pool, key=lambda name: archive.getinfo(name).file_size)
        return ReportPackage(path, member, archive.getinfo(member).file_size, located_by)
