"""Reading report documents into anchored, addressable text."""

from __future__ import annotations

from esrsdata.documents.layout import Layout, StyleTable, parse_stylesheet
from esrsdata.documents.segment import (
    MARKERS,
    Region,
    find_climate_region,
    has_sustainability_content,
    marker_hits,
    triage,
)
from esrsdata.documents.xhtml import (
    Block,
    ParsedDocument,
    local_name,
    normalise_text,
    parse_report,
)

__all__ = [
    "MARKERS",
    "Block",
    "Layout",
    "ParsedDocument",
    "Region",
    "StyleTable",
    "find_climate_region",
    "has_sustainability_content",
    "local_name",
    "marker_hits",
    "normalise_text",
    "parse_report",
    "parse_stylesheet",
    "triage",
]
