"""Turning an ESEF report into anchored text blocks.

Every number this library publishes has to be traceable to the sentence it came
from, which means the parse cannot just yield text - it has to yield text that
still knows where it lives. Each block carries an XPath produced by lxml's
``getpath()``, which addresses the exact element, plus its character span in the
document's concatenated text, so a snippet can be located both structurally and
positionally.

Measured on the corpus rather than assumed: a 154 MB ESEF report parses in about
a second into roughly 36,000 elements holding 6.6 MB of text. These documents are
enormous because they embed images and fonts as base64, not because they are
structurally deep, so a straightforward whole-document parse is the right call
and streaming would be complexity bought for nothing.

Two normalisation decisions matter more than they look:

* **Non-breaking spaces become ordinary spaces.** They are pervasive in European
  reports and, critically, are used as *thousands separators*. Dropping them
  instead of converting them would turn "1 234 567" into "1234567" - the right
  answer by luck - while converting them keeps the separator visible to a parser
  that has to decide, per document, what convention is in use.
* **Soft hyphens are removed.** Typesetters insert them mid-word; left in place
  they break every term match, silently.
"""

from __future__ import annotations

import contextlib
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from lxml import etree

from esrsdata.documents.layout import Layout, StyleTable, parse_stylesheet, resolve

__all__ = ["Block", "ParsedDocument", "local_name", "normalise_text", "parse_report"]

#: Elements that constitute a unit of running text. Only the *innermost* ones
#: become blocks, so a paragraph inside a cell inside a table is emitted once
#: rather than three times with nested duplicates.
BLOCK_TAGS = frozenset(
    {
        "p",
        "div",
        "li",
        "td",
        "th",
        "caption",
        "dd",
        "dt",
        "blockquote",
        "figcaption",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
    }
)

HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})

#: Never contribute text.
SKIP_TAGS = frozenset({"script", "style", "head", "meta", "link"})

_WHITESPACE = re.compile(r"[ \t\r\f\v   ]+")
_NEWLINES = re.compile(r"\n{2,}")
_SOFT_HYPHEN = "­"


#: An encoding the document states for itself, in either place a filing may put
#: one: the XML declaration or an HTML ``meta``.
_DECLARED_ENCODING = re.compile(
    rb"<\?xml[^>]*encoding\s*=\s*['\"]([\w.-]+)['\"]"
    rb"|<meta[^>]*charset\s*=\s*['\"]?([\w.-]+)",
    re.IGNORECASE,
)

#: How much of the document to inspect for a declaration and for well-formed
#: UTF-8. A megabyte reaches well past any preamble and costs nothing against
#: files that run to eighty.
_SNIFF = 1_000_000


def encoding_for(source: bytes) -> str | None:
    """The encoding to force, or ``None`` to let the parser read the document.

    ESEF reports are XML, and XML without a declaration is UTF-8 by definition.
    libxml2's *HTML* parser does not know that: handed undeclared bytes it falls
    back to ISO-8859-1, and every accented character arrives doubled - Floridienne's
    ``émissions`` becomes ``Ã©missions``. That is not only unreadable. It is
    stored in gold-set snippets as evidence, it stops accented markers matching,
    and it silently degrades extraction on precisely the non-English filings the
    project exists to reach.

    The rule is to defer to the document whenever it says anything, and
    otherwise to trust the XML default only when the bytes actually are valid
    UTF-8. A genuinely legacy-encoded file with no declaration decodes badly
    either way, and there the parser's own guess is as good as ours.
    """
    if _DECLARED_ENCODING.search(source[:_SNIFF]):
        return None
    head = source[:_SNIFF]
    # Do not judge a truncated multi-byte sequence at the cut.
    for trim in range(4):
        with contextlib.suppress(UnicodeDecodeError):
            head[: len(head) - trim if trim else None].decode("utf-8")
            return "utf-8"
    return None


def normalise_text(raw: str) -> str:
    """Collapse whitespace without destroying separator information."""
    text = raw.replace(_SOFT_HYPHEN, "")
    text = unicodedata.normalize("NFC", text)
    text = _WHITESPACE.sub(" ", text)
    return _NEWLINES.sub("\n", text).strip()


@dataclass(frozen=True)
class Block:
    """A unit of text and everything needed to point back at it."""

    #: lxml ``getpath()`` result: an absolute, unambiguous XPath to the element.
    xpath: str
    tag: str
    text: str
    #: Character span in :attr:`ParsedDocument.text`.
    start: int
    end: int
    #: 1-6 for an ``h1``-``h6`` element, ``None`` otherwise.
    #:
    #: Measured across the 25-document corpus: only three filings use heading
    #: tags at all, and 22 have none. Do not build section detection on this -
    #: see :mod:`esrsdata.documents.segment`, which works on marker density in
    #: the text because document structure is not available to work with.
    heading_level: int | None
    #: Where the block sits on the rendered page, when the document encodes it.
    #:
    #: Present only for PDF-derived filings, which carry position classes
    #: resolvable against their own stylesheet. ``None`` for native XHTML, where
    #: structure lives in the markup instead and :mod:`esrsdata.extract.tables`
    #: is the right tool. Optional and defaulted so that constructing a Block
    #: without geometry stays valid.
    layout: Layout | None = None

    @property
    def is_heading(self) -> bool:
        return self.heading_level is not None


@dataclass(frozen=True)
class ParsedDocument:
    """A report reduced to anchored blocks plus the text they concatenate to."""

    blocks: list[Block]
    text: str
    #: Element count of the source tree, useful for sanity-checking a parse.
    element_count: int

    def slice(self, start: int, end: int) -> str:
        return self.text[start:end]

    def blocks_in(self, start: int, end: int) -> list[Block]:
        """Blocks overlapping a character span."""
        return [b for b in self.blocks if b.end > start and b.start < end]

    def find(self, snippet: str) -> int:
        """Where a verbatim snippet sits, or -1.

        This is the check that makes extracted provenance real: a value whose
        snippet cannot be found in the source text did not come from the source.
        """
        return self.text.find(normalise_text(snippet))


def local_name(element: Any) -> str:
    """The element's tag without any namespace or prefix.

    Two conventions have to survive here. The HTML parser keeps prefixes
    literally, so an inline XBRL element arrives as ``ix:header``; an XML parser
    would give ``{namespace}header``. ``etree.QName`` rejects the former
    outright, which is why this does the splitting by hand. Comments and
    processing instructions have non-string tags and resolve to ``""``.
    """
    tag = element.tag
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].rsplit(":", 1)[-1].lower()


def _heading_level(element: Any) -> int | None:
    tag = local_name(element)
    return int(tag[1]) if tag in HEADING_TAGS else None


def _is_block(element: Any) -> bool:
    return local_name(element) in BLOCK_TAGS


def _collect_styles(root: Any) -> StyleTable:
    """Resolve every position class the document defines.

    Returns an empty table for native XHTML, which carries no such classes, so
    the cost on those filings is one pass over a short stylesheet.
    """
    css = "\n".join(
        "".join(part for part in element.itertext() if isinstance(part, str))
        for element in root.iter()
        if local_name(element) == "style"
    )
    return parse_stylesheet(css) if css else {}


def parse_report(source: bytes | str) -> ParsedDocument:
    """Parse an inline XBRL report into anchored blocks.

    ``recover=True`` is deliberate: these documents come from dozens of vendors
    and a strict parser rejects a meaningful share of them, which would exclude
    exactly the filers whose reports are hardest to read by hand.
    """
    # The encoding is decided before parsing, not after: see `encoding_for`.
    # Undeclared XHTML is UTF-8 by specification, and the HTML parser's own
    # fallback is ISO-8859-1, which turns every accent into two characters.
    parser = etree.HTMLParser(
        huge_tree=True,
        recover=True,
        encoding=encoding_for(source) if isinstance(source, bytes) else None,
    )
    root = etree.fromstring(source, parser)
    if root is None:
        raise ValueError("document could not be parsed even in recovery mode")
    # Read the stylesheet before discarding it. In PDF-derived filings this is
    # the only record of where anything sits on the page, and stripping it first
    # is what made half the corpus unreadable.
    styles = _collect_styles(root)
    # Drop non-content elements outright rather than filtering their text later:
    # itertext() yields bare strings with no way back to the element they came
    # from, so the only reliable place to exclude them is the tree.
    etree.strip_elements(root, *SKIP_TAGS, with_tail=False)
    tree = root.getroottree()

    blocks: list[Block] = []
    pieces: list[str] = []
    cursor = 0
    element_count = 0

    for element in root.iter():
        element_count += 1
        if not _is_block(element):
            continue
        # Innermost blocks only: an outer div would otherwise repeat every
        # paragraph it contains.
        if any(_is_block(child) for child in element.iterdescendants()):
            continue

        # itertext() is typed as possibly yielding bytes; with the HTML parser it
        # yields str, but a filing with a broken encoding declaration should
        # degrade to replacement characters rather than crash a corpus run.
        text = normalise_text(
            "".join(
                part.decode("utf-8", "replace") if isinstance(part, bytes) else part
                for part in element.itertext()
            )
        )
        if not text:
            continue

        start = cursor
        end = start + len(text)
        blocks.append(
            Block(
                xpath=tree.getpath(element),
                tag=local_name(element),
                text=text,
                start=start,
                end=end,
                heading_level=_heading_level(element),
                layout=resolve(element.get("class"), styles),
            )
        )
        pieces.append(text)
        cursor = end + 1  # the newline that will join blocks

    return ParsedDocument(blocks=blocks, text="\n".join(pieces), element_count=element_count)
