"""Are the zero-yield documents correct abstentions or missed extractions?

Twelve of nineteen `strong` filings produced facts in the smoke run; seven
produced nothing. That number means two completely different things depending
on which of these it is, and the distinction cannot wait for a hand-labelled
gold set:

* **Correct abstention** — the scope-labelled tables in the document hold
  targets, trajectories and baselines rather than a reported current-period
  inventory. Extracting from them would publish a 2030 target as if it were an
  emissions figure. Silence is the right answer and the extractor is working.
* **Missed extraction** — the document does report a current-period figure in a
  table the extractor could have read, and recall is the problem.

The test uses the semantic tables already recoverable from block XPaths
(:func:`esrsdata.extract.tables.detect_tables`) and classifies each
scope-labelled row by what its *column headers* say. A row whose headers are all
future years, reduction percentages or target language is a target row. A row
with a header naming the reporting period, or with no year headers at all, is a
candidate inventory row.

    python scripts/diagnose_zero_yield.py
"""

from __future__ import annotations

import argparse
import re
import zipfile
from pathlib import Path

import pandas as pd

from esrsdata.documents.segment import find_climate_region
from esrsdata.documents.xhtml import parse_report
from esrsdata.extract.tables import Table, detect_tables

SCOPE = re.compile(r"\bscope\s*[123]\b", re.I)
#: A number that could be an emissions or energy quantity. Deliberately loose;
#: precision comes from the header classification, not from this.
QUANTITY = re.compile(r"^[\s(]*[\d][\d\s.,  ]{2,}[\s)]*$")
PERCENT = re.compile(r"%")
YEAR = re.compile(r"\b(19|20)\d{2}\b")

#: Header words that mark a column as a target or a trajectory rather than a
#: reported figure. Multilingual because the corpus is.
TARGET_WORDS = re.compile(
    r"cible|objectif|target|ziel|obiettivo|trajectoir|scenario|scénario|"
    r"r[ée]duc|reduction|senkung|riduzione|baseline|r[ée]f[ée]rence|"
    r"d[ée]part|ambition|goal",
    re.I,
)


def _is_quantity(text: str) -> bool:
    return bool(QUANTITY.match(text)) and not PERCENT.search(text)


def classify_row(table: Table, row_index: int) -> str:
    """Classify a scope-labelled row as ``target``, ``inventory`` or ``bare``."""
    row = table.rows[row_index]
    header = table.rows[0] if table.rows else None
    header_text = header.text if header and header is not row else ""

    if TARGET_WORDS.search(header_text) or TARGET_WORDS.search(row.text):
        return "target"
    # A header made mostly of distinct years is a trajectory across years.
    years = set(YEAR.findall(header_text))
    if len(years) >= 3:
        return "target"
    return "inventory" if any(_is_quantity(c.text) for c in row.cells) else "bare"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--documents", default="data/documents.parquet")
    parser.add_argument("--sections", default="data/sections.parquet")
    parser.add_argument("--facts", default="data/evaluation/rules_smoke.parquet")
    args = parser.parse_args()

    documents = pd.read_parquet(Path(args.documents))
    sections = pd.read_parquet(Path(args.sections))[["filing_id", "content"]]
    facts = pd.read_parquet(Path(args.facts))
    produced = set(facts["filing_id"])

    merged = documents.merge(sections, on="filing_id")
    strong = merged[merged["content"] == "strong"]

    header = f"{'entity':<32}{'ctry':<5}{'facts':>6}{'rows':>6}{'target':>8}{'inv':>6}{'bare':>6}"
    print(header)
    print("-" * len(header))

    totals = {"target": 0, "inventory": 0, "bare": 0}
    suspects: list[tuple[str, int]] = []

    for _, document in strong.iterrows():
        with zipfile.ZipFile(document["path"]) as archive:
            parsed = parse_report(archive.read(document["member"] or ""))
        region = find_climate_region(parsed)
        tables = detect_tables(parsed, region)

        counts = {"target": 0, "inventory": 0, "bare": 0}
        for table in tables:
            for index, row in enumerate(table.rows):
                if index == 0 or not SCOPE.search(row.text):
                    continue
                counts[classify_row(table, index)] += 1

        has_facts = document["filing_id"] in produced
        for key in totals:
            totals[key] += counts[key]
        if not has_facts and counts["inventory"]:
            suspects.append((str(document["entity_name"]), counts["inventory"]))

        print(
            f"{str(document['entity_name'])[:31]:<32}{document['country']:<5}"
            f"{('yes' if has_facts else '-'):>6}"
            f"{sum(counts.values()):>6}{counts['target']:>8}{counts['inventory']:>6}{counts['bare']:>6}"
        )

    print("-" * len(header))
    print(
        f"{'TOTAL':<43}{sum(totals.values()):>6}{totals['target']:>8}"
        f"{totals['inventory']:>6}{totals['bare']:>6}"
    )

    print("\nVerdict for the zero-yield filings")
    if suspects:
        print("  Candidate MISSES — produced no facts yet contain scope rows whose headers")
        print("  do not read as targets:")
        for name, n in sorted(suspects, key=lambda s: -s[1]):
            print(f"    {name[:44]:<46} {n} candidate inventory row(s)")
        print("\n  These are where recall work should start. Read them by hand before")
        print("  changing any rule: a candidate row is not proof of a reported figure.")
    else:
        print("  Every zero-yield filing's scope rows classify as targets or bare.")
        print("  The silence is correct behaviour, not missing recall.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
