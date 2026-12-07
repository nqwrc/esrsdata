"""Make a blind copy of the worksheet for a second reader.

`evaluate_gold --require-independent-review` refuses ``review_status: single``,
which is exactly what one annotator working alone produces. Nothing in this
repository produced anything else, so with that check on the fifty finished rows
would validate and still be unscorable. This is the missing half.

**What independent means here.** The second reader annotates a copy with every
label removed, and never sees the first reading. That is not ceremony: a reader
shown an existing answer confirms it. The project already refuses to let the
extractor propose and a human confirm, for the same reason and in the same
words - confirmation anchors on the proposal and accepts wrong answers, and the
bias survives disclosure. A second reading that is not blind measures agreement
with a suggestion, not agreement between two readings.

**Blanking reuses `annotate_gold.blank`.** One definition of what a label is,
not two: `WRITABLE` is the audited list that the revert path also trusts, so a
column added to the worksheet later cannot be cleared in one place and leak in
the other. Filing identity, hashes and climate-region offsets are worksheet
metadata and are copied through untouched - the two readings have to be about
the same documents or the comparison means nothing.

**Row order carries the sample.** The contract requires 8-10 filings and the
full concept universe on each, so a copy cannot be a subset - all fifty rows are
present. But a reader working top to bottom through the original order would
spend their first twenty rows inside four filings, and an agreement rate from
four filings is not an agreement rate for the set. The copy is therefore
interleaved: concepts are shuffled within each filing under a fixed seed, then
taken one filing at a time in rotation. Twenty rows in worksheet order then
touch all ten filings. Nothing is hidden and nothing is required - a reader who
does all fifty gets the same set either way.

    python scripts/prepare_review.py data/evaluation/fy2024_2025_gold_working.csv \
        data/evaluation/fy2024_2025_gold_reader_b.csv

Then the second reader runs `annotate_gold.py` against the copy under their own
name, and `compare_readings.py` reports what the two readings agree on.
"""

from __future__ import annotations

import argparse
import csv
import random
import sys
from collections import defaultdict
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.annotate_gold import WRITABLE, blank, write_rows
from scripts.evaluate_gold import (
    GOLD_COLUMNS,
    GoldEvaluationError,
    read_csv_rows,
    validate_gold_rows,
)

#: Fixed so two people preparing the copy get the same file. Printed on every
#: run, because a seed nobody can see is not reproducible in practice.
SEED = 20260808


def interleave(rows: list[dict[str, str]], seed: int) -> list[dict[str, str]]:
    """Rotate through the filings so an early stop still spans the set.

    Filings keep their first-appearance order, which makes the result a
    deterministic function of the input and the seed alone. Only the concept
    order inside each filing is shuffled - enough that the first pass is not
    fifty rows of ``scope1``, without pretending the sample is random in a way
    the caller might over-read.
    """
    by_filing: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        by_filing[row["filing_id"]].append(row)

    generator = random.Random(seed)
    for filing_rows in by_filing.values():
        generator.shuffle(filing_rows)

    ordered: list[dict[str, str]] = []
    groups = list(by_filing.values())
    for position in range(max(len(group) for group in groups)):
        for group in groups:
            if position < len(group):
                ordered.append(group[position])
    return ordered


def already_started(path: Path) -> bool:
    """Whether a copy at this path already carries somebody's work."""
    if not path.exists():
        return False
    try:
        existing = read_csv_rows(path, GOLD_COLUMNS)
    except (GoldEvaluationError, OSError, csv.Error):
        # Unreadable is not empty. Refuse rather than guess.
        return True
    return any(row["label_status"].strip() for row in existing)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("worksheet", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument(
        "--force",
        action="store_true",
        help="overwrite an output that already carries labels",
    )
    args = parser.parse_args()

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")

    try:
        rows = read_csv_rows(args.worksheet, GOLD_COLUMNS)
    except (GoldEvaluationError, OSError, csv.Error) as exc:
        parser.exit(2, f"cannot read {args.worksheet}: {exc}\n")

    # Refusing here is the whole safety story of this script: the output is
    # where a second reader's hours live, and it is not recoverable from the
    # gold set. `--force` exists so the refusal can be overridden deliberately.
    if already_started(args.output) and not args.force:
        parser.exit(
            2,
            f"{args.output} already carries labels; refusing to overwrite. "
            "Use --force if that is really what you want.\n",
        )

    labelled = sum(1 for row in rows if row["label_status"].strip())
    copy = [dict(row) for row in rows]
    for row in copy:
        blank(row)
    copy = interleave(copy, args.seed)

    try:
        validate_gold_rows(copy, allow_incomplete=True)
    except GoldEvaluationError as exc:
        parser.exit(2, f"the blank copy does not validate: {exc}\n")

    # Belt and braces over `blank`: prove no label survived the copy, rather
    # than trust that WRITABLE still lists everything a label is made of.
    leaked = sorted({column for row in copy for column in WRITABLE if row[column].strip()})
    if leaked:
        parser.exit(2, f"blanking left content in {leaked}; refusing to write\n")

    write_rows(args.output, copy)

    filings = len({row["filing_id"] for row in copy})
    print(f"wrote {args.output}")
    print(f"  {len(copy)} rows across {filings} filings, every label removed")
    print(f"  interleaved one filing at a time, seed {args.seed}")
    print(f"  the source worksheet has {labelled} labelled row(s); none was copied")
    print()
    print("Give the second reader the copy and docs/annotator-onboarding.md.")
    print("They must not be shown the original worksheet, and they run:")
    print(f'  annotate_gold.py {args.output} --annotator "Their Name"')
    print("Twenty rows is enough to state an agreement rate; in this order they")
    print(f"span all {filings} filings.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
