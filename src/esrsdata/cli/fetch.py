from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import esrsdata

logger = logging.getLogger(__name__)


def _cmd_fetch(args: argparse.Namespace) -> int:
    import pandas as pd

    index_path = Path(args.index)
    try:
        if index_path.suffix == ".csv":
            filings = pd.read_csv(index_path)
        else:
            filings = pd.read_parquet(index_path)
    except Exception as exc:
        logger.error("Failed to read index file", exc_info=exc)
        print(f"Could not read index file '{args.index}': {exc}", file=sys.stderr)
        return 1

    if args.limit:
        filings = filings.head(args.limit)

    def _fetch_progress(done: int, total: int) -> None:
        print(f"\r  fetched {done:,} / {total:,}", end="", file=sys.stderr, flush=True)

    if not args.quiet:
        print("  fetching...", end="", file=sys.stderr, flush=True)
    documents, failures = esrsdata.fetch(
        filings,
        cache_dir=args.cache_dir,
        max_workers=args.workers,
        progress=None if args.quiet else _fetch_progress,
    )
    print(f"\r{len(documents):,} documents, {len(failures):,} failures", " " * 20, file=sys.stderr)
    if not (documents or failures):
        print("No documents fetched.", file=sys.stderr)

    verified = sum(1 for doc in documents if doc.verified)
    print(f"hash-verified: {verified:,} / {len(documents):,}", file=sys.stderr)
    if documents and verified < len(documents):
        # Unverified documents are usable but weaker evidence, and silence here
        # is how a corpus ends up unverifiable without anyone noticing.
        print(
            f"WARNING: {len(documents) - verified:,} document(s) could not be checked against a "
            "registry digest. Anything published from them should say so.",
            file=sys.stderr,
        )
    for failure in failures[:20]:
        print(f"  FAILED {failure.filing_id}: {failure.reason}", file=sys.stderr)

    if args.output:
        out = Path(args.output)
        frame = esrsdata.documents_frame(documents)
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            if out.suffix == ".csv":
                frame.to_csv(out, index=False)
            else:
                frame.to_parquet(out, index=False)
            print(f"wrote {out}", file=sys.stderr)
        except OSError as exc:
            logger.error("Failed to write document manifest", exc_info=exc)
            print(f"Could not write document manifest to {out}: {exc}", file=sys.stderr)
            return 1
    return 0 if not failures else 1
