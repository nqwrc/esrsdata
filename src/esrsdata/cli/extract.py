from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import esrsdata

logger = logging.getLogger(__name__)


def _cmd_extract(args: argparse.Namespace) -> int:
    import pandas as pd

    documents_path = Path(args.documents)
    try:
        if documents_path.suffix == ".csv":
            documents_frame = pd.read_csv(documents_path)
        else:
            documents_frame = pd.read_parquet(documents_path)
    except Exception as exc:
        logger.error("Failed to read document manifest", exc_info=exc)
        print(f"Could not read document manifest '{args.documents}': {exc}", file=sys.stderr)
        return 1

    if args.limit:
        documents_frame = documents_frame.head(args.limit)

    try:
        documents = [
            esrsdata.Document(
                filing_id=row["filing_id"],
                entity_identifier=row.get("entity_identifier"),
                entity_name=row.get("entity_name"),
                country=row.get("country"),
                fiscal_year=row.get("fiscal_year"),
                fiscal_period_end=row.get("fiscal_period_end")
                if "fiscal_period_end" in row
                else None,
                source_url=row["source_url"],
                sha256=row["sha256"],
                verified=row["verified"],
                path=Path(row["path"]),
                kind=row["kind"],
                member=row.get("member") if isinstance(row.get("member"), str) else None,
            )
            for _, row in documents_frame.iterrows()
        ]
    except KeyError as exc:
        logger.error("Document manifest is missing required columns", exc_info=exc)
        print(f"Document manifest is missing required columns: {exc}", file=sys.stderr)
        return 1

    def _extract_progress(done: int, total: int) -> None:
        print(f"\r  extracted {done:,} / {total:,}", end="", file=sys.stderr, flush=True)

    if not args.quiet:
        print("  extracting...", end="", file=sys.stderr, flush=True)
    facts = esrsdata.extract(
        documents,
        progress=None if args.quiet else _extract_progress,
    )
    # extract() keeps per-document failures in the frame's attrs rather than
    # raising; a run that reports "12 facts" while three reports were unreadable
    # is exactly the silent drop the fetch command refuses to make.
    failures = facts.attrs.get("failures", [])
    print(
        f"\r{len(facts):,} facts extracted, {len(failures):,} failures", " " * 20, file=sys.stderr
    )
    for failure in failures[:20]:
        print(f"  FAILED {failure.source_url}: {failure.reason}", file=sys.stderr)

    if args.output:
        out = Path(args.output)
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            if out.suffix == ".csv":
                facts.to_csv(out, index=False)
            else:
                facts.to_parquet(out, index=False)
            print(f"wrote {out}", file=sys.stderr)
        except OSError as exc:
            logger.error("Failed to write extracted facts", exc_info=exc)
            print(f"Could not write extracted facts to {out}: {exc}", file=sys.stderr)
            return 1
    elif not facts.empty:
        print(facts.to_string(max_rows=40))
    else:
        print("No facts extracted.", file=sys.stderr)
    return 0 if not failures else 1
