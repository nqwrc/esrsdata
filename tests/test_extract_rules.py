"""End-to-end tests for deterministic, grounded XHTML extraction."""

from __future__ import annotations

import hashlib
import zipfile
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd

from esrsdata.corpus import Document
from esrsdata.documents import Region, parse_report
from esrsdata.extract import (
    UNKNOWN_SCOPE2_CONCEPT,
    ExtractionSource,
    RulesExtractor,
    detect_tables,
    extract_documents,
)
from esrsdata.extract.rules import _classify
from esrsdata.vocab import load

SOURCE_ID = "a" * 64
REPORT_SHA256 = "c" * 64
NOW = datetime(2026, 7, 28, 12, tzinfo=UTC)


def source() -> ExtractionSource:
    return ExtractionSource(
        source_id=SOURCE_ID,
        report_sha256=REPORT_SHA256,
        source_url="https://example.invalid/report.zip",
        member="reports/report.xhtml",
        entity_lei="529900T8BM49AURSDO55",
        entity_name="Example SE",
        country="NL",
        reported_in_fy=2025,
        period_end=date(2025, 12, 31),
    )


def full_region(text_length: int) -> Region:
    return Region(start=0, end=text_length, score=1.0, markers={})


EMISSIONS_TABLE = b"""
<html><body>
<table>
  <tr><th>Metric (kt CO2e)</th><th>2025</th><th>2024</th></tr>
  <tr><td>Gross Scope 1 GHG emissions</td><td>1,234</td><td>1,100</td></tr>
  <tr><td>Scope 2 GHG emissions (kt CO2e)</td><td>-</td><td>-</td></tr>
  <tr><td>Gross location-based emissions</td><td>800</td><td>750</td></tr>
  <tr><td>Gross market-based emissions</td><td>500</td><td>550</td></tr>
  <tr><td>Gross Scope 3 GHG emissions</td><td>9,000</td><td>8,000</td></tr>
  <tr><td>Total GHG emissions (location-based)</td><td>11,034</td><td>9,850</td></tr>
  <tr><td>Scope 2 GHG emissions</td><td>600</td><td>610</td></tr>
</table>
<p>Gross Scope 1 GHG emissions were 1,234 ktCO2e.</p>
<p>Scope 3 category 1 purchased goods emissions were 777 ktCO2e.</p>
<p>Scope 1 reduction target: 42% by 2030.</p>
</body></html>
"""

ENERGY_TABLE = b"""
<html><body>
<table>
  <tr><th>Metric (MWh)</th><th>2025</th><th>2024</th></tr>
  <tr><td>Total energy consumption</td><td>1 200 000</td><td>1 100 000</td></tr>
  <tr><td>Energy consumption from fossil sources</td><td>700 000</td><td>680 000</td></tr>
  <tr><td>Energy consumption from nuclear sources</td><td>100 000</td><td>90 000</td></tr>
  <tr><td>Energy consumption from renewable sources</td><td>400 000</td><td>330 000</td></tr>
</table>
</body></html>
"""


class TestClassify:
    def test_classify_guard_clauses(self) -> None:
        vocab = load()
        assert _classify("   ", vocab) is None
        assert _classify("Emissions intensity", vocab) is None
        assert _classify("Percentage of emissions", vocab) is None
        assert _classify("Reduction target", vocab) is None
        assert _classify("Energy production", vocab) is None

    def test_classify_energy(self) -> None:
        vocab = load()
        fossil = _classify("Energy consumption from fossil sources", vocab)
        assert fossil is not None
        assert fossil.concept == "esrs:EnergyConsumptionFromFossilSources"

        nuclear = _classify("Nuclear energy consumption", vocab)
        assert nuclear is not None
        assert nuclear.concept == "esrs:EnergyConsumptionFromNuclearSources"

        renewable = _classify("Renewable energy consumption", vocab)
        assert renewable is not None
        assert renewable.concept == "esrs:EnergyConsumptionFromRenewableSources"

        total_energy = _classify("Total energy consumption", vocab)
        assert total_energy is not None
        assert total_energy.concept == "esrs:EnergyConsumptionRelatedToOwnOperations"

    def test_energy_phrase_without_consumption_never_falls_through_to_ghg(self) -> None:
        """Regression: refactor #68 let a rejected energy label be re-read as GHG.

        Soitec, FY2025 (filings.xbrl.org:25130): a renewable-energy purchase that
        *reduced* market-based Scope 2 by about 15,000 tCO2eq was extracted as the
        market-based Scope 2 total. The energy branch matched, rejected the label
        (no consumption), and the GHG branch then accepted it. It must stay None.
        """
        vocab = load()
        sentence = (
            "Sur l'année calendaire 2025, l'achat d'énergie d'origine renouvelable "
            "à Bernin et Singapour a permis de réduire d'environ 15 000 tCO2eq les "
            "émissions scope 2 de Soitec en approche market-based."
        )
        assert _classify(sentence, vocab) is None

    def test_classify_ghg(self) -> None:
        vocab = load()
        total_ghg = _classify("Total GHG emissions", vocab)
        assert total_ghg is not None
        assert total_ghg.concept == "esrs:GrossGreenhouseGasEmissions"
        assert total_ghg.basis == "unknown"

        scope1 = _classify("Gross Scope 1 GHG emissions", vocab)
        assert scope1 is not None
        assert scope1.concept == "esrs:GrossScope1GreenhouseGasEmissions"

        scope2 = _classify("Scope 2 GHG emissions (location-based)", vocab)
        assert scope2 is not None
        assert scope2.concept == "esrs:GrossLocationBasedScope2GreenhouseGasEmissions"
        assert scope2.basis == "location_based"

        scope3 = _classify("Gross Scope 3 GHG emissions", vocab)
        assert scope3 is not None
        assert scope3.concept == "esrs:GrossScope3GreenhouseGasEmissions"

        scope_multiple = _classify("Scope 1 and 2 emissions", vocab)
        assert scope_multiple is None


class TestTableDetection:
    def test_reconstructs_rows_cells_and_nested_blocks_from_xpaths(self) -> None:
        parsed = parse_report(
            b"<html><body><table><tbody><tr><td><div>Scope 1</div>"
            b"<div>emissions</div></td><td><p>100</p></td></tr></tbody></table></body></html>"
        )
        tables = detect_tables(parsed)
        assert len(tables) == 1
        assert len(tables[0].rows) == 1
        assert [cell.text for cell in tables[0].rows[0].cells] == [
            "Scope 1 emissions",
            "100",
        ]

    def test_header_and_body_row_one_do_not_merge(self) -> None:
        parsed = parse_report(
            b"<html><body><table><thead><tr><th>Metric</th><th>2025</th></tr></thead>"
            b"<tbody><tr><td>Gross Scope 1 emissions</td><td>100</td></tr></tbody>"
            b"</table></body></html>"
        )
        table = detect_tables(parsed)[0]
        assert len(table.rows) == 2
        assert table.rows[0].xpath.endswith("/thead/tr")
        assert table.rows[1].xpath.endswith("/tbody/tr")


class TestRulesExtractor:
    def test_extracts_scopes_bases_total_and_comparatives(self) -> None:
        parsed = parse_report(EMISSIONS_TABLE)
        facts = RulesExtractor().extract(
            parsed,
            source=source(),
            region=full_region(len(parsed.text)),
            extracted_at=NOW,
        )

        current = {(fact.concept, fact.basis): fact for fact in facts if fact.fiscal_year == 2025}
        assert current[("esrs:GrossScope1GreenhouseGasEmissions", "na")].value == 1_234_000
        assert (
            current[("esrs:GrossLocationBasedScope2GreenhouseGasEmissions", "location_based")].value
            == 800_000
        )
        assert (
            current[("esrs:GrossMarketBasedScope2GreenhouseGasEmissions", "market_based")].value
            == 500_000
        )
        assert current[("esrs:GrossScope3GreenhouseGasEmissions", "na")].value == 9_000_000
        assert current[("esrs:GrossGreenhouseGasEmissions", "location_based")].value == 11_034_000
        assert current[(UNKNOWN_SCOPE2_CONCEPT, "unknown")].value == 600_000

        comparative = [
            fact
            for fact in facts
            if fact.concept == "esrs:GrossScope1GreenhouseGasEmissions" and fact.fiscal_year == 2024
        ]
        assert len(comparative) == 1
        assert comparative[0].value == 1_100_000
        assert comparative[0].period_end is None

    def test_keeps_the_best_locator_and_counts_distinct_corroboration(self) -> None:
        parsed = parse_report(EMISSIONS_TABLE)
        scope1_2025 = next(
            fact
            for fact in RulesExtractor().extract(
                parsed,
                source=source(),
                region=full_region(len(parsed.text)),
                extracted_at=NOW,
            )
            if fact.concept == "esrs:GrossScope1GreenhouseGasEmissions" and fact.fiscal_year == 2025
        )
        assert scope1_2025.extraction_method == "table"
        assert scope1_2025.corroboration_count == 2
        assert scope1_2025.confidence > 0.9

    def test_every_fact_has_exact_findable_provenance(self) -> None:
        parsed = parse_report(EMISSIONS_TABLE)
        facts = RulesExtractor().extract(
            parsed,
            source=source(),
            region=full_region(len(parsed.text)),
            extracted_at=NOW,
        )
        assert facts
        for fact in facts:
            assert fact.provenance.is_grounded(parsed, fact.value_raw)
            block = next(block for block in parsed.blocks if block.xpath == fact.provenance.xpath)
            assert block.start <= fact.provenance.snippet_start
            assert fact.provenance.snippet_end <= block.end
            assert fact.value_raw in fact.provenance.snippet
            assert fact.provenance.snippet == block.text
            assert (
                parsed.slice(fact.provenance.snippet_start, fact.provenance.snippet_end)
                == fact.provenance.snippet
            )
            assert fact.provenance.xpath.startswith("/html/")
            assert "member=reports/report.xhtml" in fact.provenance.locator

    def test_scope3_categories_and_percentage_targets_are_not_totals(self) -> None:
        parsed = parse_report(EMISSIONS_TABLE)
        facts = RulesExtractor().extract(
            parsed,
            source=source(),
            region=full_region(len(parsed.text)),
            extracted_at=NOW,
        )
        assert all(fact.value != 777_000 for fact in facts)
        assert all(fact.value != 42 for fact in facts)

    def test_rejects_shares_intensities_targets_subcomponents_and_production(self) -> None:
        parsed = parse_report(
            """<html><body><table>
            <tr><th>Metric (MWh)</th><th>2025</th></tr>
            <tr><td>Share of fossil sources in total energy consumption (%)</td><td>64</td></tr>
            <tr><td>Renewable energy production</td><td>277</td></tr>
            <tr><td>Total energy consumption intensity (MWh/EUR)</td><td>0.004</td></tr>
            <tr><td>Gross Scope 3 emissions target by 2030</td><td>950</td></tr>
            <tr><td>Gross Scope 1 emissions - stationary combustion</td><td>123</td></tr>
            <tr><td>Les émissions totales du Scope 3 représentent 96 % du total</td><td>26</td></tr>
            </table></body></html>""".encode()
        )
        facts = RulesExtractor().extract(
            parsed,
            source=source(),
            region=full_region(len(parsed.text)),
            extracted_at=NOW,
        )
        assert facts == []

    def test_unknown_scope2_is_never_imputed_and_has_lower_confidence(self) -> None:
        parsed = parse_report(EMISSIONS_TABLE)
        unknown = next(
            fact
            for fact in RulesExtractor().extract(
                parsed,
                source=source(),
                region=full_region(len(parsed.text)),
                extracted_at=NOW,
            )
            if fact.concept == UNKNOWN_SCOPE2_CONCEPT and fact.fiscal_year == 2025
        )
        assert unknown.basis == "unknown"
        assert unknown.confidence <= 0.68

    def test_scope2_basis_can_come_from_an_explicit_adjacent_statement(self) -> None:
        parsed = parse_report(
            b"<html><body>"
            b"<p>Scope 2 emissions are calculated using the market-based method.</p>"
            b"<p>Gross Scope 2 GHG emissions were 100 tCO2e.</p>"
            b"</body></html>"
        )
        facts = RulesExtractor().extract(
            parsed,
            source=source(),
            region=full_region(len(parsed.text)),
            extracted_at=NOW,
        )

        assert len(facts) == 1
        assert facts[0].concept == "esrs:GrossMarketBasedScope2GreenhouseGasEmissions"
        assert facts[0].basis == "market_based"

    def test_scope2_basis_is_not_borrowed_from_an_unrelated_adjacent_block(self) -> None:
        parsed = parse_report(
            b"<html><body>"
            b"<p>The market-based electricity procurement programme continues.</p>"
            b"<p>Gross Scope 2 GHG emissions were 100 tCO2e.</p>"
            b"</body></html>"
        )
        facts = RulesExtractor().extract(
            parsed,
            source=source(),
            region=full_region(len(parsed.text)),
            extracted_at=NOW,
        )

        assert len(facts) == 1
        assert facts[0].concept == UNKNOWN_SCOPE2_CONCEPT
        assert facts[0].basis == "unknown"

    def test_extracts_all_four_energy_concepts_without_intensity(self) -> None:
        parsed = parse_report(ENERGY_TABLE)
        facts = RulesExtractor().extract(
            parsed,
            source=source(),
            region=full_region(len(parsed.text)),
            extracted_at=NOW,
        )
        current = {fact.concept: fact.value for fact in facts if fact.fiscal_year == 2025}
        assert current == {
            "esrs:EnergyConsumptionRelatedToOwnOperations": 1_200_000,
            "esrs:EnergyConsumptionFromFossilSources": 700_000,
            "esrs:EnergyConsumptionFromNuclearSources": 100_000,
            "esrs:EnergyConsumptionFromRenewableSources": 400_000,
        }

    def test_adjacent_divs_are_a_conservative_styled_table_fallback(self) -> None:
        parsed = parse_report(
            b"<html><body><div>Gross Scope 1 GHG emissions (tCO2e)</div>"
            b"<div>2025</div><div>7 500</div></body></html>"
        )
        facts = RulesExtractor().extract(
            parsed,
            source=source(),
            region=full_region(len(parsed.text)),
            extracted_at=NOW,
        )
        assert len(facts) == 1
        assert facts[0].value == 7_500
        assert facts[0].extraction_method == "regex"

    def test_indicator_and_confidence_filters_apply_after_grounding(self) -> None:
        parsed = parse_report(EMISSIONS_TABLE)
        facts = RulesExtractor().extract(
            parsed,
            source=source(),
            region=full_region(len(parsed.text)),
            indicators=["esrs:GrossLocationBasedScope2GreenhouseGasEmissions"],
            min_confidence=0.7,
            extracted_at=NOW,
        )
        assert {fact.concept for fact in facts} == {
            "esrs:GrossLocationBasedScope2GreenhouseGasEmissions"
        }


class TestCorpusAPI:
    def test_batch_returns_dataframe_schema_and_preserves_failures(
        self, tmp_path: Path, document_builder: Callable[..., Document]
    ) -> None:
        path = tmp_path / "report.xhtml"
        path.write_bytes(b"<html><body><p>Gross Scope 1 GHG emissions: 12 tCO2e</p></body></html>")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        good = document_builder(fiscal_period_end=date(2025, 12, 31), sha256=digest, path=path)
        missing = document_builder(
            filing_id="example:2",
            entity_identifier=None,
            entity_name=None,
            country=None,
            source_url="https://example.invalid/missing.xhtml",
            sha256="b" * 64,
            verified=False,
            path=tmp_path / "missing.xhtml",
        )

        batch = extract_documents([good, missing], extracted_at=NOW)
        frame = batch.frame()
        assert isinstance(frame, pd.DataFrame)
        assert frame.loc[0, "value"] == 12
        assert frame.loc[0, "source_id"] == digest
        assert frame.loc[0, "report_sha256"] == digest
        assert len(frame.attrs["failures"]) == 1
        assert frame.attrs["failures"][0].source_id == "b" * 64

    def test_package_keeps_package_and_report_member_hashes_distinct(
        self, tmp_path: Path, document_builder: Callable[..., Document]
    ) -> None:
        report = b"<html><body><p>Gross Scope 1 GHG emissions: 12 tCO2e</p></body></html>"
        path = tmp_path / "filing.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("reports/report.xhtml", report)
        package_digest = hashlib.sha256(path.read_bytes()).hexdigest()
        report_digest = hashlib.sha256(report).hexdigest()
        document = document_builder(
            filing_id="example:package",
            fiscal_period_end=date(2025, 12, 31),
            source_url="https://example.invalid/filing.zip",
            sha256=package_digest,
            path=path,
            kind="esef_package",
            member="reports/report.xhtml",
        )

        batch = extract_documents([document], extracted_at=NOW)
        frame = batch.frame()
        assert frame.attrs["failures"] == []
        assert frame.loc[0, "source_id"] == package_digest
        assert frame.loc[0, "report_sha256"] == report_digest
        assert frame.loc[0, "source_kind"] == "esef_package"
        assert package_digest != report_digest
        locator = frame.loc[0, "locator"]
        assert isinstance(locator, str)
        assert "member=reports/report.xhtml" in locator

    def test_corrupt_package_is_retained_as_a_failure(
        self, tmp_path: Path, document_builder: Callable[..., Document]
    ) -> None:
        path = tmp_path / "corrupt.zip"
        path.write_bytes(b"this is not a zip archive")
        corrupt = document_builder(
            filing_id="example:corrupt",
            entity_identifier=None,
            entity_name=None,
            country=None,
            source_url="https://example.invalid/corrupt.zip",
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            verified=False,
            path=path,
            kind="esef_package",
            member="reports/report.xhtml",
        )
        good_path = tmp_path / "good.xhtml"
        good_path.write_bytes(
            b"<html><body><p>Gross Scope 1 GHG emissions: 9 tCO2e</p></body></html>"
        )
        good = document_builder(
            filing_id="example:good",
            entity_identifier=None,
            entity_name=None,
            country=None,
            source_url="https://example.invalid/good.xhtml",
            sha256=hashlib.sha256(good_path.read_bytes()).hexdigest(),
            path=good_path,
        )

        batch = extract_documents([corrupt, good], extracted_at=NOW)
        frame = batch.frame()
        assert frame.loc[0, "value"] == 9
        assert len(frame.attrs["failures"]) == 1
        assert frame.attrs["failures"][0].source_id == corrupt.sha256
        assert frame.attrs["failures"][0].reason == "an internal error occurred during extraction"
