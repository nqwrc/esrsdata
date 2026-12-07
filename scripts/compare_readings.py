"""Compare two independent readings of the gold set, and record the agreement.

The counterpart to `prepare_review.py`. One reader labelled the worksheet; a
second reader labelled a blind copy. This says how often they agree, on which
rows they do not, and - with ``--apply`` - marks the agreeing rows reviewed so
`evaluate_gold.require_independent_review` (``--require-independent-review``) accepts them.

**It never decides who is right.** A disagreement is printed with both readings
side by side and nothing else. Choosing between them is adjudication, it is a
human judgement, and a program that made it would be writing its own reading
into the set that exists to measure programs. This is the same rule
`audit_gold` follows when it flags a row without saying what the answer should
have been, and for the same reason.

**What counts as agreement.** The reported figure and whether it is there at
all:

* ``label_status`` must match - one reader finding a number where the other
  found none is a disagreement, and an important one, because the absences are
  what measure false positives;
* on a present row, the canonical ``value`` must match numerically and the
  canonical ``unit`` must match exactly.

**What does not count.** Two readers can anchor different blocks that carry the
same figure - one the cell, one the label row, and in PDF-derived filings a
number is frequently its own block. Requiring identical XPaths would
manufacture disagreements about provenance mechanics while the two readers agree
completely about the answer. Differing anchors are reported as an observation,
never as a conflict.

    python scripts/compare_readings.py \
        data/evaluation/fy2024_2025_gold_working.csv \
        data/evaluation/fy2024_2025_gold_reader_b.csv

Exit is 1 when the readings disagree anywhere, so it can gate a commit.

**``--apply`` does not by itself unblock scoring.** It marks the rows the two
readers agree on. Rows the second reader did not reach stay ``single``, and
`require_independent_review` refuses those when the check is on, which is correct: a sample supports
an agreement *rate*, not a claim that every row was checked. The summary says
how many rows still stand between here and a scorable set.
"""

from __future__ import annotations

import argparse
import csv
import sys
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.annotate_gold import write_rows
from scripts.evaluate_gold import (
    GOLD_COLUMNS,
    GoldEvaluationError,
    read_csv_rows,
    validate_gold_rows,
)

#: Columns that must be identical across the two files for a row to be
#: comparable at all. If these differ the readings are about different
#: documents, and an agreement rate over them would be meaningless.
IDENTITY = ("filing_id", "concept_key", "report_sha256", "region_start", "region_end")


@dataclass(frozen=True)
class Comparison:
    filing: str
    concept: str
    agree: bool
    first: str
    second: str
    same_anchor: bool


def _number(text: str) -> Decimal | None:
    try:
        return Decimal(text.strip())
    except (InvalidOperation, ArithmeticError):
        return None


def describe(row: dict[str, str]) -> str:
    """One reader's answer, as short as it can be without losing the point."""
    status = row["label_status"].strip()
    if status != "present":
        return status or "unlabelled"
    return f"{row['value'].strip()} {row['unit'].strip()}"


def agrees(first: dict[str, str], second: dict[str, str]) -> bool:
    """Whether two readings report the same answer."""
    if first["label_status"].strip() != second["label_status"].strip():
        return False
    if first["label_status"].strip() != "present":
        return True
    if first["unit"].strip() != second["unit"].strip():
        return False
    # Numeric, not textual: 80604.7 and 80604.70 are the same reading, and a
    # difference in trailing zeros is a transcription habit rather than a
    # disagreement about the figure.
    left, right = _number(first["value"]), _number(second["value"])
    if left is None or right is None:
        return False
    return left == right


def compare(
    first_rows: list[dict[str, str]],
    second_rows: list[dict[str, str]],
) -> tuple[list[Comparison], list[str]]:
    """Compare the rows both readers labelled. Returns ``(comparisons, faults)``."""
    faults: list[str] = []
    first_by_key = {(row["filing_id"], row["concept_key"]): row for row in first_rows}
    second_by_key = {(row["filing_id"], row["concept_key"]): row for row in second_rows}

    missing = sorted(set(first_by_key) - set(second_by_key))
    extra = sorted(set(second_by_key) - set(first_by_key))
    for filing, concept in missing:
        faults.append(f"{filing} {concept}: absent from the second reading")
    for filing, concept in extra:
        faults.append(f"{filing} {concept}: absent from the first reading")

    comparisons: list[Comparison] = []
    for key in sorted(set(first_by_key) & set(second_by_key)):
        first, second = first_by_key[key], second_by_key[key]
        differing = [column for column in IDENTITY if first[column] != second[column]]
        if differing:
            faults.append(f"{key[0]} {key[1]}: the two files disagree on {differing}")
            continue
        if not (first["label_status"].strip() and second["label_status"].strip()):
            continue
        comparisons.append(
            Comparison(
                filing=first["entity_name"][:26],
                concept=first["concept_key"],
                agree=agrees(first, second),
                first=describe(first),
                second=describe(second),
                same_anchor=first["xpath"].strip() == second["xpath"].strip(),
            )
        )
    return comparisons, faults


def apply_review(
    rows: list[dict[str, str]],
    second_rows: list[dict[str, str]],
    reviewer: str,
) -> int:
    """Mark the agreeing rows reviewed. Returns how many were changed.

    Only ``review_status`` and ``reviewer`` are written, and only where the two
    readings agree. No value, unit, anchor or snippet is ever touched: an
    agreeing second reading confirms the first, it does not replace it, and a
    disagreeing one is left alone for a human to adjudicate.
    """
    second_by_key = {(row["filing_id"], row["concept_key"]): row for row in second_rows}
    changed = 0
    for row in rows:
        second = second_by_key.get((row["filing_id"], row["concept_key"]))
        if second is None or not second["label_status"].strip():
            continue
        if not row["label_status"].strip() or not agrees(row, second):
            continue
        if row["review_status"].strip() == "reviewed" and row["reviewer"].strip() == reviewer:
            continue
        row["review_status"] = "reviewed"
        row["reviewer"] = reviewer
        changed += 1
    return changed


def sole_annotator(rows: list[dict[str, str]]) -> str | None:
    """The one name labelling these rows, or ``None`` if it is not exactly one."""
    names = {row["annotator"].strip() for row in rows if row["label_status"].strip()}
    names.discard("")
    return names.pop() if len(names) == 1 else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("worksheet", type=Path)
    parser.add_argument("second", type=Path)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="mark the agreeing rows reviewed in the first worksheet",
    )
    args = parser.parse_args()

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")

    try:
        first_rows = read_csv_rows(args.worksheet, GOLD_COLUMNS)
        second_rows = read_csv_rows(args.second, GOLD_COLUMNS)
    except (GoldEvaluationError, OSError, csv.Error) as exc:
        parser.exit(2, f"cannot read the worksheets: {exc}\n")

    comparisons, faults = compare(first_rows, second_rows)
    for fault in faults:
        print(f"FAULT  {fault}")
    if faults:
        print("\nthe two files are not comparable; nothing was written.")
        return 2

    if not comparisons:
        print("no row is labelled in both readings yet; nothing to compare.")
        return 0

    disagreements = [item for item in comparisons if not item.agree]
    for item in disagreements:
        print(f"\nDIFFER  {item.filing}  {item.concept}")
        print(f"  first reading   {item.first}")
        print(f"  second reading  {item.second}")
    if disagreements:
        # Said once, plainly, where it cannot be missed.
        print("\nWhich reading is right is not stated here and must not be guessed.")
        print("Open the document, decide, and record the outcome as 'adjudicated'.")

    agreed = len(comparisons) - len(disagreements)
    moved_anchor = sum(1 for item in comparisons if item.agree and not item.same_anchor)
    print(f"\n{len(comparisons)} row(s) labelled by both readers.")
    print(f"  agree     {agreed}")
    print(f"  differ    {len(disagreements)}")
    print(f"  agreement {agreed / len(comparisons):.0%}")
    if moved_anchor:
        print(
            f"  {moved_anchor} agreeing row(s) anchor different blocks - the same figure "
            "reached by different routes, not a disagreement"
        )

    if args.apply:
        reviewer = sole_annotator(second_rows)
        if reviewer is None:
            parser.exit(2, "\nthe second reading has no single annotator name; not applying\n")
        if reviewer == sole_annotator(first_rows):
            parser.exit(
                2,
                f"\nboth readings are signed {reviewer!r}; a reviewer must differ from "
                "the annotator, and this would defeat the check rather than satisfy it\n",
            )
        changed = apply_review(first_rows, second_rows, reviewer)
        try:
            validate_gold_rows(first_rows, allow_incomplete=True)
        except GoldEvaluationError as exc:
            parser.exit(2, f"\nrefusing to write, the result does not validate: {exc}\n")
        write_rows(args.worksheet, first_rows)
        print(f"\nmarked {changed} row(s) reviewed by {reviewer!r} in {args.worksheet}.")

    labelled = [row for row in first_rows if row["label_status"].strip()]
    unreviewed = [row for row in labelled if row["review_status"].strip() != "reviewed"]
    print(
        f"\n{len(labelled) - len(unreviewed)}/{len(labelled)} labelled row(s) now carry a "
        f"reviewer. Scoring needs every one of them:"
    )
    print(
        f"  {len(unreviewed)} row(s) are still 'single' or awaiting adjudication, and "
        "`--require-independent-review` refuses those."
    )
    return 1 if disagreements else 0


if __name__ == "__main__":
    raise SystemExit(main())
