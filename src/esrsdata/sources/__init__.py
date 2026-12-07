"""Filing registries this library can enumerate."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from esrsdata.sources.base import INDEX_SCHEMA, SourceAdapter, empty_index
from esrsdata.sources.esap import Esap
from esrsdata.sources.filings_xbrl_org import FilingsXbrlOrg

__all__ = [
    "INDEX_SCHEMA",
    "SOURCES",
    "Esap",
    "FilingsXbrlOrg",
    "RegisteredSource",
    "SourceAdapter",
    "empty_index",
]


@dataclass(frozen=True)
class RegisteredSource:
    """A registry, its terms of use, and how to construct a client for it.

    The licence travels with the registration rather than living in the adapter
    alone, because "may I republish this?" is the first question any user of an
    open dataset has to answer, and it should be answerable without reading code.
    """

    name: str
    licence: str
    factory: Callable[..., SourceAdapter]


SOURCES: dict[str, RegisteredSource] = {
    source.name: source
    for source in (
        RegisteredSource(FilingsXbrlOrg.name, FilingsXbrlOrg.licence, FilingsXbrlOrg),
        RegisteredSource(Esap.name, Esap.licence, Esap),
    )
}
