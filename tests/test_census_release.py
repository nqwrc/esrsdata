"""Release-builder safety and integrity checks."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from scripts import build_census_release as release


def test_current_release_set_is_source_report_free() -> None:
    files = release.release_files()

    assert files
    assert all(release.source_report_reason(path) is None for path in files)
    assert (release.ROOT / release.SYNTHETIC_XBRL) in files


def test_unexpected_file_below_package_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = tmp_path / "src" / "esrsdata"
    package.mkdir(parents=True)
    (package / "unexpected.pem").write_text("not release code", encoding="utf-8")
    monkeypatch.setattr(release, "ROOT", tmp_path)
    monkeypatch.setattr(release, "EXPLICIT_FILES", ())

    with pytest.raises(ValueError, match="unexpected files below src/esrsdata"):
        release.release_files()


def test_disguised_source_archive_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    evidence = tmp_path / "measurement.csv"
    evidence.write_bytes(b"PK\x03\x04disguised archive")
    monkeypatch.setattr(release, "ROOT", tmp_path)
    monkeypatch.setattr(release, "EXPLICIT_FILES", ("measurement.csv",))

    with pytest.raises(ValueError, match="source-document-like files are forbidden"):
        release.release_files()


def test_build_verifies_archive_and_manifest(tmp_path: Path) -> None:
    result = release.build(tmp_path / "release.zip")

    assert result["archive_verified"] is True
    assert result["manifest_verified"] is True
    assert result["source_reports_included"] is False
    archive = Path(str(result["archive"]))
    manifest = Path(str(result["manifest"]))
    assert archive.is_file()
    assert manifest.is_file()

    raw_manifest = manifest.read_bytes()
    assert raw_manifest.endswith(b"\n")
    assert b"\r" not in raw_manifest
    lines = raw_manifest.splitlines(keepends=True)
    assert len(lines) == 6
    assert all(re.fullmatch(rb"[0-9a-f]{64}  [^\r\n]+\n", line) is not None for line in lines)

    public_files = (
        release.ROOT / "CENSUS.md",
        release.ROOT / "research/census/census.csv",
        release.ROOT / "research/census/filings_snapshot.csv",
        release.ROOT / "research/census/missing_json_scan.csv",
        release.ROOT / "research/census/conversion_control.json",
        archive,
    )
    expected_lines = [
        f"{release.sha256(path)}  {path.name}\n".encode("ascii") for path in public_files
    ]
    assert lines == expected_lines
