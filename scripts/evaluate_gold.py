"""Validate and score the human-labelled FY2024/25 gold-set pilot.

The gold CSV is an explicit universe: each of the five headline concepts has
one row for every filing, labelled ``present`` or ``absent`` by a human.  This
allows both false positives and false negatives to be counted.  Present facts
must retain the reported representation and byte-anchored provenance.

Prediction CSV columns:

``filing_id,concept_key,period_end,value,unit,value_reported,unit_reported,``
``report_sha256,xpath,snippet``

Validate a working sheet (blank labels are allowed):

    python scripts/evaluate_gold.py data/evaluation/fy2024_2025_gold_working.csv \
        --validate-only --allow-incomplete

Score a completed sheet:

    python scripts/evaluate_gold.py tests/gold/fy2024_2025.csv predictions.csv \
        --documents data/documents.parquet
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import zipfile
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import cast

import pandas as pd

from esrsdata.documents.xhtml import normalise_text, parse_report

TARGET_CONCEPTS = (
    "scope1",
    "scope2_location",
    "scope2_market",
    "scope3",
    "energy_total",
)

GOLD_COLUMNS = (
    "filing_id",
    "entity_identifier",
    "entity_name",
    "country",
    "fiscal_year",
    "period_end",
    "source_url",
    "source_sha256",
    "report_sha256",
    "source_member",
    "triage",
    "region_start",
    "region_end",
    "concept_key",
    "label_status",
    "value",
    "unit",
    "value_reported",
    "unit_reported",
    "xpath",
    "snippet",
    "annotator",
    "review_status",
    "reviewer",
    "notes",
)

PREDICTION_COLUMNS = (
    "filing_id",
    "concept_key",
    "period_end",
    "value",
    "unit",
    "value_reported",
    "unit_reported",
    "report_sha256",
    "xpath",
    "snippet",
)

_HASH = re.compile(r"[0-9a-f]{64}")
_CANONICAL_NUMBER = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?")
#: The unit each concept must be normalised to. Public because the annotation
#: helper must offer exactly this and nothing else.
CANONICAL_UNITS = {
    "scope1": "tCO2e",
    "scope2_location": "tCO2e",
    "scope2_market": "tCO2e",
    "scope3": "tCO2e",
    "energy_total": "MWh",
}
_REVIEW_STATUSES = frozenset({"single", "reviewed", "adjudicated"})

#: How long a snippet may be. This is what makes "the gold set quotes, it does
#: not redistribute" true by construction rather than by intention.
#:
#: The snippet exists so a reader can re-derive a label instead of trusting it -
#: it is the difference between an evaluation contract and an assertion, and a
#: benchmark nobody can check is the defect this project criticises in others.
#: But a verbatim column is also the one place where source-report text could
#: quietly accumulate, and filings.xbrl.org publishes no open licence.
#:
#: Measured on the first ten labelled rows: median 16 characters, longest 55 -
#: ``Consommation totale d'energie MWh 118.097 71.444 91.673``, a label, a unit
#: and three figures. The bound sits an order of magnitude above that so it
#: never obstructs a real anchor, including a narrative disclosure in a filing
#: with no table. Tripping it means either a mis-anchored paragraph or a change
#: in what this column is for; both deserve a human, which is why it is an error
#: and not a truncation.
MAX_SNIPPET = 500


class GoldEvaluationError(RuntimeError):
    """The evaluation input violates the declared contract."""

    def __init__(self, messages: list[str] | str):
        self.messages = [messages] if isinstance(messages, str) else messages
        super().__init__("; ".join(self.messages))


def read_csv_rows(path: Path, required: tuple[str, ...]) -> list[dict[str, str]]:
    """Read a rectangular CSV and require, but do not overconstrain, columns."""
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = tuple(reader.fieldnames or ())
        missing = [name for name in required if name not in fields]
        if missing:
            raise GoldEvaluationError(f"{path} is missing columns: {missing}")
        rows: list[dict[str, str]] = []
        for line_number, raw in enumerate(reader, start=2):
            if None in raw or any(value is None for value in raw.values()):
                raise GoldEvaluationError(f"{path}:{line_number} is not rectangular")
            rows.append({str(key): str(value) for key, value in raw.items()})
    return rows


def parse_canonical_decimal(value: str) -> Decimal:
    """Require an ungrouped decimal so locale guesses cannot enter the gold set."""
    text = value.strip()
    if not _CANONICAL_NUMBER.fullmatch(text):
        raise GoldEvaluationError(
            f"normalised value {value!r} must be an ungrouped base-10 decimal"
        )
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise GoldEvaluationError(f"invalid normalised value {value!r}") from exc


def _row_key(row: dict[str, str]) -> tuple[str, str]:
    return (row["filing_id"], row["concept_key"])


def _is_hash(value: str) -> bool:
    return _HASH.fullmatch(value.strip()) is not None


def _metadata_signature(row: dict[str, str]) -> tuple[str, ...]:
    columns = (
        "entity_identifier",
        "entity_name",
        "country",
        "fiscal_year",
        "period_end",
        "source_url",
        "source_sha256",
        "report_sha256",
        "source_member",
        "triage",
        "region_start",
        "region_end",
    )
    return tuple(row[column] for column in columns)


def validate_gold_rows(
    rows: list[dict[str, str]],
    *,
    allow_incomplete: bool = False,
) -> None:
    """Validate scope, labels, review state, and provenance declarations."""
    errors: list[str] = []
    if not rows:
        raise GoldEvaluationError("gold set has no rows")

    by_filing: dict[str, list[dict[str, str]]] = defaultdict(list)
    seen: set[tuple[str, str]] = set()
    for position, row in enumerate(rows, start=2):
        prefix = f"row {position}"
        key = _row_key(row)
        if key in seen:
            errors.append(f"{prefix}: duplicate (filing_id, concept_key) {key!r}")
        seen.add(key)
        by_filing[row["filing_id"]].append(row)

        if row["concept_key"] not in TARGET_CONCEPTS:
            errors.append(f"{prefix}: unknown concept_key {row['concept_key']!r}")
        if row["triage"] != "strong":
            errors.append(f"{prefix}: triage must be 'strong'")
        try:
            year = int(row["fiscal_year"])
            if year not in (2024, 2025):
                errors.append(f"{prefix}: fiscal_year must be 2024 or 2025")
        except ValueError:
            errors.append(f"{prefix}: fiscal_year is not an integer")
        try:
            date.fromisoformat(row["period_end"])
        except ValueError:
            errors.append(f"{prefix}: period_end must be YYYY-MM-DD")
        if not row["source_url"].startswith(("https://", "http://")):
            errors.append(f"{prefix}: source_url is not HTTP(S)")
        if not _is_hash(row["source_sha256"]):
            errors.append(f"{prefix}: source_sha256 is not a lowercase SHA-256")
        if not _is_hash(row["report_sha256"]):
            errors.append(f"{prefix}: report_sha256 is not a lowercase SHA-256")
        try:
            start = int(row["region_start"])
            end = int(row["region_end"])
            if start < 0 or end <= start:
                errors.append(f"{prefix}: invalid climate-region offsets")
        except ValueError:
            errors.append(f"{prefix}: climate-region offsets must be integers")

        status = row["label_status"].strip()
        if allow_incomplete and not status:
            continue
        if status not in {"present", "absent"}:
            errors.append(f"{prefix}: label_status must be 'present' or 'absent'")
            continue
        if not row["annotator"].strip():
            errors.append(f"{prefix}: annotator is required")
        review_status = row["review_status"].strip()
        if review_status not in _REVIEW_STATUSES:
            errors.append(f"{prefix}: review_status must be one of {sorted(_REVIEW_STATUSES)}")
        reviewer = row["reviewer"].strip()
        if review_status in {"reviewed", "adjudicated"}:
            if not reviewer:
                errors.append(f"{prefix}: reviewer is required for {review_status}")
            elif reviewer == row["annotator"].strip():
                errors.append(f"{prefix}: annotator and reviewer must differ")

        fact_columns = (
            "value",
            "unit",
            "value_reported",
            "unit_reported",
            "xpath",
            "snippet",
        )
        if status == "present":
            missing = [column for column in fact_columns if not row[column].strip()]
            if missing:
                errors.append(f"{prefix}: present fact is missing {missing}")
            else:
                try:
                    parse_canonical_decimal(row["value"])
                except GoldEvaluationError as exc:
                    errors.extend(f"{prefix}: {message}" for message in exc.messages)
                expected_unit = CANONICAL_UNITS.get(row["concept_key"])
                if expected_unit is not None and row["unit"] != expected_unit:
                    errors.append(
                        f"{prefix}: {row['concept_key']} canonical unit must be {expected_unit}"
                    )
                if not row["xpath"].startswith("/"):
                    errors.append(f"{prefix}: xpath must be absolute")
                if row["value_reported"] not in row["snippet"]:
                    errors.append(f"{prefix}: value_reported must be contained in snippet")
                if len(row["snippet"]) > MAX_SNIPPET:
                    errors.append(
                        f"{prefix}: snippet is {len(row['snippet'])} characters, over the "
                        f"{MAX_SNIPPET} the contract allows"
                    )
        elif any(row[column].strip() for column in fact_columns):
            errors.append(f"{prefix}: absent fact must leave fact/provenance columns empty")

    if not 8 <= len(by_filing) <= 10:
        errors.append(f"gold-set pilot must contain 8-10 filings, found {len(by_filing)}")

    expected_concepts = set(TARGET_CONCEPTS)
    for filing_id, filing_rows in by_filing.items():
        concepts = {row["concept_key"] for row in filing_rows}
        if concepts != expected_concepts:
            missing = sorted(expected_concepts - concepts)
            extra = sorted(concepts - expected_concepts)
            errors.append(
                f"{filing_id}: concept universe differs; missing={missing}, extra={extra}"
            )
        signatures = {_metadata_signature(row) for row in filing_rows}
        if len(signatures) != 1:
            errors.append(f"{filing_id}: filing metadata changes between concept rows")

    if errors:
        raise GoldEvaluationError(errors)


def require_independent_review(rows: list[dict[str, str]]) -> None:
    """Require every scored label to be independently reviewed or adjudicated."""
    errors: list[str] = []
    for position, row in enumerate(rows, start=2):
        status = row["review_status"].strip()
        annotator = row["annotator"].strip()
        reviewer = row["reviewer"].strip()
        if status not in {"reviewed", "adjudicated"}:
            errors.append(
                f"row {position}: scoring requires review_status 'reviewed' or 'adjudicated'"
            )
        if not reviewer:
            errors.append(f"row {position}: scoring requires a reviewer")
        elif reviewer == annotator:
            errors.append(f"row {position}: scoring requires a reviewer distinct from annotator")
    if errors:
        raise GoldEvaluationError(errors)


def validate_prediction_rows(rows: list[dict[str, str]]) -> None:
    """Validate prediction syntax before any scores are calculated."""
    errors: list[str] = []
    seen: set[tuple[str, str]] = set()
    for position, row in enumerate(rows, start=2):
        prefix = f"prediction row {position}"
        key = _row_key(row)
        if key in seen:
            errors.append(f"{prefix}: duplicate key {key!r}")
        seen.add(key)
        if row["concept_key"] not in TARGET_CONCEPTS:
            continue
        try:
            date.fromisoformat(row["period_end"])
            parse_canonical_decimal(row["value"])
        except (ValueError, GoldEvaluationError) as exc:
            errors.append(f"{prefix}: {exc}")
        expected_unit = CANONICAL_UNITS[row["concept_key"]]
        if row["unit"] != expected_unit:
            errors.append(f"{prefix}: canonical unit must be {expected_unit}")
        if not _is_hash(row["report_sha256"]):
            errors.append(f"{prefix}: report_sha256 is not a lowercase SHA-256")
        if not row["value_reported"].strip() or not row["unit_reported"].strip():
            errors.append(f"{prefix}: reported value and unit are mandatory")
        if not row["xpath"].startswith("/") or not row["snippet"].strip():
            errors.append(f"{prefix}: absolute xpath and verbatim snippet are mandatory")
        elif row["value_reported"] not in row["snippet"]:
            errors.append(f"{prefix}: value_reported must be contained in snippet")
    if errors:
        raise GoldEvaluationError(errors)


def document_records(documents_path: Path) -> dict[str, dict[str, object]]:
    frame = pd.read_parquet(documents_path)
    required = {"filing_id", "sha256", "kind", "member", "path"}
    missing = sorted(required - set(frame.columns))
    if missing:
        raise GoldEvaluationError(f"{documents_path} is missing columns: {missing}")
    if frame["filing_id"].duplicated().any():
        raise GoldEvaluationError(f"{documents_path} has duplicate filing_id rows")
    records = cast(list[dict[str, object]], frame.to_dict(orient="records"))
    return {str(record["filing_id"]): record for record in records}


def read_report(record: dict[str, object]) -> tuple[bytes, str]:
    path = Path(str(record["path"]))
    kind = str(record["kind"])
    if kind == "esef_package":
        member = str(record["member"])
        with zipfile.ZipFile(path) as archive:
            return archive.read(member), member
    if kind == "esef_report":
        return path.read_bytes(), ""
    raise GoldEvaluationError(f"unsupported document kind {kind!r}")


def verify_provenance(
    rows: list[dict[str, str]],
    documents_path: Path,
    *,
    gold_rows: bool,
) -> None:
    """Verify hashes, XPaths, and snippets against locally cached report bytes."""
    documents = document_records(documents_path)
    errors: list[str] = []
    parsed_cache: dict[str, tuple[str, str, dict[str, str]]] = {}

    for position, row in enumerate(rows, start=2):
        if gold_rows and row["label_status"] != "present":
            continue
        if row["concept_key"] not in TARGET_CONCEPTS:
            continue
        filing_id = row["filing_id"]
        record = documents.get(filing_id)
        if record is None:
            errors.append(f"row {position}: {filing_id} is absent from {documents_path}")
            continue
        if filing_id not in parsed_cache:
            try:
                report_bytes, member = read_report(record)
                parsed = parse_report(report_bytes)
            except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
                errors.append(f"row {position}: cannot parse {filing_id}: {exc}")
                continue
            parsed_cache[filing_id] = (
                hashlib.sha256(report_bytes).hexdigest(),
                member,
                {block.xpath: block.text for block in parsed.blocks},
            )

        report_digest, member, blocks = parsed_cache[filing_id]
        if row["report_sha256"] != report_digest:
            errors.append(f"row {position}: report_sha256 does not match cached report bytes")
        if gold_rows:
            if row["source_sha256"] != str(record["sha256"]):
                errors.append(f"row {position}: source_sha256 does not match cached source")
            if row["source_member"] != member:
                errors.append(f"row {position}: source_member does not match cached package")
        block_text = blocks.get(row["xpath"])
        if block_text is None:
            errors.append(f"row {position}: xpath does not address a parsed text block")
        elif normalise_text(row["snippet"]) not in block_text:
            errors.append(f"row {position}: snippet is not present at the declared xpath")

    if errors:
        raise GoldEvaluationError(errors)


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _f1(precision: float | None, recall: float | None) -> float | None:
    if precision is None or recall is None or precision + recall == 0:
        return None
    return 2 * precision * recall / (precision + recall)


def score_gold(
    gold_rows: list[dict[str, str]],
    prediction_rows: list[dict[str, str]],
    *,
    provenance_verified: bool = False,
    require_review: bool = False,
) -> dict[str, object]:
    """Score detection and exact normalised facts over the declared universe.

    ``require_review`` opts in to :func:`require_independent_review`; by default
    single-reader labels are scored and disclosed in ``review_status_rows``.
    """
    validate_gold_rows(gold_rows)
    if require_review:
        require_independent_review(gold_rows)
    validate_prediction_rows(prediction_rows)

    gold_by_key = {_row_key(row): row for row in gold_rows}
    covered_filings = {row["filing_id"] for row in gold_rows}
    in_scope_predictions = [
        row
        for row in prediction_rows
        if row["filing_id"] in covered_filings and row["concept_key"] in TARGET_CONCEPTS
    ]
    predictions_by_key = {_row_key(row): row for row in in_scope_predictions}

    expected_present = {key for key, row in gold_by_key.items() if row["label_status"] == "present"}
    predicted_present = set(predictions_by_key)
    presence_tp = len(expected_present & predicted_present)
    presence_fp = len(predicted_present - expected_present)
    presence_fn = len(expected_present - predicted_present)
    presence_precision = _ratio(presence_tp, presence_tp + presence_fp)
    presence_recall = _ratio(presence_tp, presence_tp + presence_fn)

    value_correct = 0
    unit_correct = 0
    period_correct = 0
    reported_pair_correct = 0
    fact_correct = 0
    anchor_identity_correct = 0
    for key in expected_present & predicted_present:
        expected = gold_by_key[key]
        predicted = predictions_by_key[key]
        same_value = parse_canonical_decimal(expected["value"]) == parse_canonical_decimal(
            predicted["value"]
        )
        same_unit = expected["unit"] == predicted["unit"]
        same_period = expected["period_end"] == predicted["period_end"]
        same_reported = (
            expected["value_reported"] == predicted["value_reported"]
            and expected["unit_reported"] == predicted["unit_reported"]
        )
        same_anchor_identity = expected["report_sha256"] == predicted["report_sha256"]
        value_correct += same_value
        unit_correct += same_unit
        period_correct += same_period
        reported_pair_correct += same_reported
        fact_correct += same_value and same_unit and same_period
        anchor_identity_correct += same_anchor_identity

    fact_tp = fact_correct
    fact_fp = len(predicted_present) - fact_correct
    fact_fn = len(expected_present) - fact_correct
    fact_precision = _ratio(fact_tp, fact_tp + fact_fp)
    fact_recall = _ratio(fact_tp, fact_tp + fact_fn)
    matched = presence_tp
    review_counts = Counter(row["review_status"] for row in gold_rows)

    return {
        "classification": (
            "FY2024/25 strong-triage pilot; expand beyond 8-10 filings before "
            "making a publishable accuracy claim"
        ),
        "filings": len(covered_filings),
        "gold_rows": len(gold_rows),
        "gold_present": len(expected_present),
        "gold_absent": len(gold_rows) - len(expected_present),
        "prediction_rows_in_scope": len(in_scope_predictions),
        "prediction_rows_excluded": len(prediction_rows) - len(in_scope_predictions),
        "presence": {
            "true_positive": presence_tp,
            "false_positive": presence_fp,
            "false_negative": presence_fn,
            "precision": presence_precision,
            "recall": presence_recall,
            "f1": _f1(presence_precision, presence_recall),
        },
        "exact_fact": {
            "true_positive": fact_tp,
            "false_positive": fact_fp,
            "false_negative": fact_fn,
            "precision": fact_precision,
            "recall": fact_recall,
            "f1": _f1(fact_precision, fact_recall),
        },
        "matched_present_keys": matched,
        "value_accuracy_on_matched": _ratio(value_correct, matched),
        "unit_accuracy_on_matched": _ratio(unit_correct, matched),
        "period_accuracy_on_matched": _ratio(period_correct, matched),
        "reported_pair_accuracy_on_matched": _ratio(reported_pair_correct, matched),
        "report_hash_accuracy_on_matched": _ratio(anchor_identity_correct, matched),
        "provenance_verified_against_local_bytes": provenance_verified,
        "review_status_rows": dict(sorted(review_counts.items())),
        "independent_review_required": require_review,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gold", type=Path)
    parser.add_argument("predictions", nargs="?", type=Path)
    parser.add_argument(
        "--documents",
        type=Path,
        help="verify hashes, XPaths, and snippets against local document bytes",
    )
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument(
        "--allow-incomplete",
        action="store_true",
        help="allow blank labels in a working worksheet; scoring remains disabled",
    )
    parser.add_argument(
        "--require-independent-review",
        action="store_true",
        help=(
            "refuse to score unless every row is reviewed or adjudicated by a reviewer "
            "distinct from the annotator (default: off, single-reader labels are scored)"
        ),
    )
    parser.add_argument("--output", type=Path, help="optional aggregate JSON output")
    args = parser.parse_args()

    try:
        gold = read_csv_rows(args.gold, GOLD_COLUMNS)
        validate_gold_rows(gold, allow_incomplete=args.allow_incomplete)
        if args.documents is not None:
            verify_provenance(gold, args.documents, gold_rows=True)

        if args.validate_only:
            result: dict[str, object] = {
                "valid": True,
                "complete": not args.allow_incomplete,
                "rows": len(gold),
                "filings": len({row["filing_id"] for row in gold}),
                "provenance_verified_against_local_bytes": args.documents is not None,
            }
        else:
            if args.allow_incomplete:
                raise GoldEvaluationError(
                    "--allow-incomplete is for --validate-only and cannot be scored"
                )
            if args.require_independent_review:
                require_independent_review(gold)
            if args.predictions is None:
                raise GoldEvaluationError("predictions CSV is required unless --validate-only")
            predictions = read_csv_rows(args.predictions, PREDICTION_COLUMNS)
            validate_prediction_rows(predictions)
            if args.documents is not None:
                covered_filings = {row["filing_id"] for row in gold}
                in_scope_predictions = [
                    row
                    for row in predictions
                    if row["filing_id"] in covered_filings and row["concept_key"] in TARGET_CONCEPTS
                ]
                verify_provenance(
                    in_scope_predictions,
                    args.documents,
                    gold_rows=False,
                )
            result = score_gold(
                gold,
                predictions,
                provenance_verified=args.documents is not None,
                require_review=args.require_independent_review,
            )
    except (GoldEvaluationError, OSError, csv.Error) as exc:
        parser.exit(2, f"gold evaluation error: {exc}\n")

    rendered = json.dumps(result, indent=2, sort_keys=True)
    print(rendered)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
