"""Command line entry point."""

from __future__ import annotations

import argparse
import logging
import sys

import esrsdata
from esrsdata.corpus import DEFAULT_CACHE_DIR
from esrsdata.sources import SOURCES

from .extract import _cmd_extract
from .fetch import _cmd_fetch
from .search import _cmd_search
from .sources import _cmd_sources
from .types import _fiscal_year, _iso_country, _positive_int

logger = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="esrsdata",
        description="Tidy, provenance-carrying datasets from European CSRD/ESRS sustainability statements.",
        epilog="""
examples:
  esrsdata sources
  esrsdata search --country IT --fy 2025 -o data/index.parquet
  esrsdata fetch -i data/index.parquet -o data/documents.parquet
  esrsdata extract -i data/documents.parquet -o data/facts.parquet
""",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"esrsdata {esrsdata.__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    search = sub.add_parser(
        "search",
        help="harvest the filing index",
        description="Harvest the filing index from registries.",
        epilog="""
examples:
  esrsdata search --country IT --fy 2025
  esrsdata search -o data/index.parquet
""",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    search.add_argument(
        "--country", action="append", type=_iso_country, help="ISO 3166-1 alpha-2; repeatable"
    )
    search.add_argument("--fy", action="append", type=_fiscal_year, help="fiscal year; repeatable")
    search.add_argument("--name", help="filter by entity name (case-insensitive substring)")
    search.add_argument(
        "--source",
        default=esrsdata.DEFAULT_SOURCE,
        choices=sorted(SOURCES),
        help=f"registry to query (default: {esrsdata.DEFAULT_SOURCE})",
    )
    search.add_argument("--limit", type=_positive_int, help="maximum number of filings to return")
    search.add_argument("-o", "--output", help="write to .parquet or .csv instead of stdout")
    search.add_argument("-q", "--quiet", action="store_true", help="suppress progress on stderr")
    search.set_defaults(func=_cmd_search)

    fetch = sub.add_parser(
        "fetch",
        help="download filings into the local cache",
        description="Download filings from the index into the local cache.",
        epilog="""
examples:
  esrsdata fetch -i data/index.parquet -o data/documents.parquet
""",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    fetch.add_argument("-i", "--index", required=True, help="parquet written by `search -o`")
    fetch.add_argument("--limit", type=_positive_int, help="maximum number of filings to fetch")
    fetch.add_argument(
        "--workers",
        type=_positive_int,
        help="number of concurrent downloads (default: up to 4, based on ESRSDATA_MAX_WORKERS)",
    )
    fetch.add_argument("--cache-dir", help=f"cache directory path (default: {DEFAULT_CACHE_DIR})")
    fetch.add_argument(
        "-o", "--output", help="write the document manifest here to .parquet or .csv"
    )
    fetch.add_argument("-q", "--quiet", action="store_true", help="suppress progress on stderr")
    fetch.set_defaults(func=_cmd_fetch)

    extract = sub.add_parser(
        "extract",
        help="extract data from local documents",
        description="Extract ESRS facts from downloaded documents.",
        epilog="""
examples:
  esrsdata extract -i data/documents.parquet -o data/facts.parquet
""",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    extract.add_argument("-i", "--documents", required=True, help="parquet written by `fetch -o`")
    extract.add_argument(
        "--limit", type=_positive_int, help="maximum number of documents to process"
    )
    extract.add_argument("-o", "--output", help="write to .parquet or .csv instead of stdout")
    extract.add_argument("-q", "--quiet", action="store_true", help="suppress progress on stderr")
    extract.set_defaults(func=_cmd_extract)

    sources = sub.add_parser(
        "sources",
        help="list registries and their licence status",
        description="List supported registries and their licence status.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sources.add_argument("-o", "--output", help="write to .json or .csv instead of stdout")
    sources.set_defaults(func=_cmd_sources)

    help_cmd = sub.add_parser(
        "help",
        help="show this help message and exit",
        description="Show help for the CLI or a specific subcommand.",
    )
    help_cmd.add_argument(
        "topic",
        nargs="?",
        choices=[*list(sub.choices.keys()), "help"],
        help="the subcommand to get help for",
    )

    try:
        args = parser.parse_args(argv)
        if args.command == "help":
            if args.topic:
                parser.parse_args([args.topic, "--help"])
            else:
                parser.print_help()
            return 0
        result: int = args.func(args)
        return result
    except KeyboardInterrupt:
        print("\nInterrupted by user", file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
