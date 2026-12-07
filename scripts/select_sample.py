"""Choose the working sample the gold set and the first extractor are built on.

Two properties matter, and the obvious selection gets both wrong.

**Spread across countries.** An extractor tuned on one jurisdiction looks
excellent until it meets another's number formatting, and that failure is
silent: a thousands separator read as a decimal point yields a plausible number,
not an error. Stratifying by country makes it surface in week one.

**Companies large enough to have a sustainability statement at all.** CSRD's
first wave is large public-interest entities. A micro-cap filing is still a
valid ESEF document and contains nothing to extract, so a gold set built from
the most recent filings per country would measure an extractor against reports
that have no answers in them.

The registry publishes no company-size field, so package size stands in for it:
a large annual report is a report with a management report and a sustainability
statement in it. That is a proxy for *document substance*, which is what the
extractor actually needs, rather than for company size as such. Sizes come from
HEAD requests, so the selection costs one small request per candidate.

    python scripts/select_sample.py --size 25 -o data/sample.parquet
"""

from __future__ import annotations

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pandas as pd

from esrsdata._http import user_agent

#: Non-EEA feeds carried by the same registry. Out of scope for CSRD, and they
#: would otherwise dominate any sample by sheer volume.
NON_EEA = ("UA", "GB")

#: How many candidates per country to measure before picking the largest.
CANDIDATES_PER_COUNTRY = 12


def _content_length(client: httpx.Client, url: str) -> int:
    try:
        response = client.head(url)
        response.raise_for_status()
        return int(response.headers.get("content-length", 0))
    except (httpx.HTTPError, ValueError):
        return 0


def measure_sizes(urls: list[str], workers: int = 4) -> dict[str, int]:
    sizes = []
    total = len(urls)
    with (
        httpx.Client(
            timeout=60, follow_redirects=True, headers={"User-Agent": user_agent()}
        ) as client,
        ThreadPoolExecutor(max_workers=workers) as pool,
    ):
        try:
            for position, size in enumerate(
                pool.map(lambda url: _content_length(client, url), urls), start=1
            ):
                sizes.append(size)
                print(f"\r  probed {position}/{total}", end="", flush=True, file=sys.stderr)
        except KeyboardInterrupt:
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    print(file=sys.stderr)
    return dict(zip(urls, sizes, strict=True))


def select(frame: pd.DataFrame, size: int, fiscal_year: int, *, probe: bool = True) -> pd.DataFrame:
    candidates = frame[
        (frame["fiscal_year"] == fiscal_year)
        & (~frame["country"].isin(NON_EEA))
        & frame["package_url"].notna()
        & frame["sha256_reported"].notna()
    ].copy()

    # One filing per entity. The same company appears repeatedly across periods
    # and amendments, and labelling the same report twice buys nothing.
    candidates = candidates.sort_values("date_added", ascending=False).drop_duplicates(
        subset="entity_identifier", keep="first"
    )

    if probe:
        shortlist = (
            candidates.sort_values(["country", "date_added"], ascending=[True, False])
            .groupby("country", group_keys=False)
            .head(CANDIDATES_PER_COUNTRY)
        )
        print(f"probing {len(shortlist)} candidate packages for size...")
        sizes = measure_sizes(shortlist["package_url"].tolist())
        candidates = shortlist.copy()
        candidates["package_bytes"] = candidates["package_url"].map(sizes).fillna(0).astype("int64")
        order_within_country = ["package_bytes", "date_added"]
        ascending = [False, False]
    else:
        candidates["package_bytes"] = pd.NA
        order_within_country = ["date_added"]
        ascending = [False]

    # Round-robin: rank within each country, then take rank 0 from every
    # country, then rank 1, and so on, so the sample spans every jurisdiction
    # available before it takes a second filing from any of them.
    candidates = candidates.sort_values(
        ["country", *order_within_country], ascending=[True, *ascending]
    )
    candidates["rank_in_country"] = candidates.groupby("country").cumcount()
    ordered = candidates.sort_values(["rank_in_country", "package_bytes"], ascending=[True, False])
    return ordered.head(size).drop(columns="rank_in_country").reset_index(drop=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", default="data/index.parquet")
    parser.add_argument("--size", type=int, default=25)
    parser.add_argument("--fy", type=int, default=2025)
    parser.add_argument("--no-probe", action="store_true", help="skip the HEAD size probe")
    parser.add_argument("-o", "--output", default="data/sample.parquet")
    args = parser.parse_args()

    frame = pd.read_parquet(Path(args.index))
    sample = select(frame, args.size, args.fy, probe=not args.no_probe)

    total_mb = sample["package_bytes"].sum() / 1e6 if sample["package_bytes"].notna().any() else 0
    print(
        f"\n{len(sample)} filings, {sample['country'].nunique()} countries, {total_mb:,.0f} MB to download"
    )
    display = sample[["entity_name", "country", "fiscal_period_end", "package_bytes"]].copy()
    display["package_bytes"] = display["package_bytes"].map(
        lambda n: f"{n / 1e6:,.1f} MB" if n else "?"
    )
    print(display.to_string())

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    sample.to_parquet(out, index=False)
    print(f"\nwrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
