"""Tests for geometry recovery from PDF-derived filings.

The fixtures mirror what the corpus actually contains: minified rules, one
property per class, and a page container whose coordinates restart on every
page. See `docs/corpus-structure.md` for the measurements behind these shapes.
"""

from __future__ import annotations

import pytest

from esrsdata.documents.layout import Layout, page_key, parse_stylesheet, resolve
from esrsdata.documents.xhtml import parse_report

# Verbatim shapes from a filing in the corpus, minified as the converter emits.
CSS = (
    ".t{position:absolute}"
    ".xbd{left:103.956150px;}"
    ".y46c{bottom:639.573450px;}"
    ".h34{height:21.118400px;}"
    ".fs25{font-size:26.800000px;}"
    ".pt7{left:12pt;}"
)


class TestParseStylesheet:
    def test_resolves_the_properties_that_matter(self) -> None:
        table = parse_stylesheet(CSS)
        assert table["xbd"].left == pytest.approx(103.95615)
        assert table["y46c"].bottom == pytest.approx(639.57345)
        assert table["h34"].height == pytest.approx(21.1184)
        assert table["fs25"].font_size == pytest.approx(26.8)

    def test_points_are_converted_to_pixels(self) -> None:
        """Converters mix px and pt; a clustering step cannot compare them."""
        assert parse_stylesheet(CSS)["pt7"].left == pytest.approx(16.0)

    def test_rules_without_geometry_are_skipped(self) -> None:
        assert "t" not in parse_stylesheet(CSS)

    def test_later_definitions_win(self) -> None:
        table = parse_stylesheet(".a{left:1px;}.a{left:9px;}")
        assert table["a"].left == pytest.approx(9.0)

    def test_a_partial_redefinition_keeps_the_earlier_property(self) -> None:
        table = parse_stylesheet(".a{left:1px;bottom:2px;}.a{left:9px;}")
        assert table["a"].left == pytest.approx(9.0)
        assert table["a"].bottom == pytest.approx(2.0)

    def test_empty_stylesheet(self) -> None:
        assert parse_stylesheet("") == {}


class TestCascadeOrder:
    """Regression: a utility class must not beat the real declaration.

    Converters emit ``class="t m0 x1 h2 y1 ff1 fs0"`` where ``.t`` sets
    ``font-size: 1px`` and ``.fs0`` sets the real size. Resolving by attribute
    order rather than definition order collapsed font_size to 1.0 for **every**
    positioned block in two filings - 2,333 and 1,476 blocks, one distinct value
    between them. It destroyed the field silently rather than leaving it absent.
    """

    CSS = ".t{font-size:1px;}.fs0{font-size:12.5px;}.x1{left:40px;}.y1{bottom:700px;}"

    def test_later_definition_wins_over_earlier_class(self) -> None:
        layout = resolve("t m0 x1 h2 y1 ff1 fs0", parse_stylesheet(self.CSS))
        assert layout is not None
        assert layout.font_size == pytest.approx(12.5)

    def test_attribute_order_does_not_decide(self) -> None:
        table = parse_stylesheet(self.CSS)
        forwards = resolve("t fs0", table)
        backwards = resolve("fs0 t", table)
        assert forwards == backwards
        assert forwards is not None and forwards.font_size == pytest.approx(12.5)

    def test_geometry_from_distinct_classes_still_merges(self) -> None:
        layout = resolve("t m0 x1 y1 fs0", parse_stylesheet(self.CSS))
        assert layout is not None
        assert layout.left == pytest.approx(40.0)
        assert layout.vertical == pytest.approx(700.0)


class TestResolve:
    def test_merges_one_property_per_class(self) -> None:
        layout = resolve("t m0 xbd h34 y46c ff4 fs25 fc0", parse_stylesheet(CSS))
        assert layout is not None
        assert layout.left == pytest.approx(103.95615)
        assert layout.bottom == pytest.approx(639.57345)
        assert layout.height == pytest.approx(21.1184)
        assert layout.font_size == pytest.approx(26.8)

    def test_unknown_classes_yield_nothing(self) -> None:
        assert resolve("wholly unknown classes", parse_stylesheet(CSS)) is None

    def test_no_class_attribute(self) -> None:
        assert resolve(None, parse_stylesheet(CSS)) is None

    def test_native_xhtml_has_no_style_table(self) -> None:
        assert resolve("some-class", {}) is None


class TestVertical:
    def test_bottom_is_preferred_over_top(self) -> None:
        assert Layout(top=10.0, bottom=90.0).vertical == 90.0

    def test_top_is_the_fallback(self) -> None:
        assert Layout(top=10.0).vertical == 10.0

    def test_absent_when_neither_is_declared(self) -> None:
        assert Layout(left=5.0).vertical is None


class TestPageKey:
    def test_identifies_the_page_container(self) -> None:
        """Coordinates restart per page, so this is what makes clustering correct."""
        assert page_key("/html/body/div[1]/div[20]/div[1]/div[11]") == "/html/body/div[1]/div[20]"
        assert page_key("/html/body/div[1]/div[23]/div[1]/div[72]") == "/html/body/div[1]/div[23]"

    def test_two_blocks_on_different_pages_do_not_share_a_key(self) -> None:
        a = page_key("/html/body/div[1]/div[20]/div[1]/div[11]")
        b = page_key("/html/body/div[1]/div[32]/div[1]/div[26]")
        assert a != b

    def test_unfamiliar_shape_returns_empty(self) -> None:
        assert page_key("/html") == ""


class TestParseReportIntegration:
    def test_blocks_carry_geometry_when_the_document_declares_it(self) -> None:
        html = (
            f"<html><head><style>{CSS}</style></head><body>"
            '<div class="t m0 xbd y46c h34 fs25">Scope 1</div>'
            "</body></html>"
        )
        parsed = parse_report(html.encode())
        assert len(parsed.blocks) == 1
        layout = parsed.blocks[0].layout
        assert layout is not None
        assert layout.left == pytest.approx(103.95615)
        assert layout.vertical == pytest.approx(639.57345)

    def test_native_xhtml_carries_no_geometry(self) -> None:
        parsed = parse_report(b"<html><body><p>Scope 1 was 100 tCO2e</p></body></html>")
        assert parsed.blocks[0].layout is None

    def test_the_stylesheet_still_contributes_no_text(self) -> None:
        """Reading <style> must not put CSS into the document text."""
        html = f"<html><head><style>{CSS}</style></head><body><p>Scope 1</p></body></html>"
        parsed = parse_report(html.encode())
        assert "left:" not in parsed.text
        assert parsed.text == "Scope 1"

    def test_provenance_is_unchanged_by_geometry(self) -> None:
        html = (
            f"<html><head><style>{CSS}</style></head><body>"
            '<div class="xbd y46c">Scope 1 was 100 tCO2e</div>'
            "</body></html>"
        )
        parsed = parse_report(html.encode())
        block = parsed.blocks[0]
        assert block.xpath.startswith("/html/body/")
        assert parsed.slice(block.start, block.end) == block.text
        assert parsed.find("100 tCO2e") >= 0
