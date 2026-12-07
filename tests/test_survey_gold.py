"""Tests for the pre-annotation survey.

It decides nothing, so what has to hold is that it tells the truth about how
much help the annotator will get - above all that it warns loudly when a filing
carries no table markup, because there the audit cannot check the column and the
human's reading of the heading is the only control.
"""

from __future__ import annotations

from scripts.survey_gold import report, survey

from esrsdata.documents import Block, parse_report

MARKED = (
    b"<html><head><meta charset='utf-8'></head><body><table>"
    b"<tr><th></th><th>2025</th></tr>"
    b"<tr><td>Scope 1 emissions (t CO2e)</td><td>1 100,0</td></tr>"
    b"</table></body></html>"
)

POSITIONED = (
    b"<html><head><meta charset='utf-8'></head><body>"
    b"<div>Scope 1 emissions t CO2e 1 100,0</div>"
    b"<div>some narrative about the climate transition</div>"
    b"</body></html>"
)

FRENCH = (
    b"<html><head><meta charset='utf-8'></head><body>"
    b"<div>\xc3\x89missions brutes de GES du champ d'application 1 t CO2eq 20.765</div>"
    b"</body></html>"
)


def row(**overrides: str) -> dict[str, str]:
    base = {
        "entity_name": "Test AG",
        "country": "DE",
        "period_end": "2025-12-31",
    }
    base.update(overrides)
    return base


def blocks(source: bytes) -> list[Block]:
    return list(parse_report(source).blocks)


class TestMarkup:
    """The distinction that decides how much the audit can verify afterwards."""

    def test_a_marked_filing_says_the_column_can_be_checked(self) -> None:
        text = report(survey(row(), blocks(MARKED), done=0))
        assert "anchoring shows cell ordinals" in text

    def test_an_unmarked_filing_warns_that_it_cannot(self) -> None:
        text = report(survey(row(), blocks(POSITIONED), done=0))
        assert "NO cell ordinals" in text
        assert "only control" in text

    def test_the_share_is_reported_not_just_the_verdict(self) -> None:
        item = survey(row(), blocks(MARKED), done=0)
        assert 0.0 < item.markup_share <= 1.0


class TestVocabulary:
    def test_a_translated_filing_is_called_out(self) -> None:
        text = report(survey(row(), blocks(FRENCH), done=0))
        assert "translated" in text

    def test_an_english_filing_is_not(self) -> None:
        text = report(survey(row(), blocks(MARKED), done=0))
        assert "translated" not in text


class TestLocating:
    def test_a_located_concept_offers_a_jump_point(self) -> None:
        text = report(survey(row(), blocks(MARKED), done=0))
        assert "scope1" in text
        assert "g" in text

    def test_a_concept_it_cannot_find_is_not_called_absent(self) -> None:
        """The survey's blind spot must never read as the filing's silence."""
        text = report(survey(row(), blocks(MARKED), done=0))
        assert "not located - browse it; this is not an absence" in text

    def test_it_names_the_concept_it_could_not_find(self) -> None:
        item = survey(row(), blocks(MARKED), done=0)
        assert item.located["scope3"] == []
