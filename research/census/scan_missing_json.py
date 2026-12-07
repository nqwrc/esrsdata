"""Byte-scan every CSRD-window package that has no xBRL-JSON rendition.

The source packages remain in the user's content-addressed cache and are never
written to this repository. The committed output contains measurements and
hash/URL pointers only.

    python research/census/scan_missing_json.py
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pandas as pd

from esrsdata.corpus.store import CorpusStore

HERE = Path(__file__).resolve().parent
DEFAULT_INDEX = HERE / "filings_snapshot.csv"
DEFAULT_OUTPUT = HERE / "missing_json_scan.csv"
DEFAULT_CACHE = Path.home() / ".cache" / "esrsdata"
WINDOW_START = pd.Timestamp("2024-01-01")
CHUNK_SIZE = 1 << 20
OVERLAP = 1 << 16

# These are the archived Pass-1 literals. ``vsme`` is retained as a loose
# diagnostic but is not by itself a taxonomy hit: it occurs in base64 font data.
LITERALS: dict[str, bytes] = {
    "xbrl_efrag_org": b"xbrl.efrag.org",
    "xmlns_esrs": b"xmlns:esrs",
    "esrs_cor": b"esrs_cor",
    "esrs_corporate": b"esrscorporate",
    "xmlns_efrag": b"xmlns:efrag",
    "vsme_loose": b"vsme",
    "efrag_org_taxonomy": b"efrag.org/taxonomy",
    "esrs_slash": b"/esrs/",
}
STRONG_LITERAL_NAMES = tuple(name for name in LITERALS if name != "vsme_loose")

# These patterns widen the byte detector beyond known EFRAG URI conventions.
# They catch any namespace binding or schemaRef containing efrag/esrs/vsme,
# regardless of prefix or host. Length caps make chunked matching bounded.
STRUCTURED = {
    "target_namespace_binding": re.compile(
        rb"""xmlns(?::[a-z_][\w.-]*)?\s*=\s*["'][^"']{0,4096}
             (?:efrag|esrs|vsme)[^"']{0,4096}["']""",
        re.IGNORECASE | re.VERBOSE,
    ),
    "target_schema_ref": re.compile(
        rb"""<(?:[a-z_][\w.-]*:)?schemaref\b[^>]{0,8192}
             (?:efrag|esrs|vsme)[^>]{0,8192}>""",
        re.IGNORECASE | re.VERBOSE,
    ),
}

FIELDS = [
    "filing_id",
    "entity_id",
    "entity_name",
    "country",
    "period_end",
    "package_url",
    "expected_sha256",
    "fetched_sha256",
    "fetch_status",
    "fetched_bytes",
    "scanned_at_utc",
    "archive_members",
    "report_members",
    "uncompressed_bytes_scanned",
    *LITERALS,
    *STRUCTURED,
    "marker_members",
    "result",
    "error",
]


def _optional(value: object) -> str:
    return "" if value is None or pd.isna(value) else str(value)


def select_population(index_path: Path) -> pd.DataFrame:
    index = pd.read_csv(index_path, dtype={"id": str, "entity_id": str})
    periods = pd.to_datetime(index["period_end"], errors="coerce")
    no_json = index["json_url"].isna() | index["json_url"].astype(str).eq("")
    return index[no_json & periods.ge(WINDOW_START) & index["country"].ne("UA")].copy()


def _count_new_literal(data: bytes, pattern: bytes, old_prefix: int) -> int:
    count = 0
    start = 0
    while True:
        found = data.find(pattern, start)
        if found < 0:
            return count
        if found + len(pattern) > old_prefix:
            count += 1
        start = found + 1


def _scan_member(handle) -> tuple[int, dict[str, int]]:
    counts = {name: 0 for name in (*LITERALS, *STRUCTURED)}
    tail = b""
    scanned = 0
    while chunk := handle.read(CHUNK_SIZE):
        scanned += len(chunk)
        data = (tail + chunk).lower()
        boundary = len(tail)
        for name, literal in LITERALS.items():
            counts[name] += _count_new_literal(data, literal, boundary)
        for name, pattern in STRUCTURED.items():
            counts[name] += sum(match.end() > boundary for match in pattern.finditer(data))
        tail = data[-OVERLAP:]
    return scanned, counts


def scan_archive(path: Path) -> dict[str, object]:
    totals = {name: 0 for name in (*LITERALS, *STRUCTURED)}
    marker_members: set[str] = set()
    members = 0
    reports = 0
    scanned = 0
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            members += 1
            if info.filename.lower().endswith((".xhtml", ".html", ".htm")):
                reports += 1
            with archive.open(info) as handle:
                member_bytes, counts = _scan_member(handle)
            scanned += member_bytes
            if any(counts[name] for name in STRONG_LITERAL_NAMES) or any(
                counts[name] for name in STRUCTURED
            ):
                marker_members.add(info.filename)
            for name, count in counts.items():
                totals[name] += count
    taxonomy_hit = any(totals[name] for name in STRONG_LITERAL_NAMES) or any(
        totals[name] for name in STRUCTURED
    )
    return {
        "archive_members": members,
        "report_members": reports,
        "uncompressed_bytes_scanned": scanned,
        **totals,
        "marker_members": ";".join(sorted(marker_members)),
        "result": "marker_hit" if taxonomy_hit else "clean",
    }


def scan_one(row: pd.Series, store: CorpusStore, client: httpx.Client) -> dict[str, object]:
    filing_id = str(row["id"])
    url = _optional(row.get("package_url"))
    expected = _optional(row.get("sha256_reported")).lower()
    record: dict[str, object] = {field: "" for field in FIELDS}
    record.update(
        {
            "filing_id": filing_id,
            "entity_id": _optional(row.get("entity_id")),
            "entity_name": _optional(row.get("entity_name")),
            "country": _optional(row.get("country")),
            "period_end": _optional(row.get("period_end")),
            "package_url": url,
            "expected_sha256": expected,
            "scanned_at_utc": datetime.now(UTC).isoformat(),
        }
    )
    if not url:
        record.update(result="error", error="no package_url")
        return record
    if not expected:
        record.update(result="error", error="no registry SHA-256 for package")
        return record

    suffix = Path(url).suffix.lower()
    was_cached = store.contains(expected, suffix)
    try:
        blob = store.fetch(
            client,
            url,
            expected_sha256=expected,
            suffix=suffix,
            rehash_cached=True,
        )
        record.update(
            {
                "fetched_sha256": blob.sha256,
                "fetch_status": "cache_verified" if was_cached else "downloaded_2xx_verified",
                "fetched_bytes": blob.size,
            }
        )
        record.update(scan_archive(blob.path))
    except (httpx.HTTPError, OSError, zipfile.BadZipFile, ValueError) as exc:
        record.update(
            result="error",
            error=f"{type(exc).__name__}: {str(exc)[:500]}",
        )
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--expected-count", type=int, default=14)
    parser.add_argument("--timeout", type=float, default=300.0)
    args = parser.parse_args()

    population = select_population(args.index).sort_values(
        ["country", "period_end", "id"]
    )
    if len(population) != args.expected_count:
        raise SystemExit(
            f"population drift: selected {len(population)} filings, "
            f"expected {args.expected_count}"
        )

    user_agent = os.environ.get(
        "ESRSDATA_USER_AGENT",
        "esrsdata-census/1.0 (missing xBRL-JSON audit)",
    )
    store = CorpusStore(args.cache_dir)
    records = []
    with httpx.Client(
        timeout=args.timeout,
        follow_redirects=True,
        headers={"User-Agent": user_agent},
    ) as client:
        for position, (_, row) in enumerate(population.iterrows(), start=1):
            record = scan_one(row, store, client)
            records.append(record)
            print(
                f"{position:>2}/{len(population)} {record['filing_id']} "
                f"{record['result']} {record['fetch_status']} {record['error']}"
            )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_suffix(args.output.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(records)
    temporary.replace(args.output)

    clean = sum(record["result"] == "clean" for record in records)
    errors = sum(record["result"] == "error" for record in records)
    hits = sum(record["result"] == "marker_hit" for record in records)
    print(f"summary clean={clean} marker_hit={hits} error={errors}")
    return 0 if clean == len(records) else 1


if __name__ == "__main__":
    raise SystemExit(main())
