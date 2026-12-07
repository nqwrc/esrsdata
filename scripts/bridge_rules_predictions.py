"""Bridge public rules-extractor facts to the gold evaluator prediction schema.

The public facts frame deliberately has no evaluation-specific ``filing_id``.
This workflow joins each fact's source SHA-256 to the local documents index,
recomputes the report-member SHA-256, and emits only the five concepts whose
meaning and canonical units exactly match the gold-set contract.

    python scripts/bridge_rules_predictions.py \
        data/evaluation/rules_facts.parquet \
        data/documents.parquet \
        data/evaluation/rules_predictions.csv
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import zipfile
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import cast

import pandas as pd

from esrsdata.documents import ParsedDocument, parse_report

BRIDGE_VERSION = "1.1.0"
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

# Only exact semantic matches enter the accuracy workflow. In particular, the
# project-local unknown-basis Scope 2 concept, total GHG, and component energy
# concepts are intentionally excluded rather than guessed into a gold key.
CONCEPT_MAP: dict[str, tuple[str, str, str]] = {
    "esrs:GrossScope1GreenhouseGasEmissions": ("scope1", "t_CO2e", "tCO2e"),
    "esrs:GrossLocationBasedScope2GreenhouseGasEmissions": (
        "scope2_location",
        "t_CO2e",
        "tCO2e",
    ),
    "esrs:GrossMarketBasedScope2GreenhouseGasEmissions": (
        "scope2_market",
        "t_CO2e",
        "tCO2e",
    ),
    "esrs:GrossScope3GreenhouseGasEmissions": ("scope3", "t_CO2e", "tCO2e"),
    "esrs:EnergyConsumptionRelatedToOwnOperations": (
        "energy_total",
        "MWh",
        "MWh",
    ),
}

FACT_COLUMNS = (
    "concept",
    "period_end",
    "value",
    "value_raw",
    "unit",
    "unit_raw",
    "source_id",
    "report_sha256",
    "locator",
    "snippet",
)
DOCUMENT_COLUMNS = ("filing_id", "sha256", "kind", "member", "path")
_LOCATOR = re.compile(
    r"^(?:member=(?P<member>[^;]+);)?"
    r"xpath=(?P<xpath>/[^;]+);"
    r"chars=(?P<start>\d+):(?P<end>\d+);"
    r"snippet_chars=(?P<snippet_start>\d+):(?P<snippet_end>\d+)$"
)


class PredictionBridgeError(RuntimeError):
    """Extractor facts cannot be mapped without weakening the gold contract."""


def _required_text(value: object, field: str) -> str:
    if value is None:
        raise PredictionBridgeError(f"{field} is empty")
    text = str(value).strip()
    if text.casefold() in {"", "nan", "nat", "<na>"}:
        raise PredictionBridgeError(f"{field} is empty")
    return text


def _read_frame(path: Path) -> pd.DataFrame:
    suffix = path.suffix.casefold()
    if suffix == ".parquet":
        return pd.read_parquet(path)
    if suffix == ".csv":
        return pd.read_csv(path, dtype=str, keep_default_na=False)
    raise PredictionBridgeError(f"{path}: expected a .csv or .parquet file")


def _require_columns(
    frame: pd.DataFrame,
    required: tuple[str, ...],
    label: str,
) -> None:
    missing = sorted(set(required) - set(frame.columns))
    if missing:
        raise PredictionBridgeError(f"{label} is missing columns: {missing}")


def _canonical_decimal(value: object) -> str:
    text = _required_text(value, "value")
    try:
        parsed = Decimal(text)
    except InvalidOperation as exc:
        raise PredictionBridgeError(f"value {text!r} is not decimal") from exc
    if not parsed.is_finite():
        raise PredictionBridgeError(f"value {text!r} is not finite")
    if parsed == 0:
        return "0"
    rendered = format(parsed, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered


def _period_end(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if text.casefold() in {"", "nan", "nat", "<na>"}:
        return None
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError as exc:
        raise PredictionBridgeError(f"period_end {text!r} is not YYYY-MM-DD") from exc


def _documents_by_source(documents: pd.DataFrame) -> dict[str, dict[str, object]]:
    _require_columns(documents, DOCUMENT_COLUMNS, "documents")
    records = cast(list[dict[str, object]], documents.to_dict(orient="records"))
    by_source: dict[str, dict[str, object]] = {}
    for record in records:
        source_id = _required_text(record["sha256"], "documents.sha256")
        if source_id in by_source:
            raise PredictionBridgeError(
                f"documents.sha256 {source_id} maps to more than one filing"
            )
        by_source[source_id] = record
    return by_source


def _report_bytes(record: dict[str, object]) -> tuple[bytes, str]:
    path = Path(_required_text(record["path"], "documents.path"))
    kind = _required_text(record["kind"], "documents.kind")
    if kind == "esef_package":
        member = _required_text(record["member"], "documents.member")
        try:
            with zipfile.ZipFile(path) as archive:
                return archive.read(member), member
        except (OSError, KeyError, zipfile.BadZipFile) as exc:
            raise PredictionBridgeError(
                f"cannot read report member {member!r} from {path}"
            ) from exc
    if kind == "esef_report":
        try:
            return path.read_bytes(), ""
        except OSError as exc:
            raise PredictionBridgeError(f"cannot read report {path}") from exc
    raise PredictionBridgeError(f"unsupported documents.kind {kind!r}")


def bridge_predictions(
    facts: pd.DataFrame,
    documents: pd.DataFrame,
) -> tuple[list[dict[str, str]], dict[str, int | str]]:
    """Return evaluator rows plus a transparent conversion summary."""
    _require_columns(facts, FACT_COLUMNS, "facts")
    documents_by_source = _documents_by_source(documents)
    fact_records = cast(list[dict[str, object]], facts.to_dict(orient="records"))
    report_cache: dict[str, tuple[str, str, ParsedDocument]] = {}
    predictions: list[dict[str, str]] = []
    excluded_concepts = 0
    excluded_comparatives = 0

    for position, fact in enumerate(fact_records, start=2):
        concept = _required_text(fact["concept"], f"fact row {position} concept")
        mapping = CONCEPT_MAP.get(concept)
        if mapping is None:
            excluded_concepts += 1
            continue

        period_end = _period_end(fact["period_end"])
        if period_end is None:
            excluded_comparatives += 1
            continue

        concept_key, extractor_unit, evaluator_unit = mapping
        unit = _required_text(fact["unit"], f"fact row {position} unit")
        if unit != extractor_unit:
            raise PredictionBridgeError(
                f"fact row {position}: {concept} requires extractor unit "
                f"{extractor_unit!r}, found {unit!r}"
            )
        value_reported = _required_text(fact["value_raw"], f"fact row {position} value_raw")
        unit_reported = _required_text(fact["unit_raw"], f"fact row {position} unit_raw")
        snippet = _required_text(fact["snippet"], f"fact row {position} snippet")
        if value_reported not in snippet:
            raise PredictionBridgeError(
                f"fact row {position}: value_raw is not contained in snippet"
            )

        source_id = _required_text(fact["source_id"], f"fact row {position} source_id")
        document = documents_by_source.get(source_id)
        if document is None:
            raise PredictionBridgeError(
                f"fact row {position}: source_id {source_id} is absent from documents"
            )
        if source_id not in report_cache:
            report_bytes, report_member = _report_bytes(document)
            parsed = parse_report(report_bytes)
            report_cache[source_id] = (
                hashlib.sha256(report_bytes).hexdigest(),
                report_member,
                parsed,
            )
        report_sha256, report_member, parsed = report_cache[source_id]
        declared_report_sha256 = _required_text(
            fact["report_sha256"], f"fact row {position} report_sha256"
        )
        if declared_report_sha256 != report_sha256:
            raise PredictionBridgeError(
                f"fact row {position}: report_sha256 does not match report bytes"
            )

        locator_text = _required_text(fact["locator"], f"fact row {position} locator")
        locator = _LOCATOR.fullmatch(locator_text)
        if locator is None:
            raise PredictionBridgeError(
                f"fact row {position}: locator does not match the public locator contract"
            )
        locator_member = locator.group("member") or ""
        if locator_member != report_member:
            raise PredictionBridgeError(
                f"fact row {position}: locator member does not match documents.member"
            )
        xpath = locator.group("xpath")
        anchored_blocks = [block for block in parsed.blocks if block.xpath == xpath]
        if len(anchored_blocks) != 1:
            raise PredictionBridgeError(
                f"fact row {position}: locator xpath must resolve to exactly one block"
            )
        block = anchored_blocks[0]
        char_start = int(locator.group("start"))
        char_end = int(locator.group("end"))
        snippet_start = int(locator.group("snippet_start"))
        snippet_end = int(locator.group("snippet_end"))
        if not (0 <= snippet_start <= char_start < char_end <= snippet_end <= len(parsed.text)):
            raise PredictionBridgeError(
                f"fact row {position}: locator character ranges are inconsistent"
            )
        if block.start > snippet_start or snippet_end > block.end:
            raise PredictionBridgeError(
                f"fact row {position}: snippet_chars fall outside locator xpath"
            )
        if parsed.slice(char_start, char_end) != value_reported:
            raise PredictionBridgeError(f"fact row {position}: chars do not resolve to value_raw")
        if parsed.slice(snippet_start, snippet_end) != snippet:
            raise PredictionBridgeError(
                f"fact row {position}: snippet_chars do not resolve to snippet"
            )

        predictions.append(
            {
                "filing_id": _required_text(document["filing_id"], "documents.filing_id"),
                "concept_key": concept_key,
                "period_end": period_end,
                "value": _canonical_decimal(fact["value"]),
                "unit": evaluator_unit,
                "value_reported": value_reported,
                "unit_reported": unit_reported,
                "report_sha256": report_sha256,
                "xpath": xpath,
                "snippet": snippet,
            }
        )

    counts: dict[tuple[str, str], int] = {}
    for row in predictions:
        key = (row["filing_id"], row["concept_key"])
        counts[key] = counts.get(key, 0) + 1
    ambiguous_keys = {key for key, count in counts.items() if count > 1}
    excluded_ambiguous_rows = sum(counts[key] for key in ambiguous_keys)
    predictions = [
        row for row in predictions if (row["filing_id"], row["concept_key"]) not in ambiguous_keys
    ]

    predictions.sort(key=lambda row: (row["filing_id"], row["concept_key"]))
    summary: dict[str, int | str] = {
        "bridge_version": BRIDGE_VERSION,
        "input_rows": len(fact_records),
        "prediction_rows": len(predictions),
        "excluded_unmapped_concepts": excluded_concepts,
        "excluded_comparative_rows_without_period_end": excluded_comparatives,
        "excluded_ambiguous_keys": len(ambiguous_keys),
        "excluded_ambiguous_rows": excluded_ambiguous_rows,
    }
    return predictions, summary


def write_predictions(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=PREDICTION_COLUMNS,
            lineterminator="\n",
        )
        writer.writeheader()
        writer.writerows(rows)


def write_summary(path: Path, summary: dict[str, int | str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("facts", type=Path)
    parser.add_argument("documents", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--summary",
        type=Path,
        help="optional path for the versioned bridge summary JSON",
    )
    args = parser.parse_args()

    try:
        predictions, summary = bridge_predictions(
            _read_frame(args.facts),
            _read_frame(args.documents),
        )
        write_predictions(args.output, predictions)
        if args.summary is not None:
            write_summary(args.summary, summary)
    except (PredictionBridgeError, OSError, csv.Error) as exc:
        parser.exit(2, f"prediction bridge error: {exc}\n")
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
