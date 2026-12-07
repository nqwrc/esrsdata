"""Tests for the anchored document model and climate-section location.

The fixtures here are small but deliberately nasty in the ways real ESEF filings
are: inline XBRL prefixes on tags, non-breaking spaces used as thousands
separators, soft hyphens inside words, and no heading elements anywhere.
"""

from __future__ import annotations

import pytest

from esrsdata.documents.segment import (
    Region,
    find_climate_region,
    has_sustainability_content,
    marker_hits,
    triage,
)
from esrsdata.documents.xhtml import (
    ParsedDocument,
    encoding_for,
    local_name,
    normalise_text,
    parse_report,
)

# An inline XBRL fragment shaped like the real thing: ix: prefixes, a nested
# structure whose outer div must not duplicate its children, and a script that
# must contribute nothing.
REPORT = b"""
<html xmlns:ix="http://www.xbrl.org/2013/inlineXBRL">
<head><style>.x { color: red }</style></head>
<body>
  <ix:header><ix:hidden><span>hidden metadata</span></ix:hidden></ix:header>
  <div>
    <p>Scope 1 emissions were 1&nbsp;234&nbsp;567 tCO2e in 2025.</p>
    <p>Loca&shy;tion-based Scope 2 was 89 012 tCO2e.</p>
  </div>
  <script>var noise = "Scope 3";</script>
  <table><tr><td>Scope 3</td><td>2 345 678</td></tr></table>
</body>
</html>
"""


class TestNormalisation:
    def test_non_breaking_spaces_become_ordinary_spaces(self) -> None:
        """They are thousands separators, so they must survive as separators.

        Deleting them would turn "1 234 567" into "1234567", which happens to be
        the right number and teaches the parser nothing. Keeping a space lets the
        per-document separator convention be inferred later.
        """
        assert normalise_text("1 234 567") == "1 234 567"

    def test_soft_hyphens_are_removed(self) -> None:
        # Typesetters insert these mid-word; left in, every term match fails.
        assert normalise_text("Loca­tion-based") == "Location-based"

    def test_whitespace_collapses_without_joining_lines(self) -> None:
        assert normalise_text("a   b\n\n\nc") == "a b\nc"


class TestLocalName:
    def test_handles_html_parser_prefixes(self) -> None:
        """``etree.QName`` raises on these, which is why the helper exists."""

        class Fake:
            tag = "ix:nonNumeric"

        assert local_name(Fake()) == "nonnumeric"

    def test_handles_xml_namespaces_and_non_elements(self) -> None:
        class Namespaced:
            tag = "{http://www.w3.org/1999/xhtml}Div"

        class Comment:
            tag = None

        assert local_name(Namespaced()) == "div"
        assert local_name(Comment()) == ""


@pytest.fixture(scope="module")
def parsed() -> ParsedDocument:
    return parse_report(REPORT)


class TestParseReport:
    def test_emits_innermost_blocks_only(self, parsed: ParsedDocument) -> None:
        # The wrapping <div> must not repeat the two <p> elements it contains.
        assert [b.tag for b in parsed.blocks] == ["p", "p", "td", "td"]

    def test_script_and_style_contribute_nothing(self, parsed: ParsedDocument) -> None:
        assert "var noise" not in parsed.text
        assert "color: red" not in parsed.text

    def test_every_block_carries_an_xpath_anchor(self, parsed: ParsedDocument) -> None:
        assert all(b.xpath.startswith("/html/") for b in parsed.blocks)
        # Anchors must be unique: an ambiguous one cannot support provenance.
        assert len({b.xpath for b in parsed.blocks}) == len(parsed.blocks)

    def test_offsets_address_the_document_text(self, parsed: ParsedDocument) -> None:
        for block in parsed.blocks:
            assert parsed.slice(block.start, block.end) == block.text

    def test_snippets_are_locatable(self, parsed: ParsedDocument) -> None:
        """The check that makes extracted provenance real."""
        assert parsed.find("1 234 567 tCO2e") >= 0
        assert parsed.find("a number nobody wrote") == -1

    def test_blocks_in_span(self, parsed: ParsedDocument) -> None:
        first = parsed.blocks[0]
        assert parsed.blocks_in(first.start, first.end) == [first]

    def test_no_headings_is_normal(self, parsed: ParsedDocument) -> None:
        # 22 of 25 real filings have no heading elements at all, which is why
        # section location cannot depend on them.
        assert all(block.heading_level is None for block in parsed.blocks)

    def test_malformed_markup_still_parses(self) -> None:
        parsed = parse_report(b"<html><body><p>Scope 1 was 5 tCO2e<p>unclosed</body>")
        assert "Scope 1 was 5 tCO2e" in parsed.text


class TestTriage:
    def test_strong_when_a_scope_is_named(self) -> None:
        parsed = parse_report(b"<html><body><p>Scope 1 emissions: 100 tCO2e</p></body></html>")
        assert triage(parsed) == "strong"
        assert has_sustainability_content(parsed)

    def test_weak_when_the_standard_is_cited_without_a_scope(self) -> None:
        """Four filings in the corpus do exactly this, and a boolean hides it."""
        parsed = parse_report(
            b"<html><body><p>ESRS E1 was assessed as not material.</p></body></html>"
        )
        assert triage(parsed) == "weak"
        assert has_sustainability_content(parsed)

    def test_none_for_a_plain_financial_report(self) -> None:
        parsed = parse_report(b"<html><body><p>Consolidated balance sheet</p></body></html>")
        assert triage(parsed) == "none"
        assert not has_sustainability_content(parsed)

    def test_a_passing_ghg_mention_is_not_content(self) -> None:
        # "GHG" alone is too weak: it appears in reports with no statement.
        parsed = parse_report(
            b"<html><body><p>Our GHG policy is published online.</p></body></html>"
        )
        assert triage(parsed) == "none"

    def test_markers_survive_translation(self) -> None:
        # Slovenian, with the regulator's vocabulary left untranslated.
        parsed = parse_report(
            "<html><body><p>Izpusti toplogrednih plinov Scope 1 znašajo 12 345 tCO2e</p>"
            "</body></html>".encode()
        )
        assert triage(parsed) == "strong"
        assert marker_hits(parsed.text)["scope_1"] == 1


class TestFindClimateRegion:
    def test_returns_none_without_content(self) -> None:
        parsed = parse_report(b"<html><body><p>Balance sheet</p></body></html>")
        assert find_climate_region(parsed) is None

    def test_prefers_the_cluster_holding_the_scopes(self) -> None:
        """The bug this rule exists for.

        A dense run of standard references - a disclosure index - outweighs the
        emissions table on raw marker weight, so weight alone once pointed the
        extractor at a table of contents while the numbers sat elsewhere.
        """
        index_block = " ".join(["ESRS E1 requirement."] * 40)
        filler = "x " * 30_000
        emissions = "Scope 1 was 100 tCO2e. Scope 2 was 50 tCO2e. Scope 3 was 900 tCO2e."
        html = f"<html><body><p>{index_block}</p><p>{filler}</p><p>{emissions}</p></body></html>"

        region = find_climate_region(parse_report(html.encode()))
        assert region is not None
        assert region.markers["scope_1"] == 1
        assert region.markers["scope_3"] == 1

    def test_an_index_that_names_the_scopes_does_not_win(self) -> None:
        """Cabka N.V., where requiring a Scope reference was not enough.

        The guard above assumes an index enumerates the *standard* and the
        table names the *scopes*. A compliance index that enumerates scope
        disclosures satisfies it too, so both clusters become eligible and raw
        weight decides again - which is the bug the guard was added to stop.

        Here the index outweighs the table 72 to 36 in total, and loses 6 to 36
        on figure evidence. The table has to win.
        """
        index = (
            f"{'ESRS E1 requirement. ' * 22}Gross Scope 1 and Scope 2 and Scope 3 disclosure index."
        )
        filler = "x " * 30_000
        table = "Scope 1 emissions 3,252 tCO2e. Scope 2 emissions 3,914 tCO2e. " * 6
        html = f"<html><body><p>{index}</p><p>{filler}</p><p>{table}</p></body></html>"

        region = find_climate_region(parse_report(html.encode()))
        assert region is not None
        # The table, not the index: units present, standard references absent.
        assert region.markers["co2_equivalent"] == 12
        assert region.markers["esrs_e1"] == 0

    def test_region_is_narrower_than_the_document(self) -> None:
        filler = "x " * 60_000
        html = (
            f"<html><body><p>{filler}</p><p>Scope 1 was 100 tCO2e</p><p>{filler}</p></body></html>"
        )
        parsed = parse_report(html.encode())
        region = find_climate_region(parsed)
        assert region is not None
        assert region.length < len(parsed.text)

    def test_region_slices_the_document(self) -> None:
        parsed = parse_report(b"<html><body><p>Scope 1 was 100 tCO2e</p></body></html>")
        region = find_climate_region(parsed)
        assert isinstance(region, Region)
        assert "Scope 1" in region.text(parsed)


class TestEncoding:
    """ESEF reports are XML, and undeclared XML is UTF-8 by definition.

    libxml2's HTML parser does not know that: handed undeclared bytes it falls
    back to ISO-8859-1 and every accent arrives doubled. Measured across the ten
    gold-set climate regions before this was fixed: 730 corrupt blocks of
    14,050, four filings affected, and 699 of Floridienne's 1,225 blocks - 57%
    of one filing's climate section.
    """

    FRENCH = "Émissions de gaz à effet de serre: 1 234 tCO2e"

    def test_undeclared_bytes_are_read_as_utf8(self) -> None:
        html = f"<html><body><p>{self.FRENCH}</p></body></html>".encode()
        assert encoding_for(html) == "utf-8"
        assert self.FRENCH in parse_report(html).text

    def test_a_declared_encoding_is_obeyed_rather_than_overridden(self) -> None:
        """A filing that states its encoding knows better than our default."""
        body = f"<html><head><meta charset='iso-8859-1'></head><body><p>{self.FRENCH}</p></body></html>"
        assert encoding_for(body.encode("iso-8859-1", "replace")) is None

    def test_an_xml_declaration_counts_as_a_declaration(self) -> None:
        html = b"<?xml version='1.0' encoding='utf-8'?><html><body><p>x</p></body></html>"
        assert encoding_for(html) is None

    def test_bytes_that_are_not_utf8_are_left_to_the_parser(self) -> None:
        """Forcing UTF-8 on a genuinely legacy file would only replace one kind
        of damage with another, so the parser's own guess is left alone.
        """
        assert encoding_for(b"<html><body><p>\xe9missions</p></body></html>") is None

    def test_a_truncated_multibyte_sequence_at_the_sniff_boundary_is_ignored(self) -> None:
        """The check reads a prefix, which can cut a character in half."""
        assert encoding_for("é".encode()[:1] + b"<html/>") is None
        assert encoding_for(b"<html><body><p>caf\xc3\xa9</p></body></html>") == "utf-8"
