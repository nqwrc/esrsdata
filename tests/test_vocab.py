"""Tests for the ESRS vocabulary.

The central property being defended is that the taxonomy is *data*. EFRAG ships
a new taxonomy by December 2026 and the simplified ESRS cuts over 70% of
datapoints, so the question that matters is not "are these 36 concepts right"
but "can the next version be dropped in without touching Python".
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from esrsdata import vocab
from esrsdata.vocab import registry
from esrsdata.vocab.registry import Concept, Vocabulary

# Frozen on purpose. These keys become column names in published datasets and
# in every notebook built on them; renaming one silently breaks downstream work,
# so a rename has to break this test first.
STABLE_KEYS = {
    "scope1": "esrs:GrossScope1GreenhouseGasEmissions",
    "scope2_location": "esrs:GrossLocationBasedScope2GreenhouseGasEmissions",
    "scope2_market": "esrs:GrossMarketBasedScope2GreenhouseGasEmissions",
    "scope3": "esrs:GrossScope3GreenhouseGasEmissions",
    "ghg_total": "esrs:GrossGreenhouseGasEmissions",
    "energy_total": "esrs:EnergyConsumptionRelatedToOwnOperations",
    "energy_fossil": "esrs:EnergyConsumptionFromFossilSources",
    "energy_nuclear": "esrs:EnergyConsumptionFromNuclearSources",
    "energy_renewable": "esrs:EnergyConsumptionFromRenewableSources",
}


class TestShippedVocabulary:
    def test_loads_the_default_version(self) -> None:
        loaded = vocab.load()
        assert loaded.version == vocab.DEFAULT_VERSION
        assert loaded.namespace == "https://xbrl.efrag.org/taxonomy/esrs/2023-12-22"

    def test_concept_counts_match_the_published_taxonomy(self) -> None:
        loaded = vocab.load()
        # Counted from EFRAG's esrs_cor.xsd: 22 ghgEmissionsItemType and 14
        # energyItemType concepts. A change here means EFRAG republished.
        assert len(loaded.by_family("ghg_emissions")) == 22
        assert len(loaded.by_family("energy")) == 14
        assert len(loaded) == 36

    @pytest.mark.parametrize(("key", "qname"), STABLE_KEYS.items())
    def test_stable_keys_resolve_to_their_qnames(self, key: str, qname: str) -> None:
        assert vocab.load().by_key(key).qname == qname

    def test_scope2_bases_are_distinct_concepts(self) -> None:
        """Location-based and market-based must never collapse into one column.

        Market-based figures are typically far lower, so treating them as
        interchangeable systematically understates emissions.
        """
        loaded = vocab.load()
        location = loaded.by_key("scope2_location")
        market = loaded.by_key("scope2_market")
        assert location.qname != market.qname
        assert "location-based" in location.label.lower()
        assert "market-based" in market.label.lower()

    def test_every_concept_carries_a_label_and_a_unit_family(self) -> None:
        for concept in vocab.load().concepts.values():
            assert concept.label, f"{concept.qname} has no English label"
            assert concept.unit_family in {"ghg_emissions", "energy"}
            assert concept.period_type == "duration"

    def test_source_artefacts_are_identified_by_hash(self) -> None:
        """A published dataset must be able to name the taxonomy behind it."""
        digests = vocab.load().source_digests
        assert set(digests) == {"esrs_cor.xsd", "lab_esrs-en.xml"}
        assert all(len(value) == 64 for value in digests.values())

    def test_unknown_version_is_refused_with_the_available_ones(self) -> None:
        with pytest.raises(ValueError, match="2099-01-01"):
            vocab.load("2099-01-01")


class TestVersionIndependence:
    """The point of shipping the taxonomy as data.

    EFRAG's December 2026 taxonomy has to be addable as a file. If any of this
    needed a code change, the design has failed.
    """

    def test_a_new_version_drops_in_without_code_changes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        future: dict[str, Any] = {
            "version": "2026-12-22",
            "namespace": "https://xbrl.efrag.org/taxonomy/esrs/2026-12-22",
            "prefix": "esrs",
            "source_digests": {"esrs_cor.xsd": "a" * 64},
            "concepts": {
                "esrs:GrossScope1GreenhouseGasEmissions": {
                    "key": "scope1",
                    "name": "GrossScope1GreenhouseGasEmissions",
                    "label": "Gross Scope 1 greenhouse gas emissions",
                    "data_type": "dtr-types:ghgEmissionsItemType",
                    "period_type": "duration",
                    "unit_family": "ghg_emissions",
                },
            },
        }
        (tmp_path / "esrs-2026-12-22.json").write_text(json.dumps(future), "utf-8")

        monkeypatch.setattr(registry, "data_files", lambda: tmp_path)
        vocab.load.cache_clear()
        try:
            loaded = vocab.load("2026-12-22")
            assert loaded.namespace.endswith("2026-12-22")
            # The stable key still resolves: downstream notebooks keep working
            # across a taxonomy change, which is the whole promise.
            assert loaded.by_key("scope1").qname == "esrs:GrossScope1GreenhouseGasEmissions"
            assert "2026-12-22" in vocab.available_versions()
        finally:
            vocab.load.cache_clear()


class TestModel:
    def test_vocabulary_behaves_like_a_mapping(self) -> None:
        loaded = vocab.load()
        assert "esrs:GrossScope1GreenhouseGasEmissions" in loaded
        assert isinstance(loaded["esrs:GrossScope1GreenhouseGasEmissions"], Concept)
        assert len(loaded.qnames) == len(loaded)

    def test_unknown_key_names_the_version_it_searched(self) -> None:
        with pytest.raises(KeyError, match="2023-12-22"):
            vocab.load().by_key("scope_42")

    def test_concepts_are_immutable(self) -> None:
        concept = vocab.load().by_key("scope1")
        with pytest.raises(AttributeError):
            concept.label = "something else"  # type: ignore[misc]

    def test_vocabulary_is_cached(self) -> None:
        assert vocab.load() is vocab.load()
        assert isinstance(vocab.load(), Vocabulary)
