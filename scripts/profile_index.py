"""Profile the harvested filing index.

Every claim this project makes about its own data - coverage, holes, how often
the registry contradicts itself - should be a measurement someone can re-run,
not a sentence in a README. This script is that measurement.

    python scripts/profile_index.py data/index.parquet
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

# Counts published by the registry itself, used as a regression check: if these
# drift, either the harvest is broken or the registry changed, and both are news.
EXPECTED_COUNTRY_COUNTS = {
    "DK": 2126,
    "FR": 1176,
    "IT": 872,
    "DE": 0,
    "IE": 0,
}


def section(title: str) -> None:
    print(f"\n{title}\n{'-' * len(title)}")


def main(path: str = "data/index.parquet") -> int:
    frame = pd.read_parquet(Path(path))
    total = len(frame)
    print(f"{total:,} filings from {frame['source'].iloc[0]}")

    section("Coverage by country (top 20)")
    counts = frame["country"].value_counts()
    for country, count in counts.head(20).items():
        print(f"  {country}  {count:>6,}")
    missing = [c for c in ("DE", "IE") if c not in counts.index]
    print(f"  absent entirely: {', '.join(missing) if missing else 'none'}")

    section("Regression check against published counts")
    for country, expected in EXPECTED_COUNTRY_COUNTS.items():
        actual = int(counts.get(country, 0))
        verdict = "ok" if actual == expected else "CHANGED"
        print(f"  {country}  expected {expected:>6,}  actual {actual:>6,}  {verdict}")

    section("Does the registry agree with itself about periods?")
    # The claim under test: the period_end attribute disagrees with the dates
    # encoded in the filenames the registry serves. Measure it rather than
    # repeat it.
    has_both = frame[frame["period_end_package"].notna() & frame["period_end_reported"].notna()]
    disagree = has_both[has_both["period_end_package"] != has_both["period_end_reported"]]
    print(f"  filings with both a package date and a reported date: {len(has_both):,}")
    print(
        f"  of those, the two disagree: {len(disagree):,} ({len(disagree) / max(len(has_both), 1):.2%})"
    )
    if len(disagree):
        delta_years = (
            pd.to_datetime(disagree["period_end_reported"]).dt.year
            - pd.to_datetime(disagree["period_end_package"]).dt.year
        )
        print("  size of the disagreement, in years (reported minus package):")
        for years, count in delta_years.value_counts().sort_index().items():
            print(f"    {years:+d}  {count:>6,}")
    print(f"  rows where all available dates agree: {frame['period_dates_agree'].sum():,}")
    print("  which candidate was used:")
    for source, count in frame["period_source"].value_counts().items():
        print(f"    {source:<9} {count:>6,}")

    section("Entity identifiers")
    for scheme, count in frame["entity_id_scheme"].value_counts().items():
        print(f"  {scheme:<6} {count:>6,}")
    print(f"  distinct entities: {frame['entity_identifier'].nunique():,}")

    section("What can actually be fetched")
    with_package = frame["package_url"].notna().sum()
    print(f"  with a downloadable package: {with_package:,} ({with_package / total:.1%})")
    print(f"  report URL only:             {total - with_package:,}")
    print(f"  with a declared sha256:      {frame['sha256_reported'].notna().sum():,}")

    section("Fiscal years (labelled by the year the period mostly falls in)")
    years = frame["fiscal_year"].value_counts().sort_index()
    for year, count in years.tail(8).items():
        print(f"  {year}  {count:>6,}")

    section("The corpus this project can work with today")
    # EEA scope: exclude the two non-EEA feeds that dominate the raw count.
    eea = frame[~frame["country"].isin(["UA", "GB"])]
    recent = eea[eea["fiscal_year"] >= 2024]
    print(f"  EEA filings (excluding UA and GB): {len(eea):,}")
    print(f"  of those, FY2024 or later:         {len(recent):,}")
    print(f"  FY2025 specifically:               {(eea['fiscal_year'] == 2025).sum():,}")
    print(
        f"  FY2025 with a package to download: {(eea[eea['fiscal_year'] == 2025]['package_url'].notna()).sum():,}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:]))
