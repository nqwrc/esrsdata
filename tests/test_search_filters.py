"""Client-side filters applied by :func:`esrsdata.search` on the index frame."""

from __future__ import annotations

import typing

import pandas as pd
import pytest

import esrsdata
from esrsdata.sources import SOURCES, RegisteredSource


class _FakeAdapter(esrsdata.sources.SourceAdapter):
    name: str = "test"
    licence: str = "test"

    def __init__(self, frame: pd.DataFrame) -> None:
        self._frame = frame

    def index(
        self,
        *,
        country: str | list[str] | None = None,
        limit: int | None = None,
        progress: typing.Callable[[int, int], None] | None = None,
        cancel: typing.Callable[[], bool] | None = None,
    ) -> pd.DataFrame:
        return self._frame.copy()


@pytest.fixture
def fake_source(monkeypatch: pytest.MonkeyPatch) -> pd.DataFrame:
    frame = pd.DataFrame(
        {
            "entity_identifier": ["A", "B", "C", "D"],
            "entity_name": ["Acme Plc", "Beta (Holdings) AG", "acme energy", None],
            "fiscal_year": [2024, 2024, 2023, 2024],
        }
    )
    monkeypatch.setitem(
        SOURCES,
        "fake",
        RegisteredSource("fake", "test", lambda **_kwargs: _FakeAdapter(frame)),
    )
    return frame


def test_entity_name_is_a_case_insensitive_substring(fake_source: pd.DataFrame) -> None:
    result = esrsdata.search(source="fake", entity_name="ACME")
    assert list(result["entity_identifier"]) == ["A", "C"]


def test_entity_name_metacharacters_are_literal(fake_source: pd.DataFrame) -> None:
    result = esrsdata.search(source="fake", entity_name="(Holdings)")
    assert list(result["entity_identifier"]) == ["B"]
    # A pattern that would be a valid regex matching everything must match nothing literally.
    assert esrsdata.search(source="fake", entity_name=".*").empty


def test_entity_name_limit_applies_after_filtering(fake_source: pd.DataFrame) -> None:
    result = esrsdata.search(source="fake", entity_name="acme", limit=1)
    assert list(result["entity_identifier"]) == ["A"]
