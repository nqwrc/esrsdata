"""Tests for the conservative rules-to-gold prediction bridge."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pandas as pd
import pytest
from scripts.bridge_rules_predictions import (
    BRIDGE_VERSION,
    PredictionBridgeError,
    bridge_predictions,
    write_summary,
)

REPORT = b"<html><body><p>Scope 1 was 1,234 tCO2e</p></body></html>"


def _documents(tmp_path: Path) -> tuple[pd.DataFrame, bytes]:
    package = tmp_path / "filing.zip"
    member = "reports/report.xhtml"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr(member, REPORT)
    return (
        pd.DataFrame(
            [
                {
                    "filing_id": "registry:1",
                    "sha256": "a" * 64,
                    "kind": "esef_package",
                    "member": member,
                    "path": str(package),
                }
            ]
        ),
        REPORT,
    )


def _facts() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "concept": "esrs:GrossScope1GreenhouseGasEmissions",
                "period_end": "2025-12-31",
                "value": 1_234_000.0,
                "value_raw": "1,234",
                "unit": "t_CO2e",
                "unit_raw": "tCO2e",
                "source_id": "a" * 64,
                "report_sha256": hashlib.sha256(REPORT).hexdigest(),
                "locator": (
                    "member=reports/report.xhtml;xpath=/html/body/p;chars=12:17;snippet_chars=0:23"
                ),
                "snippet": "Scope 1 was 1,234 tCO2e",
            },
            {
                "concept": "esrsdata:GrossScope2GreenhouseGasEmissions",
                "period_end": "2025-12-31",
                "value": 5.0,
                "value_raw": "5",
                "unit": "t_CO2e",
                "unit_raw": "tCO2e",
                "source_id": "a" * 64,
                "report_sha256": hashlib.sha256(REPORT).hexdigest(),
                "locator": (
                    "member=reports/report.xhtml;xpath=/html/body/p;chars=18:19;snippet_chars=0:33"
                ),
                "snippet": "Scope 2 was 5 tCO2e",
            },
            {
                "concept": "esrs:GrossScope3GreenhouseGasEmissions",
                "period_end": None,
                "value": 10.0,
                "value_raw": "10",
                "unit": "t_CO2e",
                "unit_raw": "tCO2e",
                "source_id": "a" * 64,
                "report_sha256": hashlib.sha256(REPORT).hexdigest(),
                "locator": (
                    "member=reports/report.xhtml;xpath=/html/body/p;chars=18:20;snippet_chars=0:33"
                ),
                "snippet": "Scope 3 was 10 tCO2e",
            },
        ]
    )


def test_bridge_maps_only_exact_current_concepts_and_rehashes_report(
    tmp_path: Path,
) -> None:
    documents, report = _documents(tmp_path)
    rows, summary = bridge_predictions(_facts(), documents)

    assert rows == [
        {
            "filing_id": "registry:1",
            "concept_key": "scope1",
            "period_end": "2025-12-31",
            "value": "1234000",
            "unit": "tCO2e",
            "value_reported": "1,234",
            "unit_reported": "tCO2e",
            "report_sha256": hashlib.sha256(report).hexdigest(),
            "xpath": "/html/body/p",
            "snippet": "Scope 1 was 1,234 tCO2e",
        }
    ]
    assert summary == {
        "bridge_version": BRIDGE_VERSION,
        "input_rows": 3,
        "prediction_rows": 1,
        "excluded_unmapped_concepts": 1,
        "excluded_comparative_rows_without_period_end": 1,
        "excluded_ambiguous_keys": 0,
        "excluded_ambiguous_rows": 0,
    }


def test_bridge_rejects_unit_guessing(tmp_path: Path) -> None:
    documents, _report = _documents(tmp_path)
    facts = _facts().iloc[[0]].copy()
    facts.loc[:, "unit"] = "kg_CO2e"
    with pytest.raises(PredictionBridgeError, match="requires extractor unit"):
        bridge_predictions(facts, documents)


def test_bridge_requires_value_raw_inside_snippet(tmp_path: Path) -> None:
    documents, _report = _documents(tmp_path)
    facts = _facts().iloc[[0]].copy()
    facts.loc[:, "snippet"] = "Scope 1 value missing"
    with pytest.raises(PredictionBridgeError, match="not contained"):
        bridge_predictions(facts, documents)


def test_bridge_rejects_report_digest_mismatch(tmp_path: Path) -> None:
    documents, _report = _documents(tmp_path)
    facts = _facts().iloc[[0]].copy()
    facts.loc[:, "report_sha256"] = "b" * 64
    with pytest.raises(PredictionBridgeError, match="report_sha256 does not match"):
        bridge_predictions(facts, documents)


@pytest.mark.parametrize(
    ("locator", "message"),
    [
        (
            "member=reports/report.xhtml;xpath=/html/body/p;chars=13:18;snippet_chars=0:23",
            "chars do not resolve",
        ),
        (
            "member=reports/report.xhtml;xpath=/html/body/p;chars=12:17;snippet_chars=1:23",
            "snippet_chars do not resolve",
        ),
    ],
)
def test_bridge_rejects_inexact_locator_offsets(
    tmp_path: Path,
    locator: str,
    message: str,
) -> None:
    documents, _report = _documents(tmp_path)
    facts = _facts().iloc[[0]].copy()
    facts.loc[:, "locator"] = locator
    with pytest.raises(PredictionBridgeError, match=message):
        bridge_predictions(facts, documents)


def test_bridge_abstains_on_ambiguous_evaluator_keys(tmp_path: Path) -> None:
    documents, _report = _documents(tmp_path)
    fact = _facts().iloc[[0]]
    rows, summary = bridge_predictions(pd.concat([fact, fact], ignore_index=True), documents)
    assert rows == []
    assert summary["excluded_ambiguous_keys"] == 1
    assert summary["excluded_ambiguous_rows"] == 2


def test_summary_json_is_stable_and_versioned(tmp_path: Path) -> None:
    output = tmp_path / "nested" / "summary.json"
    summary: dict[str, int | str] = {
        "bridge_version": BRIDGE_VERSION,
        "prediction_rows": 3,
    }
    write_summary(output, summary)
    assert json.loads(output.read_text("utf-8")) == summary
    assert output.read_bytes().endswith(b"\n")
