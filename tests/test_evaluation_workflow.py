"""Tests for the licence-safe mechanics and human gold-set workflows."""

from __future__ import annotations

import csv
import hashlib
import json
import sys
import zipfile
from pathlib import Path

import pandas as pd
import pytest
from scripts.evaluate_gold import (
    CANONICAL_UNITS,
    GOLD_COLUMNS,
    MAX_SNIPPET,
    PREDICTION_COLUMNS,
    GoldEvaluationError,
    score_gold,
    validate_gold_rows,
    validate_prediction_rows,
    verify_provenance,
)
from scripts.evaluate_gold import main as evaluate_gold_main
from scripts.evaluate_mechanics import (
    canonical_unit,
    parse_normalised_decimal,
    score_mechanics,
)
from scripts.prepare_evaluation_data import (
    ANNOTATOR2_COLUMNS,
    ARTIFACTS,
    COMPANY_COLUMNS,
    MAIN_COLUMNS,
    EvaluationDataError,
    inspect_artifacts,
    split_company_year,
    verify_artifact,
)
from scripts.prepare_gold_set import (
    GoldPreparationError,
    build_unlabelled_rows,
    select_strong_filings,
)

from tests.shared.gold import build_gold_rows
from tests.shared.gold import labelled_gold_rows as _gold_rows


def _predictions(gold: list[dict[str, str]]) -> list[dict[str, str]]:
    return [
        {column: row[column] for column in PREDICTION_COLUMNS}
        for row in gold
        if row["label_status"] == "present"
    ]


def _single_reader_gold() -> list[dict[str, str]]:
    gold = _gold_rows()
    for row in gold:
        row["review_status"] = "single"
        row["reviewer"] = ""
    return gold


def _write_cli_inputs(tmp_path: Path, gold: list[dict[str, str]]) -> tuple[Path, Path]:
    gold_csv = tmp_path / "gold.csv"
    predictions_csv = tmp_path / "predictions.csv"
    for path, columns, rows in (
        (gold_csv, GOLD_COLUMNS, gold),
        (predictions_csv, PREDICTION_COLUMNS, _predictions(gold)),
    ):
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)
    return gold_csv, predictions_csv


class TestOsfSnapshotInspection:
    def test_uuid_year_split_is_strict(self) -> None:
        assert split_company_year("3ab3f5ac-9724-44f3-ae2e-ebb12dd69afd_2022") == (
            "3ab3f5ac-9724-44f3-ae2e-ebb12dd69afd",
            "2022",
        )
        with pytest.raises(EvaluationDataError):
            split_company_year("not-a-uuid_2022")

    def test_hash_pin_rejects_changed_bytes(self, tmp_path: Path) -> None:
        artifact = ARTIFACTS[0]
        changed = tmp_path / artifact.name
        changed.write_bytes(b"x" * artifact.size)
        with pytest.raises(EvaluationDataError, match="hashes to"):
            verify_artifact(changed, artifact)

    def test_inspection_counts_scope_and_uuid_join(self, tmp_path: Path) -> None:
        descriptions = (
            "Gross Scope 1 greenhouse gas emissions",
            "Gross market-based Scope 2 greenhouse gas emissions",
            "Gross Scope 3 greenhouse gas emissions",
            "Gross Scope 3 greenhouse gas emissions: Category 6 Business travel",
        )
        companies: list[dict[str, str]] = []
        main: list[dict[str, str]] = []
        second: list[dict[str, str]] = []
        for company_number in range(10):
            firm = f"00000000-0000-0000-0000-{company_number:012d}"
            year = str(2014 + company_number)
            company_year = f"{firm}_{year}"
            companies.append(
                {
                    "firm": firm,
                    "isin": "",
                    "name": f"Company {company_number}",
                    "country": "Test",
                    "primary_sics_sector": "Test",
                    "year": year,
                }
            )
            for indicator_number in range(21):
                description = (
                    descriptions[indicator_number]
                    if indicator_number < len(descriptions)
                    else f"Non-scope indicator {indicator_number}"
                )
                common = {
                    "data_point_id": f"00000000-0000-0000-1000-{indicator_number:012d}",
                    "company_year": company_year,
                    "data_point_description": description,
                    "corporate_reports": "[]",
                    "search_keywords": "",
                    "value": "1",
                    "unit": "tCO2eq",
                    "value_reported": "1",
                    "unit_reported": "tCO2eq",
                }
                main.append({**common, "comment": ""})
                second.append({**common, "corporate_reports": "", "": ""})

        def write(name: str, columns: tuple[str, ...], rows: list[dict[str, str]]) -> None:
            with (tmp_path / name).open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=columns, lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)

        write("manual_validation_set.csv", MAIN_COLUMNS, main)
        write("manual_validation_set_annotator2.csv", ANNOTATOR2_COLUMNS, second)

        # The inspector pins 6,000 unique company-year rows. Fill the rest with
        # structurally valid UUIDs without reproducing any upstream source row.
        for company_number in range(10, 6_000):
            companies.append(
                {
                    "firm": f"00000000-0000-0000-0001-{company_number:012d}",
                    "isin": "",
                    "name": f"Company {company_number}",
                    "country": "Test",
                    "primary_sics_sector": "Test",
                    "year": "2023",
                }
            )
        write("companies.csv", COMPANY_COLUMNS, companies)

        findings = inspect_artifacts(
            {
                "manual_validation_set.csv": tmp_path / "manual_validation_set.csv",
                "manual_validation_set_annotator2.csv": tmp_path
                / "manual_validation_set_annotator2.csv",
                "companies.csv": tmp_path / "companies.csv",
            }
        )
        assert findings["rows"] == {
            "manual_validation_set.csv": 210,
            "manual_validation_set_annotator2.csv": 210,
            "companies.csv": 6_000,
        }
        scope = findings["scope_rows"]
        assert isinstance(scope, dict)
        assert scope["main"] == 40
        join = findings["company_year"]
        assert isinstance(join, dict)
        assert join["joined_main"] == 210
        assert join["unmatched"] == 0


class TestMechanicsScoring:
    def test_numeric_and_unit_aliases(self) -> None:
        assert parse_normalised_decimal("1,234.50") == parse_normalised_decimal("1234.5")
        assert canonical_unit("tCO2eq") == canonical_unit("tonnes CO2e") == "tCO2e"

    def test_scores_only_complete_scope_rows(self) -> None:
        reference: list[dict[str, str]] = []
        predictions: list[dict[str, str]] = []
        descriptions = (
            "Gross Scope 1 greenhouse gas emissions",
            "Gross market-based Scope 2 greenhouse gas emissions",
            "Gross Scope 3 greenhouse gas emissions",
            "Gross Scope 3 greenhouse gas emissions: Category 6 Business travel",
        )
        for company_number in range(10):
            for indicator_number, description in enumerate(descriptions):
                key = {
                    "data_point_id": f"id-{indicator_number}",
                    "company_year": f"company-{company_number}_2023",
                }
                complete = not (company_number == 0 and indicator_number == 0)
                reference.append(
                    {
                        **key,
                        "data_point_description": description,
                        "value": "1,000" if complete else "NaN",
                        "unit": "tCO2eq" if complete else "NaN",
                        "value_reported": "1,000" if complete else "",
                        "unit_reported": "tCO2eq" if complete else "",
                    }
                )
                if complete:
                    predictions.append(
                        {
                            **key,
                            "value": "1000",
                            "unit": "tCO2e",
                            "value_reported": "1,000",
                            "unit_reported": "tCO2eq",
                        }
                    )

        scores = score_mechanics(reference, predictions)
        assert scores["scope_reference_rows"] == 40
        assert scores["scorable_normalised_rows"] == 39
        assert scores["normalised_fact_accuracy"] == 1.0
        assert scores["reported_pair_accuracy"] == 1.0


class TestGoldValidationAndScoring:
    def test_header_only_template_matches_contract(self) -> None:
        template = Path(__file__).parent / "gold" / "fy2024_2025.template.csv"
        with template.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.reader(handle)
            assert tuple(next(reader)) == GOLD_COLUMNS
            assert next(reader, None) is None

    def test_complete_human_gold_is_valid(self) -> None:
        validate_gold_rows(_gold_rows())

    def test_scoring_rejects_single_reader_labels_when_review_is_required(self) -> None:
        gold = _single_reader_gold()
        validate_gold_rows(gold)
        with pytest.raises(GoldEvaluationError, match="scoring requires review_status"):
            score_gold(gold, _predictions(gold), require_review=True)

    def test_scoring_accepts_single_reader_labels_by_default_and_discloses_them(self) -> None:
        gold = _single_reader_gold()
        scores = score_gold(gold, _predictions(gold))
        assert scores["independent_review_required"] is False
        assert scores["review_status_rows"] == {"single": len(gold)}
        exact = scores["exact_fact"]
        assert isinstance(exact, dict)
        assert exact["f1"] == 1.0

    def test_required_review_still_scores_reviewed_labels(self) -> None:
        gold = _gold_rows()
        scores = score_gold(gold, _predictions(gold), require_review=True)
        assert scores["independent_review_required"] is True
        assert scores["review_status_rows"] == {"reviewed": len(gold)}

    def test_cli_scores_single_reader_labels_without_the_flag(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        gold_csv, predictions_csv = _write_cli_inputs(tmp_path, _single_reader_gold())
        monkeypatch.setattr(sys, "argv", ["evaluate_gold.py", str(gold_csv), str(predictions_csv)])
        assert evaluate_gold_main() == 0
        result = json.loads(capsys.readouterr().out)
        assert result["independent_review_required"] is False
        assert result["review_status_rows"] == {"single": 40}

    def test_cli_refuses_single_reader_labels_with_the_flag(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        gold_csv, predictions_csv = _write_cli_inputs(tmp_path, _single_reader_gold())
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "evaluate_gold.py",
                str(gold_csv),
                str(predictions_csv),
                "--require-independent-review",
            ],
        )
        with pytest.raises(SystemExit) as excinfo:
            evaluate_gold_main()
        assert excinfo.value.code == 2
        captured = capsys.readouterr()
        assert "scoring requires review_status" in captured.err
        assert captured.out == ""

    def test_cli_with_the_flag_scores_reviewed_labels(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        gold_csv, predictions_csv = _write_cli_inputs(tmp_path, _gold_rows())
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "evaluate_gold.py",
                str(gold_csv),
                str(predictions_csv),
                "--require-independent-review",
            ],
        )
        assert evaluate_gold_main() == 0
        result = json.loads(capsys.readouterr().out)
        assert result["independent_review_required"] is True
        assert result["review_status_rows"] == {"reviewed": 40}

    def test_reported_value_must_be_contained_in_gold_snippet(self) -> None:
        gold = _gold_rows()
        gold[0]["snippet"] = "Scope value unavailable"
        with pytest.raises(GoldEvaluationError, match="contained in snippet"):
            validate_gold_rows(gold)

    def test_reported_value_must_be_contained_in_prediction_snippet(self) -> None:
        prediction = _predictions(_gold_rows())[:1]
        prediction[0]["snippet"] = "Scope value unavailable"
        with pytest.raises(GoldEvaluationError, match="contained in snippet"):
            validate_prediction_rows(prediction)

    def test_incomplete_working_rows_are_not_scoreable(self) -> None:
        rows = _gold_rows()
        rows[0]["label_status"] = ""
        for column in (
            "value",
            "unit",
            "value_reported",
            "unit_reported",
            "xpath",
            "snippet",
        ):
            rows[0][column] = ""
        validate_gold_rows(rows, allow_incomplete=True)
        with pytest.raises(GoldEvaluationError, match="label_status"):
            validate_gold_rows(rows)

    def test_absent_rows_make_false_positives_countable(self) -> None:
        gold = _gold_rows()
        predictions = _predictions(gold)
        absent = next(row for row in gold if row["label_status"] == "absent")
        predictions.append(
            {
                **{column: absent[column] for column in PREDICTION_COLUMNS},
                "value": "5",
                "unit": "tCO2e",
                "value_reported": "5",
                "unit_reported": "tCO2e",
                "xpath": "/html/body/p",
                "snippet": "5 tCO2e",
            }
        )
        scores = score_gold(gold, predictions)
        presence = scores["presence"]
        assert isinstance(presence, dict)
        assert presence["false_positive"] == 1
        assert presence["recall"] == 1.0

    def test_wrong_value_is_false_positive_and_false_negative(self) -> None:
        gold = _gold_rows()
        predictions = _predictions(gold)
        predictions[0]["value"] = "999"
        scores = score_gold(gold, predictions)
        exact = scores["exact_fact"]
        assert isinstance(exact, dict)
        assert exact["false_positive"] == 1
        assert exact["false_negative"] == 1

    def test_provenance_resolves_against_exact_report_bytes(self, tmp_path: Path) -> None:
        report = b"<html><body><p>Scope 1 was 123.45 tCO2e</p></body></html>"
        package = tmp_path / "filing.zip"
        member = "reports/report.xhtml"
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr(member, report)
        documents = tmp_path / "documents.parquet"
        pd.DataFrame(
            [
                {
                    "filing_id": "registry:0",
                    "sha256": "a" * 64,
                    "kind": "esef_package",
                    "member": member,
                    "path": str(package),
                }
            ]
        ).to_parquet(documents, index=False)

        rows = [_gold_rows(8)[0]]
        rows[0]["report_sha256"] = hashlib.sha256(report).hexdigest()
        rows[0]["xpath"] = "/html/body/p"
        rows[0]["snippet"] = "Scope 1 was 123.45 tCO2e"
        verify_provenance(rows, documents, gold_rows=True)

        rows[0]["snippet"] = "a number absent from the report"
        with pytest.raises(GoldEvaluationError, match="snippet"):
            verify_provenance(rows, documents, gold_rows=True)


class TestGoldPreparation:
    def test_selection_requires_8_to_10(self) -> None:
        with pytest.raises(GoldPreparationError, match="between 8 and 10"):
            select_strong_filings(pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), 7)

    def test_build_rows_does_not_label(self, tmp_path: Path) -> None:
        report = b"<html><body><p>Scope 1 was 1 tCO2e</p></body></html>"
        package = tmp_path / "report.zip"
        member = "reports/report.xhtml"
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr(member, report)
        selected = pd.DataFrame(
            [
                {
                    "filing_id": "registry:0",
                    "entity_identifier": "LEI",
                    "entity_name": "Company",
                    "country": "IT",
                    "fiscal_year": 2025,
                    "fiscal_period_end": "2025-12-31",
                    "source_url": "https://example.test/report.zip",
                    "sha256": "a" * 64,
                    "verified": True,
                    "kind": "esef_package",
                    "member": member,
                    "path": str(package),
                    "content": "strong",
                    "region_start": 0,
                    "region_end": 100,
                }
            ]
        )
        rows = build_unlabelled_rows(selected)
        assert len(rows) == 5
        assert {row["label_status"] for row in rows} == {""}
        assert {row["value"] for row in rows} == {""}
        assert {row["report_sha256"] for row in rows} == {hashlib.sha256(report).hexdigest()}


class TestSnippetBound:
    """What keeps "the gold set quotes, it does not redistribute" true.

    The snippet is why a label can be re-derived rather than trusted, so it
    cannot be dropped. It is also the one column where source-report text could
    accumulate, and filings.xbrl.org publishes no open licence. The bound is the
    mechanism; the reasoning about scale is only sound while it holds.
    """

    def test_a_real_snippet_is_far_inside_the_bound(self) -> None:
        """Measured: median 16 characters, longest 55 in the first ten rows."""
        assert len("Consommation totale d'energie MWh 118.097 71.444 91.673") < MAX_SNIPPET

    def test_a_snippet_over_the_bound_is_refused(self) -> None:
        rows = build_gold_rows()
        value = "12345"
        rows[0].update(
            label_status="present",
            value=value,
            unit=CANONICAL_UNITS[rows[0]["concept_key"]],
            value_reported=value,
            unit_reported="t CO2e",
            xpath="/html/body/p[1]",
            snippet=value + "x" * MAX_SNIPPET,
            annotator="A",
            review_status="single",
        )
        with pytest.raises(GoldEvaluationError, match="over the"):
            validate_gold_rows(rows, allow_incomplete=True)
