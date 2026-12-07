"""Report where the climate section sits in each fetched document.

This is the deliverable that says whether the corpus is workable at all: for
every filing, does it carry a sustainability statement, and if so which slice of
it does the extractor need to read.

    python scripts/locate_sections.py
"""

from __future__ import annotations

import argparse
import zipfile
from pathlib import Path

import pandas as pd

from esrsdata.documents.segment import find_climate_region, marker_hits, triage
from esrsdata.documents.xhtml import parse_report


def _region_has_scope(row: dict[str, object]) -> bool:
    return any(bool(row.get(f"region_marker_scope_{n}")) for n in (1, 2, 3))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--documents", default="data/documents.parquet")
    parser.add_argument("-o", "--output", default="data/sections.parquet")
    args = parser.parse_args()

    documents = pd.read_parquet(Path(args.documents)).sort_values(["country", "entity_name"])
    rows = []

    header = (
        f"{'entity':<34}{'ctry':<5}{'text MB':>8}{'region':>15}{'share':>7} {'triage':<7} markers"
    )
    print(header)
    print("-" * len(header))

    for _, document in documents.iterrows():
        with zipfile.ZipFile(document["path"]) as archive:
            parsed = parse_report(archive.read(document["member"]))

        content = triage(parsed)
        region = find_climate_region(parsed) if content != "none" else None
        text_mb = len(parsed.text) / 1e6

        if region is None:
            print(
                f"{document['entity_name'][:33]:<34}{document['country']:<5}{text_mb:>8.1f}"
                f"{'-':>15}   {content:<7} -"
            )
        else:
            share = region.length / max(len(parsed.text), 1)
            present = ", ".join(name for name, count in region.markers.items() if count)
            print(
                f"{document['entity_name'][:33]:<34}{document['country']:<5}{text_mb:>8.1f}"
                f"{region.length:>12,} ch{share:>6.1%} {content:<7} {present}"
            )

        rows.append(
            {
                "filing_id": document["filing_id"],
                "entity_name": document["entity_name"],
                "country": document["country"],
                "sha256": document["sha256"],
                "text_chars": len(parsed.text),
                "blocks": len(parsed.blocks),
                "content": content,
                "region_start": region.start if region else None,
                "region_end": region.end if region else None,
                "region_score": region.score if region else None,
                **{f"marker_{name}": count for name, count in marker_hits(parsed.text).items()},
                **{
                    f"region_marker_{name}": count
                    for name, count in (region.markers if region else {}).items()
                },
            }
        )

    frame = pd.DataFrame(rows)
    counts = frame["content"].value_counts()
    print(f"\ntriage over {len(frame)} filings:")
    print(
        f"  strong  {counts.get('strong', 0):>3}  names a Scope; emissions figures expected - gold-set material"
    )
    print(
        f"  weak    {counts.get('weak', 0):>3}  cites ESRS E1 but never names a Scope; may report no emissions"
    )
    print(f"  none    {counts.get('none', 0):>3}  no marker at all; below the CSRD threshold")
    print("\nOnly 'strong' filings belong in the gold set. Scoring zero on the others is")
    print("correct behaviour, and averaging them into recall understates the extractor.")

    # Invariant: if a filing names a Scope anywhere, the region chosen for it
    # must be the part that does. Violating this means the extractor would be
    # pointed at a disclosure index instead of the emissions table.
    strayed = [
        row["entity_name"]
        for row in rows
        if row["content"] == "strong"
        and row["region_start"] is not None
        and not _region_has_scope(row)
    ]
    if strayed:
        print(f"\nWARNING: region misses every Scope reference for: {', '.join(strayed)}")

    with_region = frame[frame["region_end"].notna()]
    if len(with_region):
        reduction = 1 - (
            (with_region["region_end"] - with_region["region_start"]).sum()
            / with_region["text_chars"].sum()
        )
        print(
            f"\nSectioning discards {reduction:.1%} of the text an extractor would otherwise read."
        )

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(out, index=False)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
