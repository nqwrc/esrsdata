"""Synthetic end-to-end tests for the offline rules smoke runner."""

from __future__ import annotations

import hashlib
import json
import zipfile
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import cast

import pandas as pd
from scripts.run_rules_smoke import (
    inspect_local_reports,
    load_documents,
    main,
    run_smoke,
    verify_facts,
)

from esrsdata.extract import extract_documents

DIRECT_REPORT = b"<html><body><p>Gross Scope 1 GHG emissions: 12 tCO2e</p></body></html>"
PACKAGE_REPORT = b"<html><body><p>Gross Scope 2 GHG emissions: 7 tCO2e</p></body></html>"
NONE_REPORT = b"<html><body><p>Annual financial report.</p></body></html>"
EXTRACTED_AT = datetime(2025, 1, 2, 1, 4, 5, tzinfo=UTC)


def _write_inputs(
    tmp_path: Path,
    *,
    wrong_source_hash: bool = False,
) -> tuple[Path, Path]:
    direct_path = tmp_path / "direct.xhtml"
    direct_path.write_bytes(DIRECT_REPORT)
    package_path = tmp_path / "package.zip"
    member = "reports/report.xhtml"
    with zipfile.ZipFile(package_path, "w") as archive:
        archive.writestr(member, PACKAGE_REPORT)
    none_path = tmp_path / "none.xhtml"
    none_path.write_bytes(NONE_REPORT)

    direct_digest = hashlib.sha256(DIRECT_REPORT).hexdigest()
    if wrong_source_hash:
        direct_digest = "0" * 64
    rows = [
        {
            "filing_id": "registry:package",
            "entity_identifier": "LEI-PACKAGE",
            "entity_name": "Package SE",
            "country": "FI",
            "fiscal_year": 2025,
            "source_url": "https://example.invalid/package.zip",
            "sha256": hashlib.sha256(package_path.read_bytes()).hexdigest(),
            "verified": True,
            "kind": "esef_package",
            "member": member,
            "path": str(package_path),
        },
        {
            "filing_id": "registry:none",
            "entity_identifier": "LEI-NONE",
            "entity_name": "None SE",
            "country": "NL",
            "fiscal_year": 2025,
            "source_url": "https://example.invalid/none.xhtml",
            "sha256": hashlib.sha256(NONE_REPORT).hexdigest(),
            "verified": True,
            "kind": "esef_report",
            "member": None,
            "path": str(none_path),
        },
        {
            "filing_id": "registry:direct",
            "entity_identifier": "LEI-DIRECT",
            "entity_name": "Direct SE",
            "country": "IT",
            "fiscal_year": 2025,
            "source_url": "https://example.invalid/direct.xhtml",
            "sha256": direct_digest,
            "verified": True,
            "kind": "esef_report",
            "member": None,
            "path": str(direct_path),
        },
    ]
    documents_path = tmp_path / "documents.parquet"
    pd.DataFrame(rows).to_parquet(documents_path, index=False)
    sample_path = tmp_path / "sample.parquet"
    pd.DataFrame(
        [
            {"filing_id": row["filing_id"], "fiscal_period_end": date(2025, 12, 31)}
            for row in reversed(rows)
        ]
    ).to_parquet(sample_path, index=False)
    return documents_path, sample_path


def test_smoke_is_offline_grounded_and_reproducible(tmp_path: Path) -> None:
    documents_path, sample_path = _write_inputs(tmp_path)

    first = run_smoke(
        documents_path,
        sample_path,
        expected_documents=3,
        extracted_at=EXTRACTED_AT,
    )
    second = run_smoke(
        documents_path,
        sample_path,
        expected_documents=3,
        extracted_at=EXTRACTED_AT,
    )

    assert first.contract_ok
    pd.testing.assert_frame_equal(first.facts, second.facts)
    assert first.summary == second.summary
    assert first.facts["filing_id"].tolist() == [
        "registry:direct",
        "registry:package",
    ]
    assert set(first.facts["report_sha256"].astype(str)) == {
        hashlib.sha256(DIRECT_REPORT).hexdigest(),
        hashlib.sha256(PACKAGE_REPORT).hexdigest(),
    }
    assert set(first.facts["extracted_at"].astype(str)) == {"2025-01-02 01:04:05+00:00"}

    summary = first.summary
    assert summary["documents"] == 3
    assert summary["documents_with_facts"] == 2
    assert summary["facts"] == 2
    assert summary["triage"] == {
        "documents": {"none": 1, "strong": 2},
        "documents_with_facts": {"strong": 2},
        "facts": {"strong": 2},
    }
    assert summary["unknown_scope2"] == {
        "count": 1,
        "scope2_facts": 1,
        "share_of_scope2_facts": 1.0,
        "share_of_all_facts": 0.5,
    }
    grounding = cast(dict[str, object], summary["grounding"])
    hashes = cast(dict[str, object], summary["hash_verification"])
    accuracy = cast(dict[str, object], summary["accuracy"])
    failures = cast(dict[str, object], summary["failures"])
    assert grounding["facts_passed"] == 2
    assert grounding["facts_failed"] == 0
    assert hashes["failed"] == 0
    assert accuracy["measured"] is False
    assert accuracy["precision"] is None
    assert accuracy["recall"] is None
    assert failures["count"] == 0


def test_main_writes_outputs_and_returns_two_on_hash_failure(tmp_path: Path) -> None:
    documents_path, sample_path = _write_inputs(tmp_path, wrong_source_hash=True)
    facts_output = tmp_path / "facts.parquet"
    summary_output = tmp_path / "summary.json"

    status = main(
        [
            "--documents",
            str(documents_path),
            "--sample",
            str(sample_path),
            "--facts-output",
            str(facts_output),
            "--summary-output",
            str(summary_output),
            "--expected-documents",
            "3",
            "--extracted-at",
            "2025-01-02T03:04:05+02:00",
        ]
    )

    assert status == 2
    assert facts_output.exists()
    assert summary_output.exists()
    summary = cast(dict[str, object], json.loads(summary_output.read_text("utf-8")))
    hashes = cast(dict[str, object], summary["hash_verification"])
    source_hashes = cast(dict[str, object], hashes["source_sha256"])
    grounding = cast(dict[str, object], summary["grounding"])
    assert summary["extracted_at"] == "2025-01-02T01:04:05Z"
    assert hashes["failed"] == 1
    assert source_hashes["failed"] == 1
    assert grounding["facts_failed"] == 0


def test_grounding_audit_rejects_an_unresolved_xpath(tmp_path: Path) -> None:
    documents_path, sample_path = _write_inputs(tmp_path)
    documents = load_documents(
        documents_path,
        sample_path,
        expected_documents=3,
    )
    contexts, hash_audit = inspect_local_reports(documents)
    batch = extract_documents(documents, extracted_at=EXTRACTED_AT)
    original = batch.facts[0]
    broken_provenance = replace(original.provenance, xpath="/html/body/missing")
    broken_fact = replace(original, provenance=broken_provenance)

    grounding = verify_facts([broken_fact], contexts, hash_audit)

    assert grounding.facts_checked == 1
    assert grounding.failed == 1
    assert grounding.xpath_passed == 0
    assert grounding.snippet_passed == 0
    assert grounding.value_passed == 1
