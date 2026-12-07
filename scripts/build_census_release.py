"""Build a deterministic, source-report-free census release archive.

The archive is deliberately allow-listed. It contains measurements, the
platform snapshot, detector controls, fixtures and enough project code to run
the offline verifier. It can never discover or include the local document
cache by walking the repository.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "dist" / ("esrs-namespace-census-filings-xbrl-org-2026-07-28-v1.0.0.zip")
ARCHIVE_ROOT = "esrs-namespace-census-1.0.0"
ZIP_TIMESTAMP = (2026, 7, 28, 0, 0, 0)

EXPLICIT_FILES = (
    "CENSUS.md",
    "LICENSE",
    "README.md",
    "pyproject.toml",
    "uv.lock",
    "scripts/build_census_release.py",
    "scripts/verify_census.py",
    "research/census/DATA-LICENSE.txt",
    "research/census/census.csv",
    "research/census/census.log",
    "research/census/filings_snapshot.csv",
    "research/census/missing_json_scan.csv",
    "research/census/conversion_control.json",
    "research/census/scan.py",
    "research/census/scan_json.py",
    "research/census/scan_missing_json.py",
    "research/census/control_conversion.py",
    "research/census/control_test.py",
    "research/census/fixtures/unknown-taxonomy-control.xbrl",
    "research/census/fixtures/unknown-taxonomy-control.xsd",
    "research/census/fixtures/xbrl-instance-control.xsd",
)
FORBIDDEN_SUFFIXES = frozenset({".pdf", ".html", ".xhtml", ".xbrl", ".zip", ".xbri"})
ALLOWED_SOURCE_SUFFIXES = frozenset({".json", ".py"})
SYNTHETIC_XBRL = "research/census/fixtures/unknown-taxonomy-control.xbrl"
SOURCE_REPORT_MAGIC = (b"%PDF-", b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def source_report_reason(path: Path) -> str | None:
    """Return why *path* resembles a source report, or ``None`` if it does not."""
    relative = path.relative_to(ROOT).as_posix()
    suffix = path.suffix.casefold()
    if suffix in FORBIDDEN_SUFFIXES and relative != SYNTHETIC_XBRL:
        return f"forbidden suffix {suffix}"
    with path.open("rb") as handle:
        header = handle.read(8)
    if any(header.startswith(magic) for magic in SOURCE_REPORT_MAGIC):
        return "source-report archive or PDF signature"
    return None


def verify_archive(archive_path: Path, files: list[Path]) -> None:
    """Verify archive membership, CRCs and bytes against the reviewed inputs."""
    expected = {
        f"{ARCHIVE_ROOT}/{path.relative_to(ROOT).as_posix()}": sha256(path) for path in files
    }
    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError("release archive contains duplicate names")
        if set(names) != set(expected):
            raise ValueError("release archive membership differs from the reviewed file set")
        if corrupt := archive.testzip():
            raise ValueError(f"release archive has a corrupt entry: {corrupt}")
        for name, expected_hash in expected.items():
            actual_hash = hashlib.sha256(archive.read(name)).hexdigest()
            if actual_hash != expected_hash:
                raise ValueError(f"release archive byte mismatch: {name}")


def release_files() -> list[Path]:
    paths = [ROOT / relative for relative in EXPLICIT_FILES]
    paths.extend(
        path
        for path in (ROOT / "src" / "esrsdata").rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"
    )
    unique = sorted(set(paths), key=lambda path: path.relative_to(ROOT).as_posix())
    missing = [str(path) for path in unique if not path.is_file()]
    if missing:
        raise FileNotFoundError(f"release inputs are missing: {missing}")
    symlinks = [str(path) for path in unique if path.is_symlink()]
    if symlinks:
        raise ValueError(f"release symlinks are forbidden: {symlinks}")
    unexpected_source_files = [
        str(path)
        for path in unique
        if path.relative_to(ROOT).parts[:2] == ("src", "esrsdata")
        and path.suffix.casefold() not in ALLOWED_SOURCE_SUFFIXES
    ]
    if unexpected_source_files:
        raise ValueError(f"unexpected files below src/esrsdata: {unexpected_source_files}")
    report_like = [
        f"{path}: {reason}" for path in unique if (reason := source_report_reason(path)) is not None
    ]
    if report_like:
        raise ValueError(f"source-document-like files are forbidden: {report_like}")
    return unique


def build(output: Path) -> dict[str, object]:
    files = release_files()
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    try:
        with zipfile.ZipFile(
            temporary,
            mode="w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=9,
        ) as archive:
            archive.comment = b"esrsdata census release 1.0.0; no source reports"
            for path in files:
                relative = path.relative_to(ROOT).as_posix()
                info = zipfile.ZipInfo(f"{ARCHIVE_ROOT}/{relative}", ZIP_TIMESTAMP)
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(info, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
        temporary.replace(output)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    verify_archive(output, files)

    public_files = [
        ROOT / "CENSUS.md",
        ROOT / "research/census/census.csv",
        ROOT / "research/census/filings_snapshot.csv",
        ROOT / "research/census/missing_json_scan.csv",
        ROOT / "research/census/conversion_control.json",
        output,
    ]
    manifest = output.parent / "SHA256SUMS.txt"
    manifest_text = "".join(f"{sha256(path)}  {path.name}\n" for path in public_files)
    manifest_bytes = manifest_text.encode("ascii")
    manifest.write_bytes(manifest_bytes)
    if manifest.read_bytes() != manifest_bytes:
        raise ValueError("release manifest verification failed")
    source_reports_included = any(source_report_reason(path) is not None for path in files)
    return {
        "archive": str(output),
        "archive_bytes": output.stat().st_size,
        "archive_sha256": sha256(output),
        "files_in_archive": len(files),
        "manifest": str(manifest),
        "archive_verified": True,
        "manifest_verified": True,
        "source_reports_included": source_reports_included,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    print(json.dumps(build(args.output.resolve()), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
