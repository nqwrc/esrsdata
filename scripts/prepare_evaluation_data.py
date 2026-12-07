"""Cache and inspect the pre-CSRD mechanics references published on OSF.

The files on OSF node q2jpv have no licence attached to the node.  This script
therefore keeps the original CSVs below ``data/`` (which this repository
gitignores) and prints only aggregate diagnostics.  It never copies source rows
into a committed fixture.

The snapshot is intentionally pinned by byte length and SHA-256.  If an OSF
file changes, stop and inspect the new version instead of silently comparing an
extractor against moving labels.

    python scripts/prepare_evaluation_data.py
    python scripts/prepare_evaluation_data.py --offline
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import uuid
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import httpx

from esrsdata._http import user_agent

OSF_NODE_ID = "q2jpv"
OSF_NODE_URL = f"https://osf.io/{OSF_NODE_ID}/"
OSF_NODE_API_URL = f"https://api.osf.io/v2/nodes/{OSF_NODE_ID}/"
DEFAULT_CACHE_DIR = Path("data/evaluation/osf-q2jpv")

MAIN_COLUMNS = (
    "data_point_id",
    "company_year",
    "data_point_description",
    "corporate_reports",
    "search_keywords",
    "value",
    "unit",
    "value_reported",
    "unit_reported",
    "comment",
)
ANNOTATOR2_COLUMNS = (*MAIN_COLUMNS[:-1], "")
COMPANY_COLUMNS = ("firm", "isin", "name", "country", "primary_sics_sector", "year")

MISSING_MARKERS = frozenset({"", "nan", "na", "n/a", "none", "null"})
SCOPE_PATTERN = re.compile(r"\bScope\s+[123]\b", re.IGNORECASE)


@dataclass(frozen=True)
class Artifact:
    """One immutable file snapshot in the upstream OSF node."""

    name: str
    file_id: str
    download_id: str
    size: int
    sha256: str

    @property
    def download_url(self) -> str:
        return f"https://osf.io/download/{self.download_id}/"

    @property
    def file_url(self) -> str:
        return f"{OSF_NODE_URL}files/osfstorage/{self.file_id}"


ARTIFACTS = (
    Artifact(
        name="manual_validation_set.csv",
        file_id="68766de8a6cfface415a9acb",
        download_id="fnyw8",
        size=58_282,
        sha256="be06934a2718d1979d536acfe6466038c48ecd59890a85de93dea3f2b6691099",
    ),
    Artifact(
        name="manual_validation_set_annotator2.csv",
        file_id="68766deac2c0258f75d32eeb",
        download_id="y967m",
        size=37_463,
        sha256="d03e3670fe2d996822c81434ccacbbe65090b9e9624e9e5c2a37655a47771877",
    ),
    Artifact(
        name="companies.csv",
        file_id="687de1e419f866318202c1e8",
        download_id="mpts4",
        size=568_219,
        sha256="39959171586f001b59c1009537149f5bfb90aed109925b82f2f81381c731d383",
    ),
)


class EvaluationDataError(RuntimeError):
    """An upstream snapshot or its relational structure is not as expected."""


def sha256_file(path: Path) -> str:
    """Hash a cached file without reading it all into memory."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def verify_artifact(path: Path, artifact: Artifact) -> None:
    """Reject a missing, truncated, or changed upstream artifact."""
    if not path.is_file():
        raise EvaluationDataError(f"missing cached artifact: {path}")
    size = path.stat().st_size
    if size != artifact.size:
        raise EvaluationDataError(
            f"{artifact.name} is {size} bytes; pinned snapshot is {artifact.size}"
        )
    digest = sha256_file(path)
    if digest != artifact.sha256:
        raise EvaluationDataError(
            f"{artifact.name} hashes to {digest}; pinned snapshot is {artifact.sha256}"
        )


def cache_artifacts(
    cache_dir: Path,
    *,
    offline: bool,
    timeout: float = 60.0,
) -> dict[str, Path]:
    """Download missing artifacts and verify every cached byte."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    paths = {artifact.name: cache_dir / artifact.name for artifact in ARTIFACTS}

    missing = [artifact for artifact in ARTIFACTS if not paths[artifact.name].is_file()]
    if missing and offline:
        names = ", ".join(artifact.name for artifact in missing)
        raise EvaluationDataError(f"offline mode cannot fetch missing artifacts: {names}")

    if missing:
        headers = {"User-Agent": user_agent()}
        with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as client:
            for artifact in missing:
                target = paths[artifact.name]
                partial = target.with_suffix(target.suffix + ".part")
                try:
                    with client.stream("GET", artifact.download_url) as response:
                        response.raise_for_status()
                        with partial.open("wb") as output:
                            for chunk in response.iter_bytes(1 << 20):
                                output.write(chunk)
                    verify_artifact(partial, artifact)
                    partial.replace(target)
                except BaseException:
                    partial.unlink(missing_ok=True)
                    raise

    for artifact in ARTIFACTS:
        verify_artifact(paths[artifact.name], artifact)
    return paths


def _read_csv(path: Path, expected_columns: tuple[str, ...]) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        actual = tuple(reader.fieldnames or ())
        if actual != expected_columns:
            raise EvaluationDataError(
                f"{path.name} columns are {actual!r}; expected {expected_columns!r}"
            )
        rows: list[dict[str, str]] = []
        for line_number, raw in enumerate(reader, start=2):
            if None in raw:
                raise EvaluationDataError(f"{path.name}:{line_number} has surplus fields")
            if any(value is None for value in raw.values()):
                raise EvaluationDataError(f"{path.name}:{line_number} has missing fields")
            rows.append({str(key): cast(str, value) for key, value in raw.items()})
    return rows


def is_present(value: str) -> bool:
    """Whether the upstream cell contains a label rather than a missing marker."""
    return value.strip().casefold() not in MISSING_MARKERS


def split_company_year(value: str) -> tuple[str, str]:
    """Split ``<UUID>_<year>`` and prove the UUID is canonical."""
    try:
        firm, year = value.rsplit("_", 1)
    except ValueError as exc:
        raise EvaluationDataError(f"invalid company_year {value!r}") from exc
    try:
        parsed = uuid.UUID(firm)
    except ValueError as exc:
        raise EvaluationDataError(f"invalid UUID in company_year {value!r}") from exc
    if str(parsed) != firm or not re.fullmatch(r"\d{4}", year):
        raise EvaluationDataError(f"non-canonical company_year {value!r}")
    return firm, year


def _key(row: dict[str, str]) -> tuple[str, str]:
    return (row["data_point_id"], row["company_year"])


def _complete_pair(row: dict[str, str], value_column: str, unit_column: str) -> bool:
    return is_present(row[value_column]) and is_present(row[unit_column])


def inspect_artifacts(paths: dict[str, Path]) -> dict[str, object]:
    """Validate the pinned files and return aggregate, non-row-level findings."""
    main = _read_csv(paths["manual_validation_set.csv"], MAIN_COLUMNS)
    second = _read_csv(paths["manual_validation_set_annotator2.csv"], ANNOTATOR2_COLUMNS)
    companies = _read_csv(paths["companies.csv"], COMPANY_COLUMNS)

    expected_rows = {
        "manual_validation_set.csv": 210,
        "manual_validation_set_annotator2.csv": 210,
        "companies.csv": 6_000,
    }
    actual_rows = {
        "manual_validation_set.csv": len(main),
        "manual_validation_set_annotator2.csv": len(second),
        "companies.csv": len(companies),
    }
    if actual_rows != expected_rows:
        raise EvaluationDataError(
            f"row counts changed: found {actual_rows!r}, expected {expected_rows!r}"
        )

    main_keys = [_key(row) for row in main]
    second_keys = [_key(row) for row in second]
    if len(set(main_keys)) != len(main_keys) or len(set(second_keys)) != len(second_keys):
        raise EvaluationDataError("manual annotation keys are not unique")
    if set(main_keys) != set(second_keys):
        raise EvaluationDataError("the annotators do not cover the same row keys")

    company_keys = [(row["firm"], row["year"]) for row in companies]
    if len(set(company_keys)) != len(company_keys):
        raise EvaluationDataError("companies.csv does not have unique (firm, year) keys")
    company_index = set(company_keys)

    main_join_keys = [split_company_year(row["company_year"]) for row in main]
    second_join_keys = [split_company_year(row["company_year"]) for row in second]
    unmatched_main = sorted(set(main_join_keys) - company_index)
    unmatched_second = sorted(set(second_join_keys) - company_index)
    if unmatched_main or unmatched_second:
        raise EvaluationDataError(
            "company_year UUID join failed: "
            f"main={unmatched_main!r}, annotator2={unmatched_second!r}"
        )

    main_scope = [row for row in main if SCOPE_PATTERN.search(row["data_point_description"])]
    second_scope = [row for row in second if SCOPE_PATTERN.search(row["data_point_description"])]
    if len(main_scope) != 40 or len(second_scope) != 40:
        raise EvaluationDataError(
            f"Scope-row count changed: main={len(main_scope)}, annotator2={len(second_scope)}"
        )

    second_by_key = {_key(row): row for row in second_scope}
    both_complete = 0
    exact_complete_pairs = 0
    presence_agreements = 0
    for row in main_scope:
        other = second_by_key[_key(row)]
        main_complete = _complete_pair(row, "value", "unit")
        second_complete = _complete_pair(other, "value", "unit")
        presence_agreements += main_complete == second_complete
        if main_complete and second_complete:
            both_complete += 1
            exact_complete_pairs += (
                row["value"].strip() == other["value"].strip()
                and row["unit"].strip().casefold() == other["unit"].strip().casefold()
            )

    years = sorted({split_company_year(row["company_year"])[1] for row in main})
    scope_descriptions = Counter(row["data_point_description"] for row in main_scope)

    artifacts = {
        artifact.name: {
            "bytes": artifact.size,
            "sha256": artifact.sha256,
            "file_url": artifact.file_url,
            "download_url": artifact.download_url,
        }
        for artifact in ARTIFACTS
    }
    return {
        "osf_node": OSF_NODE_URL,
        "osf_node_api": OSF_NODE_API_URL,
        "licence": None,
        "licence_note": (
            "The OSF node exposed node_license=null on 2026-07-28. "
            "Availability is not a licence; cached rows must not be redistributed."
        ),
        "artifacts": artifacts,
        "rows": actual_rows,
        "columns": {
            "manual_validation_set.csv": len(MAIN_COLUMNS),
            "manual_validation_set_annotator2.csv": len(ANNOTATOR2_COLUMNS),
            "companies.csv": len(COMPANY_COLUMNS),
        },
        "manual_key_sets_equal": True,
        "company_year": {
            "format": "<UUID>_<year>",
            "distinct": len(set(main_join_keys)),
            "joined_main": len(main_join_keys),
            "joined_annotator2": len(second_join_keys),
            "unmatched": 0,
            "years": years,
        },
        "scope_rows": {
            "main": len(main_scope),
            "annotator2": len(second_scope),
            "by_description": dict(sorted(scope_descriptions.items())),
            "main_complete_normalised_pairs": sum(
                _complete_pair(row, "value", "unit") for row in main_scope
            ),
            "annotator2_complete_normalised_pairs": sum(
                _complete_pair(row, "value", "unit") for row in second_scope
            ),
            "main_complete_reported_pairs": sum(
                _complete_pair(row, "value_reported", "unit_reported") for row in main_scope
            ),
            "annotator2_complete_reported_pairs": sum(
                _complete_pair(row, "value_reported", "unit_reported") for row in second_scope
            ),
            "presence_agreements": presence_agreements,
            "both_complete": both_complete,
            "exact_complete_pairs": exact_complete_pairs,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    parser.add_argument(
        "--offline",
        action="store_true",
        help="inspect the pinned cache and fail instead of using the network",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="optional aggregate JSON output (keep it below data/ unless reviewed)",
    )
    args = parser.parse_args()

    try:
        paths = cache_artifacts(args.cache_dir, offline=args.offline)
        findings = inspect_artifacts(paths)
    except (EvaluationDataError, httpx.HTTPError, OSError, csv.Error) as exc:
        parser.exit(2, f"evaluation data error: {exc}\n")

    rendered = json.dumps(findings, indent=2, sort_keys=True)
    print(rendered)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
