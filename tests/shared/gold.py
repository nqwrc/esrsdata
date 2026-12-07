from scripts.evaluate_gold import CANONICAL_UNITS, GOLD_COLUMNS

from esrsdata.documents import Block, parse_report


def row(concept: str = "scope1", **overrides: str) -> dict[str, str]:
    base = {
        "concept_key": concept,
        "entity_name": "Test AG",
        "country": "DE",
        "fiscal_year": "2024",
        "period_end": "2024-12-31",
        "region_start": "0",
        "region_end": "9999",
        "value": "1100",
        "value_reported": "1 100,0",
        "unit_reported": "t CO2e",
    }
    base.update(overrides)
    return base


def blocks(source: bytes) -> list[Block]:
    return list(parse_report(source).blocks)


def build_gold_rows(filings: int = 8) -> list[dict[str, str]]:
    """A worksheet that validates, so a test can break exactly one thing.

    Eight filings because `validate_gold_rows` requires eight to ten, and every
    concept for each because it requires the universe to be complete per filing.
    Nothing is labelled: a test that wants a label adds it.
    """
    digest = "0" * 64
    rows: list[dict[str, str]] = []
    for filing in range(filings):
        for concept in CANONICAL_UNITS:
            entry = dict.fromkeys(GOLD_COLUMNS, "")
            entry.update(
                filing_id=f"filings.xbrl.org:{filing}",
                entity_identifier=f"{filing:020d}",
                entity_name=f"Filer {filing}",
                country="DE",
                fiscal_year="2024",
                period_end="2024-12-31",
                source_url="https://filings.xbrl.org/x.zip",
                source_sha256=digest,
                report_sha256=digest,
                source_member="reports/report.xhtml",
                triage="strong",
                region_start="0",
                region_end="100",
                concept_key=concept,
            )
            rows.append(entry)
    return rows


def labelled_gold_rows(filings: int = 8) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    concepts = ("scope1", "scope2_location", "scope2_market", "scope3", "energy_total")
    for filing_number in range(filings):
        for concept in concepts:
            present = concept in {"scope1", "scope2_market", "scope3"}
            rows.append(
                {
                    "filing_id": f"registry:{filing_number}",
                    "entity_identifier": f"LEI{filing_number}",
                    "entity_name": f"Company {filing_number}",
                    "country": f"C{filing_number}",
                    "fiscal_year": "2025",
                    "period_end": "2025-12-31",
                    "source_url": f"https://example.test/{filing_number}.zip",
                    "source_sha256": "a" * 64,
                    "report_sha256": "b" * 64,
                    "source_member": "reports/report.xhtml",
                    "triage": "strong",
                    "region_start": "10",
                    "region_end": "100",
                    "concept_key": concept,
                    "label_status": "present" if present else "absent",
                    "value": "123.45" if present else "",
                    "unit": ("MWh" if concept == "energy_total" else "tCO2e") if present else "",
                    "value_reported": "123,45" if present else "",
                    "unit_reported": "t CO2e" if present else "",
                    "xpath": "/html/body/table/tr/td" if present else "",
                    "snippet": "Scope value 123,45 t CO2e" if present else "",
                    "annotator": "human-a",
                    "review_status": "reviewed",
                    "reviewer": "human-b",
                    "notes": "",
                }
            )
    return rows
