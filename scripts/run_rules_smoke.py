"""Run the deterministic rules extractor over the local 25-report corpus.

This workflow is deliberately offline. It reconstructs fetched Document values
from data/documents.parquet, joins fiscal period ends from data/sample.parquet,
and reads only the local paths recorded there. Its output is a grounding and
coverage smoke test, never an accuracy score.

    python scripts/run_rules_smoke.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from statistics import median
from typing import cast

import pandas as pd

from esrsdata.corpus import Document
from esrsdata.documents import ParsedDocument, parse_report, triage
from esrsdata.extract import (
    UNKNOWN_SCOPE2_CONCEPT,
    ExtractedFact,
    ExtractionBatch,
    extract_documents,
)
from esrsdata.vocab import DEFAULT_VERSION

RUNNER_VERSION = "1.0.0"
DEFAULT_DOCUMENTS = Path("data/documents.parquet")
DEFAULT_SAMPLE = Path("data/sample.parquet")
DEFAULT_FACTS_OUTPUT = Path("data/evaluation/rules_smoke.parquet")
DEFAULT_SUMMARY_OUTPUT = Path("data/evaluation/rules_smoke_summary.json")
DEFAULT_EXTRACTED_AT = "2026-07-28T00:00:00Z"
DEFAULT_EXPECTED_DOCUMENTS = 25

_DOCUMENT_COLUMNS = (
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
)
_SAMPLE_COLUMNS = ("filing_id", "fiscal_period_end")
_HASH = re.compile(r"[0-9a-f]{64}")

SourceKey = tuple[str, str]


class SmokeRunError(RuntimeError):
    """Local smoke inputs cannot satisfy the deterministic run contract."""


@dataclass(frozen=True)
class ReportContext:
    """Local report bytes parsed for triage and fact verification."""

    document: Document
    parsed: ParsedDocument | None
    report_sha256: str | None
    triage: str


@dataclass
class HashAudit:
    """Hash and package-member checks performed before and after extraction."""

    documents_checked: int = 0
    source_sha256_passed: int = 0
    report_documents_read: int = 0
    package_members_checked: int = 0
    package_members_passed: int = 0
    fact_report_sha256_checked: int = 0
    fact_report_sha256_passed: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def failed(self) -> int:
        return (
            self.documents_checked
            - self.source_sha256_passed
            + self.documents_checked
            - self.report_documents_read
            + self.package_members_checked
            - self.package_members_passed
            + self.fact_report_sha256_checked
            - self.fact_report_sha256_passed
        )

    def as_summary(self) -> dict[str, object]:
        return {
            "documents_checked": self.documents_checked,
            "source_sha256": {
                "passed": self.source_sha256_passed,
                "failed": self.documents_checked - self.source_sha256_passed,
            },
            "report_documents": {
                "read": self.report_documents_read,
                "unreadable": self.documents_checked - self.report_documents_read,
            },
            "package_member_selection": {
                "checked": self.package_members_checked,
                "passed": self.package_members_passed,
                "failed": self.package_members_checked - self.package_members_passed,
            },
            "fact_report_sha256": {
                "checked": self.fact_report_sha256_checked,
                "passed": self.fact_report_sha256_passed,
                "failed": (self.fact_report_sha256_checked - self.fact_report_sha256_passed),
            },
            "failed": self.failed,
            "errors": sorted(self.errors),
        }


@dataclass
class GroundingAudit:
    """Independent verification of the value, snippet, and XPath for each fact."""

    facts_checked: int = 0
    facts_passed: int = 0
    xpath_passed: int = 0
    value_passed: int = 0
    snippet_passed: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def failed(self) -> int:
        return self.facts_checked - self.facts_passed

    def as_summary(self) -> dict[str, object]:
        return {
            "facts_checked": self.facts_checked,
            "facts_passed": self.facts_passed,
            "facts_failed": self.failed,
            "checks": {
                "xpath": {
                    "passed": self.xpath_passed,
                    "failed": self.facts_checked - self.xpath_passed,
                },
                "value": {
                    "passed": self.value_passed,
                    "failed": self.facts_checked - self.value_passed,
                },
                "snippet": {
                    "passed": self.snippet_passed,
                    "failed": self.facts_checked - self.snippet_passed,
                },
            },
            "errors": sorted(self.errors),
        }


@dataclass(frozen=True)
class SmokeResult:
    """Materialised smoke artefacts plus their contract verdict."""

    facts: pd.DataFrame
    summary: dict[str, object]
    contract_ok: bool


def _require_columns(frame: pd.DataFrame, columns: Sequence[str], label: str) -> None:
    missing = sorted(set(columns) - set(frame.columns))
    if missing:
        raise SmokeRunError(f"{label} is missing columns: {missing}")


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if text.casefold() in {"", "nan", "nat", "<na>"}:
        return None
    return text


def _required_text(value: object, field_name: str) -> str:
    text = _optional_text(value)
    if text is None:
        raise SmokeRunError(f"{field_name} is empty")
    return text


def _optional_int(value: object, field_name: str) -> int | None:
    text = _optional_text(value)
    if text is None:
        return None
    try:
        parsed = float(text)
    except ValueError as exc:
        raise SmokeRunError(f"{field_name} is not an integer: {text!r}") from exc
    if not parsed.is_integer():
        raise SmokeRunError(f"{field_name} is not an integer: {text!r}")
    return int(parsed)


def _optional_date(value: object, field_name: str) -> date | None:
    text = _optional_text(value)
    if text is None:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError as exc:
        raise SmokeRunError(f"{field_name} is not an ISO date: {text!r}") from exc


def _required_bool(value: object, field_name: str) -> bool:
    text = _required_text(value, field_name).casefold()
    if text in {"true", "1"}:
        return True
    if text in {"false", "0"}:
        return False
    raise SmokeRunError(f"{field_name} is not boolean: {text!r}")


def _source_key(document: Document) -> SourceKey:
    return document.sha256, document.source_url


def load_documents(
    documents_path: Path,
    sample_path: Path,
    *,
    expected_documents: int = DEFAULT_EXPECTED_DOCUMENTS,
) -> list[Document]:
    """Reconstruct local Documents and join the authoritative fiscal period end."""
    if expected_documents < 1:
        raise SmokeRunError("expected_documents must be positive")
    documents_frame = pd.read_parquet(documents_path)
    sample_frame = pd.read_parquet(sample_path)
    _require_columns(documents_frame, _DOCUMENT_COLUMNS, "documents")
    _require_columns(sample_frame, _SAMPLE_COLUMNS, "sample")

    if documents_frame["filing_id"].duplicated().any():
        raise SmokeRunError("documents.filing_id must be unique")
    if sample_frame["filing_id"].duplicated().any():
        raise SmokeRunError("sample.filing_id must be unique")

    periods = sample_frame.loc[:, list(_SAMPLE_COLUMNS)]
    merged = documents_frame.loc[:, list(_DOCUMENT_COLUMNS)].merge(
        periods,
        on="filing_id",
        how="left",
        validate="one_to_one",
        indicator=True,
    )
    missing_period_rows = merged.loc[merged["_merge"].ne("both"), "filing_id"]
    if not missing_period_rows.empty:
        missing = sorted(str(value) for value in missing_period_rows.tolist())
        raise SmokeRunError(f"sample has no fiscal_period_end row for: {missing}")
    merged = merged.drop(columns="_merge").sort_values("filing_id", kind="stable")
    if len(merged) != expected_documents:
        raise SmokeRunError(f"expected {expected_documents} documents, found {len(merged)}")

    records = cast(list[dict[str, object]], merged.to_dict(orient="records"))
    documents: list[Document] = []
    seen_keys: set[SourceKey] = set()
    for record in records:
        filing_id = _required_text(record["filing_id"], "documents.filing_id")
        source_url = _required_text(record["source_url"], f"{filing_id}.source_url")
        source_sha256 = _required_text(record["sha256"], f"{filing_id}.sha256")
        if not _HASH.fullmatch(source_sha256):
            raise SmokeRunError(f"{filing_id}.sha256 is not a lowercase SHA-256")
        kind = _required_text(record["kind"], f"{filing_id}.kind")
        if kind not in {"esef_package", "esef_report"}:
            raise SmokeRunError(f"{filing_id}.kind is unsupported: {kind!r}")
        member = _optional_text(record["member"])
        if kind == "esef_package" and member is None:
            raise SmokeRunError(f"{filing_id}.member is required for an ESEF package")
        document = Document(
            filing_id=filing_id,
            entity_identifier=_optional_text(record["entity_identifier"]),
            entity_name=_optional_text(record["entity_name"]),
            country=_optional_text(record["country"]),
            fiscal_year=_optional_int(record["fiscal_year"], f"{filing_id}.fiscal_year"),
            fiscal_period_end=_optional_date(
                record["fiscal_period_end"], f"{filing_id}.fiscal_period_end"
            ),
            source_url=source_url,
            sha256=source_sha256,
            verified=_required_bool(record["verified"], f"{filing_id}.verified"),
            path=Path(_required_text(record["path"], f"{filing_id}.path")),
            kind=kind,
            member=member,
        )
        key = _source_key(document)
        if key in seen_keys:
            raise SmokeRunError(f"source identity {source_sha256} and {source_url} is not unique")
        seen_keys.add(key)
        documents.append(document)
    return documents


def _read_exact_report(document: Document) -> tuple[bytes, bool]:
    if document.kind == "esef_report":
        return document.path.read_bytes(), True
    if document.kind != "esef_package" or document.member is None:
        raise SmokeRunError(f"{document.filing_id}: unsupported document identity")
    with zipfile.ZipFile(document.path) as archive:
        member_bytes = archive.read(document.member)
    return member_bytes, document.read_report() == member_bytes


def inspect_local_reports(
    documents: Sequence[Document],
) -> tuple[dict[SourceKey, ReportContext], HashAudit]:
    """Read and hash every local source and exact report member without network I/O."""
    contexts: dict[SourceKey, ReportContext] = {}
    total = len(documents)
    audit = HashAudit(documents_checked=total)
    for position, document in enumerate(documents, start=1):
        print(
            f"\r  inspecting local reports {position}/{total}", end="", flush=True, file=sys.stderr
        )
        key = _source_key(document)
        try:
            source_digest = hashlib.sha256(document.path.read_bytes()).hexdigest()
        except OSError as exc:
            audit.errors.append(f"{document.filing_id}: cannot read source bytes: {exc}")
        else:
            if source_digest == document.sha256:
                audit.source_sha256_passed += 1
            else:
                audit.errors.append(
                    f"{document.filing_id}: source SHA-256 is {source_digest}, "
                    f"expected {document.sha256}"
                )

        parsed: ParsedDocument | None = None
        report_sha256: str | None = None
        triage_label = "unavailable"
        try:
            report_bytes, member_matches = _read_exact_report(document)
            if document.kind == "esef_package":
                audit.package_members_checked += 1
                if member_matches:
                    audit.package_members_passed += 1
                else:
                    audit.errors.append(
                        f"{document.filing_id}: stored package member differs from "
                        "the report selected by the package reader"
                    )
            report_sha256 = hashlib.sha256(report_bytes).hexdigest()
            parsed = parse_report(report_bytes)
            triage_label = triage(parsed)
            audit.report_documents_read += 1
        except Exception as exc:
            audit.errors.append(
                f"{document.filing_id}: cannot read or parse local report: "
                f"{type(exc).__name__}: {exc}"
            )
        contexts[key] = ReportContext(
            document=document,
            parsed=parsed,
            report_sha256=report_sha256,
            triage=triage_label,
        )
    return contexts, audit


def verify_facts(
    facts: Sequence[ExtractedFact],
    contexts: dict[SourceKey, ReportContext],
    hash_audit: HashAudit,
) -> GroundingAudit:
    """Verify every fact independently against the locally parsed report bytes."""
    total = len(facts)
    grounding = GroundingAudit(facts_checked=total)
    hash_audit.fact_report_sha256_checked = total
    for position, fact in enumerate(facts, start=1):
        print(f"\r  verifying facts {position}/{total}", end="", flush=True, file=sys.stderr)
        provenance = fact.provenance
        context = contexts.get((provenance.source_id, provenance.source_url))
        prefix = f"fact {position} ({provenance.source_id})"
        if context is None or context.parsed is None or context.report_sha256 is None:
            grounding.errors.append(f"{prefix}: local parsed report is unavailable")
            hash_audit.errors.append(f"{prefix}: report SHA-256 cannot be verified")
            continue

        if provenance.report_sha256 == context.report_sha256:
            hash_audit.fact_report_sha256_passed += 1
        else:
            hash_audit.errors.append(
                f"{prefix}: report SHA-256 is {provenance.report_sha256}, "
                f"expected {context.report_sha256}"
            )

        parsed = context.parsed
        anchored_blocks = [block for block in parsed.blocks if block.xpath == provenance.xpath]
        xpath_ok = len(anchored_blocks) == 1
        if xpath_ok:
            grounding.xpath_passed += 1
            block = anchored_blocks[0]
        else:
            block = None
            grounding.errors.append(
                f"{prefix}: XPath {provenance.xpath!r} resolves to {len(anchored_blocks)} blocks"
            )

        value_ok = (
            0 <= provenance.char_start < provenance.char_end <= len(parsed.text)
            and parsed.slice(provenance.char_start, provenance.char_end) == fact.value_raw
            and fact.value_raw in provenance.snippet
        )
        if value_ok:
            grounding.value_passed += 1
        else:
            grounding.errors.append(
                f"{prefix}: value_raw does not resolve at chars or occur in snippet"
            )

        snippet_ok = (
            0 <= provenance.snippet_start <= provenance.snippet_end <= len(parsed.text)
            and parsed.slice(provenance.snippet_start, provenance.snippet_end) == provenance.snippet
            and block is not None
            and block.start <= provenance.snippet_start
            and provenance.snippet_end <= block.end
        )
        if snippet_ok:
            grounding.snippet_passed += 1
        else:
            grounding.errors.append(f"{prefix}: snippet does not resolve inside the XPath node")

        if xpath_ok and value_ok and snippet_ok:
            grounding.facts_passed += 1
    return grounding


def _counts(values: Sequence[str]) -> dict[str, int]:
    return dict(sorted(Counter(values).items()))


def _enrich_facts(
    batch: ExtractionBatch,
    contexts: dict[SourceKey, ReportContext],
) -> pd.DataFrame:
    frame = batch.frame()
    filing_ids: list[str] = []
    triage_labels: list[str] = []
    for fact in batch.facts:
        key = (fact.provenance.source_id, fact.provenance.source_url)
        context = contexts.get(key)
        filing_ids.append(context.document.filing_id if context is not None else "")
        triage_labels.append(context.triage if context is not None else "unavailable")
    frame.insert(0, "filing_id", pd.Series(filing_ids, dtype="string[pyarrow]"))
    frame["triage"] = pd.Series(triage_labels, dtype="string[pyarrow]")
    if not frame.empty:
        frame = frame.sort_values(
            ["filing_id", "concept", "fiscal_year", "basis", "value", "locator"],
            kind="stable",
            na_position="last",
        ).reset_index(drop=True)
    return frame


def _failure_rows(
    batch: ExtractionBatch,
    contexts: dict[SourceKey, ReportContext],
) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for failure in batch.failures:
        context = contexts.get((failure.source_id, failure.source_url))
        rows.append(
            {
                "filing_id": context.document.filing_id if context is not None else "",
                "source_id": failure.source_id,
                "source_url": failure.source_url,
                "reason": failure.reason,
            }
        )
    return sorted(rows, key=lambda row: (row["filing_id"], row["source_id"]))


def _input_identity(path: Path) -> dict[str, str]:
    return {
        "path": str(path),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }


def _summary(
    *,
    documents_path: Path,
    sample_path: Path,
    documents: Sequence[Document],
    batch: ExtractionBatch,
    facts_frame: pd.DataFrame,
    contexts: dict[SourceKey, ReportContext],
    hash_audit: HashAudit,
    grounding_audit: GroundingAudit,
    extracted_at: datetime,
    vocab_version: str,
    min_confidence: float,
) -> dict[str, object]:
    fact_triage = [
        contexts[(fact.provenance.source_id, fact.provenance.source_url)].triage
        for fact in batch.facts
    ]
    document_triage = [context.triage for context in contexts.values()]
    fact_source_keys = {
        (fact.provenance.source_id, fact.provenance.source_url) for fact in batch.facts
    }
    documents_with_facts_triage = [contexts[key].triage for key in fact_source_keys]
    concepts = [fact.concept for fact in batch.facts]
    methods = [fact.extraction_method for fact in batch.facts]
    bases = [fact.basis for fact in batch.facts]
    unknown_scope2 = sum(fact.concept == UNKNOWN_SCOPE2_CONCEPT for fact in batch.facts)
    scope2_facts = sum("Scope2" in fact.concept for fact in batch.facts)
    confidences = [fact.confidence for fact in batch.facts]
    failures = _failure_rows(batch, contexts)
    return {
        "runner_version": RUNNER_VERSION,
        "backend": "rules",
        "classification": "unlabelled grounding and coverage smoke test",
        "extracted_at": extracted_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "parameters": {
            "vocab_version": vocab_version,
            "min_confidence": min_confidence,
        },
        "inputs": {
            "documents": _input_identity(documents_path),
            "sample": _input_identity(sample_path),
        },
        "documents": len(documents),
        "documents_with_facts": len(fact_source_keys),
        "facts": len(batch.facts),
        "triage": {
            "documents": _counts(document_triage),
            "documents_with_facts": _counts(documents_with_facts_triage),
            "facts": _counts(fact_triage),
        },
        "facts_by_concept": _counts(concepts),
        "facts_by_method": _counts(methods),
        "facts_by_basis": _counts(bases),
        "unknown_scope2": {
            "count": unknown_scope2,
            "scope2_facts": scope2_facts,
            "share_of_scope2_facts": (unknown_scope2 / scope2_facts if scope2_facts else None),
            "share_of_all_facts": (unknown_scope2 / len(batch.facts) if batch.facts else None),
        },
        "confidence": {
            "min": min(confidences) if confidences else None,
            "median": median(confidences) if confidences else None,
            "max": max(confidences) if confidences else None,
        },
        "corroborated_facts": sum(fact.corroboration_count > 1 for fact in batch.facts),
        "failures": {
            "count": len(failures),
            "documents": failures,
        },
        "hash_verification": hash_audit.as_summary(),
        "grounding": grounding_audit.as_summary(),
        "accuracy": {
            "measured": False,
            "precision": None,
            "recall": None,
            "reason": (
                "No human-reviewed labels are used by this smoke run; fact counts "
                "and grounding checks are not accuracy metrics."
            ),
        },
        "facts_output_rows": len(facts_frame),
    }


def parse_extracted_at(value: str) -> datetime:
    """Parse a timezone-aware ISO timestamp and normalise it to UTC."""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise SmokeRunError(f"extracted_at is not an ISO timestamp: {value!r}") from exc
    if parsed.tzinfo is None:
        raise SmokeRunError("extracted_at must include a timezone")
    return parsed.astimezone(UTC)


def run_smoke(
    documents_path: Path,
    sample_path: Path,
    *,
    expected_documents: int = DEFAULT_EXPECTED_DOCUMENTS,
    extracted_at: datetime,
    vocab_version: str = DEFAULT_VERSION,
    min_confidence: float = 0.0,
) -> SmokeResult:
    """Execute the public rules backend and independently audit its local evidence."""
    if extracted_at.tzinfo is None:
        raise SmokeRunError("extracted_at must include a timezone")
    if not 0.0 <= min_confidence <= 1.0:
        raise SmokeRunError("min_confidence must be between zero and one")
    documents = load_documents(
        documents_path,
        sample_path,
        expected_documents=expected_documents,
    )
    contexts, hash_audit = inspect_local_reports(documents)
    print(file=sys.stderr)
    batch = extract_documents(
        documents,
        vocab_version=vocab_version,
        min_confidence=min_confidence,
        extracted_at=extracted_at.astimezone(UTC),
        progress=lambda done, total: print(
            f"\r  extracting documents {done}/{total}", end="", flush=True, file=sys.stderr
        ),
    )
    print(file=sys.stderr)
    grounding_audit = verify_facts(batch.facts, contexts, hash_audit)
    print(file=sys.stderr)
    frame = _enrich_facts(batch, contexts)
    summary = _summary(
        documents_path=documents_path,
        sample_path=sample_path,
        documents=documents,
        batch=batch,
        facts_frame=frame,
        contexts=contexts,
        hash_audit=hash_audit,
        grounding_audit=grounding_audit,
        extracted_at=extracted_at,
        vocab_version=vocab_version,
        min_confidence=min_confidence,
    )
    return SmokeResult(
        facts=frame,
        summary=summary,
        contract_ok=hash_audit.failed == 0 and grounding_audit.failed == 0,
    )


def write_outputs(
    result: SmokeResult,
    facts_output: Path,
    summary_output: Path,
) -> None:
    """Write stable parquet and sorted JSON artefacts."""
    facts_output.parent.mkdir(parents=True, exist_ok=True)
    summary_output.parent.mkdir(parents=True, exist_ok=True)
    result.facts.to_parquet(facts_output, index=False, engine="pyarrow", compression="zstd")
    summary_output.write_text(
        json.dumps(result.summary, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--documents", type=Path, default=DEFAULT_DOCUMENTS)
    parser.add_argument("--sample", type=Path, default=DEFAULT_SAMPLE)
    parser.add_argument("--facts-output", type=Path, default=DEFAULT_FACTS_OUTPUT)
    parser.add_argument("--summary-output", type=Path, default=DEFAULT_SUMMARY_OUTPUT)
    parser.add_argument("--expected-documents", type=int, default=DEFAULT_EXPECTED_DOCUMENTS)
    parser.add_argument("--extracted-at", default=DEFAULT_EXTRACTED_AT)
    parser.add_argument("--vocab", default=DEFAULT_VERSION)
    parser.add_argument("--min-confidence", type=float, default=0.0)
    args = parser.parse_args(argv)

    try:
        extracted_at = parse_extracted_at(str(args.extracted_at))
        result = run_smoke(
            Path(args.documents),
            Path(args.sample),
            expected_documents=int(args.expected_documents),
            extracted_at=extracted_at,
            vocab_version=str(args.vocab),
            min_confidence=float(args.min_confidence),
        )
        write_outputs(result, Path(args.facts_output), Path(args.summary_output))
    except (OSError, SmokeRunError, ValueError) as exc:
        print(f"rules smoke error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result.summary, indent=2, sort_keys=True))
    if not result.contract_ok:
        print(
            "rules smoke failed local hash or grounding verification",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
