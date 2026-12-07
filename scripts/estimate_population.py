"""Estimate what share of CSRD-window ESEF filings carry a sustainability statement.

This is the number the whole project rests on. A namespace census established
that no filing is ESRS-tagged, which makes the extraction problem real, but it
said nothing about how many filings contain a statement to extract *from*. The
answer decides whether the dataset has a few hundred rows or a few hundred
thousand.

**Why a sample and not a census.** Answering exhaustively means downloading every
CSRD-window filing, which is on the order of 200 GB. A random sample answers the
same question to a stated precision for a couple of percent of the bytes.

**Why the cheap method was rejected.** Scanning raw bytes with a size cap looks
attractive and fails twice, measured against 25 known documents: the first marker
appears anywhere from 9% to 98% of the way into a file, so a 30 MB cap catches
only 83% of positives and is biased against large documents; and raw-byte
matching produces false positives, firing inside base64 blobs and script content
on two filings whose visible text contains no marker at all. Documents have to be
parsed, so they have to be fetched.

    python scripts/estimate_population.py --size 200

**One limit to state whenever this number is quoted:** it measures whether the
*ESEF XHTML* carries the statement. A filer that files ESEF for the financial
statements and publishes its sustainability statement as a separate PDF counts as
a negative here, correctly for the XPath-provenance pipeline and incorrectly as a
statement about CSRD compliance.
"""

from __future__ import annotations

import argparse
import math
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from esrsdata.corpus import fetch_documents
from esrsdata.documents.segment import triage
from esrsdata.documents.xhtml import parse_report

NON_EEA = ("UA", "GB")


def wilson_interval(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval: behaves sensibly for proportions near 0 and 1.

    The normal approximation would give a symmetric interval that can run below
    zero, which is exactly the regime this estimate may land in.
    """
    if total == 0:
        return (0.0, 0.0)
    p = successes / total
    denominator = 1 + z**2 / total
    centre = (p + z**2 / (2 * total)) / denominator
    margin = z * math.sqrt(p * (1 - p) / total + z**2 / (4 * total**2)) / denominator
    return (max(0.0, centre - margin), min(1.0, centre + margin))


def csrd_window(index: pd.DataFrame, min_fiscal_year: int) -> pd.DataFrame:
    return index[
        (index["fiscal_year"] >= min_fiscal_year)
        & (~index["country"].isin(NON_EEA))
        & index["package_url"].notna()
        & index["sha256_reported"].notna()
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", default="data/index.parquet")
    parser.add_argument("--size", type=int, default=200)
    parser.add_argument("--fy-from", type=int, default=2024)
    parser.add_argument("--seed", type=int, default=20260728, help="fixed for reproducibility")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("-o", "--output", default="data/population.parquet")
    args = parser.parse_args()

    index = pd.read_parquet(Path(args.index))
    population = csrd_window(index, args.fy_from)
    print(f"population: {len(population):,} filings, FY{args.fy_from}+, EEA, with a package")
    print(f"countries:  {population['country'].nunique()}")

    size = min(args.size, len(population))
    sample = population.sample(n=size, random_state=np.random.default_rng(args.seed))
    print(f"sample:     {size} filings (seed {args.seed})\n")

    documents, failures = fetch_documents(
        sample,
        max_workers=args.workers,
        progress=lambda done, total: print(f"\r  fetched {done}/{total}", end="", flush=True),
    )
    print(f"\nfetched {len(documents)}, failed {len(failures)}")

    rows = []
    for position, document in enumerate(documents, start=1):
        try:
            with zipfile.ZipFile(document.path) as archive:
                parsed = parse_report(archive.read(document.member or ""))
            verdict = triage(parsed)
            chars = len(parsed.text)
        except (zipfile.BadZipFile, KeyError, ValueError) as exc:
            verdict, chars = f"unreadable: {type(exc).__name__}", 0
        rows.append(
            {
                "filing_id": document.filing_id,
                "entity_name": document.entity_name,
                "country": document.country,
                "fiscal_year": document.fiscal_year,
                "sha256": document.sha256,
                "bytes": document.path.stat().st_size,
                "text_chars": chars,
                "content": verdict,
            }
        )
        print(f"\r  parsed {position}/{len(documents)}", end="", flush=True)

    frame = pd.DataFrame(rows)
    print("\n")

    readable = frame[frame["content"].isin(["strong", "weak", "none"])]
    counts = readable["content"].value_counts()
    strong = int(counts.get("strong", 0))
    any_content = strong + int(counts.get("weak", 0))
    n = len(readable)

    print(f"of {n} readable filings in the sample:")
    for level, description in (
        ("strong", "names a Scope; emissions figures expected"),
        ("weak", "cites ESRS E1, never names a Scope"),
        ("none", "no marker at all"),
    ):
        count = int(counts.get(level, 0))
        print(f"  {level:<7} {count:>4}  {count / max(n, 1):>6.1%}  {description}")

    low, high = wilson_interval(strong, n)
    print(f"\nshare carrying extractable emissions content: {strong / max(n, 1):.1%}")
    print(f"  95% Wilson interval: {low:.1%} to {high:.1%}")
    print(
        f"  implied population of {len(population):,}: "
        f"{low * len(population):,.0f} to {high * len(population):,.0f} filings"
    )

    low_any, high_any = wilson_interval(any_content, n)
    print(
        f"\nshare with any ESRS engagement: {any_content / max(n, 1):.1%} "
        f"({low_any:.1%} to {high_any:.1%})"
    )

    print("\nBy country (descriptive only - the sample is not stratified):")
    by_country = readable.groupby("country")["content"].agg(
        n="size", strong=lambda s: (s == "strong").sum()
    )
    for country, row in by_country.sort_values("n", ascending=False).head(12).iterrows():
        print(f"  {country}  {int(row['strong']):>3}/{int(row['n']):<3}")

    print(f"\ntotal bytes fetched: {frame['bytes'].sum() / 1e9:,.2f} GB")
    print("\nCaveat to quote with this number: it measures whether the ESEF XHTML")
    print("carries the statement. Filers who publish it as a separate PDF count as")
    print("negatives - correct for an XPath-provenance pipeline, wrong as a claim")
    print("about CSRD compliance.")

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(out, index=False)
    print(f"\nwrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
