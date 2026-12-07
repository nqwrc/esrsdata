"""Prepare an unlabelled FY2024/25 gold-set worksheet from strong-triage filings.

This script selects 8-10 filings deterministically, spreads them across
countries, and emits one blank annotation row per headline concept.  It does
not infer or label any value.  The output defaults below ``data/`` so it remains
local while humans annotate and review it.

    python scripts/prepare_gold_set.py --size 10
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import sys
import zipfile
from pathlib import Path
from typing import cast

import pandas as pd

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.evaluate_gold import GOLD_COLUMNS, TARGET_CONCEPTS

DEFAULT_SECTIONS = Path("data/sections.parquet")
DEFAULT_DOCUMENTS = Path("data/documents.parquet")
DEFAULT_FILINGS = Path("data/sample.parquet")
DEFAULT_OUTPUT = Path("data/evaluation/fy2024_2025_gold_working.csv")


class GoldPreparationError(RuntimeError):
    """The local corpus cannot produce an honest strong-triage worksheet."""


def _require_columns(frame: pd.DataFrame, columns: set[str], name: str) -> None:
    missing = sorted(columns - set(frame.columns))
    if missing:
        raise GoldPreparationError(f"{name} is missing columns: {missing}")


def select_strong_filings(
    sections: pd.DataFrame,
    documents: pd.DataFrame,
    filings: pd.DataFrame,
    size: int,
) -> pd.DataFrame:
    """Select 8-10 verified strong filings with deterministic country spread."""
    if not 8 <= size <= 10:
        raise GoldPreparationError("gold-set pilot size must be between 8 and 10 filings")

    _require_columns(
        sections,
        {"filing_id", "content", "region_start", "region_end"},
        "sections",
    )
    _require_columns(
        documents,
        {
            "filing_id",
            "entity_identifier",
            "entity_name",
            "country",
            "fiscal_year",
            "source_url",
            "sha256",
            "verified",
            "kind",
            "member",
            "path",
        },
        "documents",
    )
    _require_columns(filings, {"filing_id", "fiscal_period_end"}, "filings")

    strong = sections.loc[
        sections["content"].eq("strong"),
        ["filing_id", "content", "region_start", "region_end"],
    ]
    document_columns = [
        "filing_id",
        "entity_identifier",
        "entity_name",
        "country",
        "fiscal_year",
        "source_url",
        "sha256",
        "verified",
        "kind",
        "member",
        "path",
    ]
    filing_periods = filings[["filing_id", "fiscal_period_end"]].drop_duplicates(
        subset="filing_id", keep=False
    )
    candidates = strong.merge(
        documents[document_columns],
        on="filing_id",
        how="inner",
        validate="one_to_one",
    ).merge(
        filing_periods,
        on="filing_id",
        how="left",
        validate="one_to_one",
    )
    candidates = candidates[
        candidates["fiscal_year"].isin([2024, 2025]) & candidates["verified"].eq(True)
    ].copy()
    candidates = candidates.dropna(subset=["source_url", "sha256", "path", "fiscal_period_end"])
    if len(candidates) < size:
        raise GoldPreparationError(
            f"only {len(candidates)} verified FY2024/25 strong filings are available; "
            f"{size} requested"
        )

    # Round-robin over countries: first one filing from each country, then a
    # second, rather than letting the largest jurisdiction dominate the pilot.
    candidates = candidates.sort_values(["country", "entity_name", "filing_id"], kind="stable")
    candidates["_rank_in_country"] = candidates.groupby("country").cumcount()
    selected = (
        candidates.sort_values(
            ["_rank_in_country", "country", "entity_name", "filing_id"],
            kind="stable",
        )
        .head(size)
        .drop(columns="_rank_in_country")
        .reset_index(drop=True)
    )
    return selected


def _optional_text(value: object) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if text.casefold() in {"", "nan", "nat", "<na>"}:
        return ""
    return text


def _required_text(record: dict[str, object], column: str) -> str:
    text = _optional_text(record[column])
    if not text:
        raise GoldPreparationError(f"{record.get('filing_id', '<unknown>')}: empty {column}")
    return text


def _report_bytes(record: dict[str, object]) -> bytes:
    path = Path(_required_text(record, "path"))
    kind = _required_text(record, "kind")
    if kind == "esef_package":
        member = _required_text(record, "member")
        try:
            with zipfile.ZipFile(path) as archive:
                return archive.read(member)
        except (zipfile.BadZipFile, KeyError) as exc:
            raise GoldPreparationError(
                f"{record['filing_id']}: cannot read {member!r} from {path}"
            ) from exc
    if kind == "esef_report":
        return path.read_bytes()
    raise GoldPreparationError(f"{record['filing_id']}: unsupported document kind {kind!r}")


def build_unlabelled_rows(selected: pd.DataFrame) -> list[dict[str, str]]:
    """Expand selected filings into blank rows; no value is inferred here."""
    records = cast(list[dict[str, object]], selected.to_dict(orient="records"))
    rows: list[dict[str, str]] = []
    for record in records:
        report_digest = hashlib.sha256(_report_bytes(record)).hexdigest()
        period = pd.Timestamp(_required_text(record, "fiscal_period_end")).date().isoformat()
        common = {
            "filing_id": _required_text(record, "filing_id"),
            "entity_identifier": _required_text(record, "entity_identifier"),
            "entity_name": _required_text(record, "entity_name"),
            "country": _required_text(record, "country"),
            "fiscal_year": str(int(_required_text(record, "fiscal_year"))),
            "period_end": period,
            "source_url": _required_text(record, "source_url"),
            "source_sha256": _required_text(record, "sha256"),
            "report_sha256": report_digest,
            "source_member": _optional_text(record["member"]),
            "triage": _required_text(record, "content"),
            "region_start": str(int(float(_required_text(record, "region_start")))),
            "region_end": str(int(float(_required_text(record, "region_end")))),
        }
        for concept in TARGET_CONCEPTS:
            rows.append(
                {
                    **common,
                    "concept_key": concept,
                    "label_status": "",
                    "value": "",
                    "unit": "",
                    "value_reported": "",
                    "unit_reported": "",
                    "xpath": "",
                    "snippet": "",
                    "annotator": "",
                    "review_status": "",
                    "reviewer": "",
                    "notes": "",
                }
            )
    return rows


def write_rows(path: Path, rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=GOLD_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sections", type=Path, default=DEFAULT_SECTIONS)
    parser.add_argument("--documents", type=Path, default=DEFAULT_DOCUMENTS)
    parser.add_argument("--filings", type=Path, default=DEFAULT_FILINGS)
    parser.add_argument("--size", type=int, default=10)
    parser.add_argument("-o", "--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    try:
        sections = pd.read_parquet(args.sections)
        documents = pd.read_parquet(args.documents)
        filings = pd.read_parquet(args.filings)
        selected = select_strong_filings(sections, documents, filings, args.size)
        rows = build_unlabelled_rows(selected)
        write_rows(args.output, rows)
    except (GoldPreparationError, OSError, ValueError) as exc:
        parser.exit(2, f"gold-set preparation error: {exc}\n")

    print(
        f"wrote {args.output}: {len(selected)} strong filings, "
        f"{len(rows)} deliberately unlabelled concept rows"
    )
    print("No extraction or model output was used. Human annotation is still required.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
