"""Recompute the gold worksheet's climate-region offsets after a parser change.

``region_start`` and ``region_end`` are character offsets into the parsed
document, so anything that changes how the document is parsed moves them. The
2026-08-07 encoding fix did exactly that: four of the ten filings had been
decoded as ISO-8859-1, and reading them correctly shifted Floridienne's region
by eleven thousand characters. A stale window is not a cosmetic problem - the
annotator browses it, so a shifted one can simply not contain the table.

XPaths are structural and do not move, which is why rows already labelled still
verify. The offsets are metadata for finding things, and they are what this
refreshes.

Two rules make it safe to run:

* **A labelled row's filing is never rewritten.** Its metadata described the
  document as it was read when the human made the judgement, and silently
  restating it would break that correspondence. Such a filing is reported and
  left alone, for a person to decide.
* Nothing else in the row is touched, and a filing whose region is unchanged is
  not rewritten at all.

This is the only tool in the project that can modify the gold worksheet with no
human at a prompt, so the decision is kept in :func:`plan` - pure, and tested
against the guard directly rather than through the file system.

    python scripts/refresh_regions.py data/evaluation/fy2024_2025_gold_working.csv
"""

from __future__ import annotations

import argparse
import csv
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

from esrsdata.documents import find_climate_region, parse_report

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.annotate_gold import write_rows
from scripts.evaluate_gold import (
    GOLD_COLUMNS,
    GoldEvaluationError,
    document_records,
    read_csv_rows,
    read_report,
)

#: The only columns this tool may write. Everything else in a row - the filing's
#: identity, its hashes, the concept - is untouchable here.
WRITABLE = ("region_start", "region_end")


@dataclass(frozen=True)
class Change:
    """One filing whose recomputed region differs from the stored one."""

    filing: str
    name: str
    stored: tuple[str, str]
    fresh: tuple[str, str]
    labelled: int

    @property
    def protected(self) -> bool:
        """Whether a human has already judged against the stored offsets."""
        return self.labelled > 0


def plan(
    rows: list[dict[str, str]],
    regions: dict[str, tuple[str, str]],
) -> list[Change]:
    """Which filings moved, and which of those carry labels.

    Pure on purpose. ``regions`` is what the parser says now, keyed by
    ``filing_id``; a filing missing from it is one that could not be parsed and
    is simply not considered. Deciding here rather than inside the I/O loop is
    what lets the guard be tested without a corpus.
    """
    by_filing: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        by_filing.setdefault(row["filing_id"], []).append(row)

    changes: list[Change] = []
    for filing, filing_rows in by_filing.items():
        fresh = regions.get(filing)
        if fresh is None:
            continue
        stored = (filing_rows[0]["region_start"], filing_rows[0]["region_end"])
        if stored == fresh:
            continue
        changes.append(
            Change(
                filing=filing,
                name=filing_rows[0]["entity_name"][:28],
                stored=stored,
                fresh=fresh,
                labelled=sum(1 for row in filing_rows if row["label_status"].strip()),
            )
        )
    return changes


def apply_plan(rows: list[dict[str, str]], changes: list[Change]) -> int:
    """Write the unprotected changes into ``rows``; return how many filings moved."""
    moving = {change.filing: change.fresh for change in changes if not change.protected}
    for row in rows:
        fresh = moving.get(row["filing_id"])
        if fresh is not None:
            row["region_start"], row["region_end"] = fresh
    return len(moving)


def current_regions(
    rows: list[dict[str, str]],
    records: dict[str, dict[str, object]],
) -> dict[str, tuple[str, str]]:
    """Reparse each filing and report where its climate region sits now."""
    regions: dict[str, tuple[str, str]] = {}
    for row in rows:
        filing = row["filing_id"]
        if filing in regions:
            continue
        record = records.get(filing)
        if record is None:
            print(f"{filing}: absent from the document index")
            continue
        try:
            region = find_climate_region(parse_report(read_report(record)[0]))
        except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
            print(f"{filing}: cannot parse: {exc}")
            continue
        if region is None:
            print(f"{filing}: no climate region found now; leaving the stored one alone")
            continue
        regions[filing] = (str(region.start), str(region.end))
    return regions


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("worksheet", type=Path)
    parser.add_argument("--documents", type=Path, default=Path("data/documents.parquet"))
    parser.add_argument("--apply", action="store_true", help="write; otherwise report only")
    args = parser.parse_args()

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")

    try:
        rows = read_csv_rows(args.worksheet, GOLD_COLUMNS)
        records = document_records(args.documents)
    except (GoldEvaluationError, OSError, csv.Error) as exc:
        parser.exit(2, f"refresh error: {exc}\n")

    changes = plan(rows, current_regions(rows, records))
    for change in changes:
        if change.protected:
            print(
                f"{change.name}: region moved {change.stored} -> {change.fresh} but "
                f"{change.labelled} row(s) are already labelled. NOT rewritten - the stored "
                f"offsets describe the document as it was read when the human judged it."
            )
        else:
            print(f"{change.name}: {change.stored} -> {change.fresh}")

    movable = [change for change in changes if not change.protected]
    protected = len(changes) - len(movable)
    if args.apply and movable:
        apply_plan(rows, changes)
        write_rows(args.worksheet, rows)
        print(f"\nrewrote {len(movable)} filing(s).")
    elif movable:
        print(f"\n{len(movable)} filing(s) would change; re-run with --apply to write.")
    else:
        print("\nevery region that can be refreshed is current.")
    if protected:
        print(f"{protected} filing(s) left alone because they carry labels.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
