from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import esrsdata

logger = logging.getLogger(__name__)


def _progress(done: int, total: int) -> None:
    print(f"\r  harvested {done:,} / {total:,}", end="", file=sys.stderr, flush=True)


def _cmd_search(args: argparse.Namespace) -> int:
    if not args.quiet:
        print("  harvesting...", end="", file=sys.stderr, flush=True)
    frame = esrsdata.search(
        country=args.country,
        fiscal_year=args.fy,
        entity_name=args.name,
        source=args.source,
        limit=args.limit,
        progress=None if args.quiet else _progress,
    )
    print(f"\r{len(frame):,} filings", " " * 20, file=sys.stderr)

    if frame.empty:
        print("No filings found matching the criteria.", file=sys.stderr)

    if args.output:
        out = Path(args.output)
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            if out.suffix == ".csv":
                frame.to_csv(out, index=False)
            else:
                frame.to_parquet(out, index=False)
            print(f"wrote {out}", file=sys.stderr)
        except OSError as exc:
            logger.error("Failed to write search index", exc_info=exc)
            print(f"Could not write search results to {out}: {exc}", file=sys.stderr)
            return 1
    elif not frame.empty:
        columns = [
            "entity_identifier",
            "entity_name",
            "country",
            "fiscal_year",
            "fiscal_period_end",
        ]
        print(frame[columns].to_string(max_rows=40))
    return 0
