"""Score parser mechanics against the cached pre-CSRD OSF annotations.

This is deliberately not an extractor accuracy benchmark.  The upstream node
has no licence, the filings span 2015-2023, four of the 40 Scope rows lack a
complete primary value/unit pair, and the two annotators disagree on several
rows.  The useful question is narrower: can a parser preserve a reported value,
normalise its magnitude, and emit the expected canonical unit?

Predictions must contain:

``data_point_id,company_year,value,unit,value_reported,unit_reported``

Only the 40 rows whose description names Scope 1, 2, or 3 are considered.  The
36 complete primary value/unit pairs are scored.  The upstream project's README
designates ``manual_validation_set.csv`` as the primary validation file; this
script does not treat that designation as adjudication.

    python scripts/evaluate_mechanics.py data/evaluation/mechanics_predictions.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.prepare_evaluation_data import (
    DEFAULT_CACHE_DIR,
    MAIN_COLUMNS,
    SCOPE_PATTERN,
    EvaluationDataError,
    is_present,
)

PREDICTION_COLUMNS = (
    "data_point_id",
    "company_year",
    "value",
    "unit",
    "value_reported",
    "unit_reported",
)


class MechanicsEvaluationError(RuntimeError):
    """The reference or prediction frame cannot be scored safely."""


def _read_rows(path: Path, required: tuple[str, ...]) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = tuple(reader.fieldnames or ())
        missing = [name for name in required if name not in fields]
        if missing:
            raise MechanicsEvaluationError(f"{path} is missing columns: {missing}")
        rows: list[dict[str, str]] = []
        for line_number, raw in enumerate(reader, start=2):
            if None in raw or any(value is None for value in raw.values()):
                raise MechanicsEvaluationError(f"{path}:{line_number} is not rectangular")
            rows.append({str(key): str(value) for key, value in raw.items()})
    return rows


def parse_normalised_decimal(value: str) -> Decimal:
    """Parse the upstream's normalised US-style number representation."""
    cleaned = (
        value.strip().replace("\u00a0", "").replace("\u202f", "").replace(" ", "").replace(",", "")
    )
    negative = cleaned.startswith("(") and cleaned.endswith(")")
    if negative:
        cleaned = f"-{cleaned[1:-1]}"
    if not cleaned:
        raise MechanicsEvaluationError("empty normalised numeric value")
    try:
        return Decimal(cleaned)
    except InvalidOperation as exc:
        raise MechanicsEvaluationError(f"invalid normalised numeric value {value!r}") from exc


def canonical_unit(value: str) -> str:
    """Map spelling aliases to the mechanics contract's canonical unit."""
    compact = re.sub(r"[\s._-]+", "", value.strip().casefold())
    aliases = {
        "tco2e": "tCO2e",
        "tco2eq": "tCO2e",
        "tonneco2e": "tCO2e",
        "tonnesco2e": "tCO2e",
        "metrictonneco2e": "tCO2e",
        "metrictonnesco2e": "tCO2e",
    }
    return aliases.get(compact, value.strip())


def _row_key(row: dict[str, str]) -> tuple[str, str]:
    return (row["data_point_id"], row["company_year"])


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def score_mechanics(
    reference_rows: list[dict[str, str]],
    prediction_rows: list[dict[str, str]],
) -> dict[str, object]:
    """Return aggregate mechanics scores without reproducing source rows."""
    scope_rows = [
        row for row in reference_rows if SCOPE_PATTERN.search(row["data_point_description"])
    ]
    if len(scope_rows) != 40:
        raise MechanicsEvaluationError(
            f"expected 40 Scope reference rows in the pinned snapshot, found {len(scope_rows)}"
        )

    reference_by_key = {_row_key(row): row for row in scope_rows}
    if len(reference_by_key) != len(scope_rows):
        raise MechanicsEvaluationError("Scope reference keys are not unique")

    predictions_by_key: dict[tuple[str, str], dict[str, str]] = {}
    for row in prediction_rows:
        key = _row_key(row)
        if key in predictions_by_key:
            raise MechanicsEvaluationError(f"duplicate prediction key: {key!r}")
        predictions_by_key[key] = row

    unknown = set(predictions_by_key) - set(reference_by_key)
    if unknown:
        raise MechanicsEvaluationError(
            f"{len(unknown)} prediction keys are outside the 40-row Scope mechanics set"
        )

    scorable = {
        key: row
        for key, row in reference_by_key.items()
        if is_present(row["value"]) and is_present(row["unit"])
    }
    reported = {
        key: row
        for key, row in reference_by_key.items()
        if is_present(row["value_reported"]) and is_present(row["unit_reported"])
    }

    matched = set(scorable) & set(predictions_by_key)
    value_correct = 0
    unit_correct = 0
    fact_correct = 0
    for key in matched:
        expected = scorable[key]
        predicted = predictions_by_key[key]
        same_value = parse_normalised_decimal(predicted["value"]) == parse_normalised_decimal(
            expected["value"]
        )
        same_unit = canonical_unit(predicted["unit"]) == canonical_unit(expected["unit"])
        value_correct += same_value
        unit_correct += same_unit
        fact_correct += same_value and same_unit

    reported_correct = 0
    for key, expected in reported.items():
        reported_prediction = predictions_by_key.get(key)
        if reported_prediction is None:
            continue
        reported_correct += (
            reported_prediction["value_reported"].strip() == expected["value_reported"].strip()
            and reported_prediction["unit_reported"].strip() == expected["unit_reported"].strip()
        )

    return {
        "classification": "parser mechanics only; not a CSRD extractor accuracy claim",
        "scope_reference_rows": len(reference_by_key),
        "scorable_normalised_rows": len(scorable),
        "unscorable_reference_rows": len(reference_by_key) - len(scorable),
        "prediction_rows": len(predictions_by_key),
        "matched_scorable_keys": len(matched),
        "coverage": _ratio(len(matched), len(scorable)),
        "value_correct": value_correct,
        "value_accuracy": _ratio(value_correct, len(scorable)),
        "value_accuracy_on_matched": _ratio(value_correct, len(matched)),
        "unit_correct": unit_correct,
        "unit_accuracy": _ratio(unit_correct, len(scorable)),
        "unit_accuracy_on_matched": _ratio(unit_correct, len(matched)),
        "normalised_fact_correct": fact_correct,
        "normalised_fact_accuracy": _ratio(fact_correct, len(scorable)),
        "normalised_fact_accuracy_on_matched": _ratio(fact_correct, len(matched)),
        "reported_pair_reference_rows": len(reported),
        "reported_pair_correct": reported_correct,
        "reported_pair_accuracy": _ratio(reported_correct, len(reported)),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("predictions", type=Path)
    parser.add_argument(
        "--reference",
        type=Path,
        default=DEFAULT_CACHE_DIR / "manual_validation_set.csv",
    )
    parser.add_argument("--output", type=Path, help="optional aggregate JSON output")
    args = parser.parse_args()

    try:
        reference = _read_rows(args.reference, MAIN_COLUMNS)
        predictions = _read_rows(args.predictions, PREDICTION_COLUMNS)
        scores = score_mechanics(reference, predictions)
    except (MechanicsEvaluationError, EvaluationDataError, OSError, csv.Error) as exc:
        parser.exit(2, f"mechanics evaluation error: {exc}\n")

    rendered = json.dumps(scores, indent=2, sort_keys=True)
    print(rendered)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
