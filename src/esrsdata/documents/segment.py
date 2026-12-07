"""Locating the climate section inside an annual report.

An ESEF filing is the whole annual financial report. The emissions numbers live
in one climate section of it, and everything else - the balance sheet, the
remuneration report, the auditor's opinion - is noise that an extractor should
never see. Narrowing to the right few hundred kilobytes is what makes the rest
of the pipeline both cheap and accurate.

**Why this works on marker density rather than on headings.** The obvious design
walks the heading tree looking for "Sustainability statement" in fourteen
languages. That design cannot work: measured across the corpus, only 3 of 25
filings use ``h1``-``h6`` at all, and 22 have no heading elements whatsoever.
These documents are typeset from word processors into styled ``<p>`` and
``<div>`` elements with no semantic structure left.

What survives translation is the regulator's own vocabulary. "ESRS E1", "E1-6",
"Scope 1", "Scope 2", "Scope 3" and "CO2e" appear untranslated in Slovenian,
Icelandic, Lithuanian and Slovak filings alike, because they are references to a
standard rather than words in a language. Marker density is therefore both more
robust and simpler than heading parsing, and it needs no per-language work.

The same markers answer a question that turns out to matter just as much:
**does this filing contain a sustainability statement at all?** Measured on the
corpus, 5 of 25 filings contain no marker of any kind - they are valid ESEF
financial reports from companies below the CSRD threshold. Running an extractor
over them produces nothing, which is indistinguishable from a broken extractor
unless the corpus is triaged first.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from esrsdata.documents.xhtml import ParsedDocument

__all__ = [
    "MARKERS",
    "Region",
    "find_climate_region",
    "has_sustainability_content",
    "marker_hits",
    "triage",
]

#: Regulator vocabulary that survives translation, with the weight each carries
#: as evidence of being in the climate section. ESRS datapoint references are
#: the strongest signal because they cannot plausibly occur anywhere else.
MARKERS: dict[str, tuple[re.Pattern[str], float]] = {
    "esrs_e1": (re.compile(r"ESRS\s*E1", re.IGNORECASE), 3.0),
    "e1_6": (re.compile(r"\bE1[-‐-―\s]?6\b"), 3.0),
    "scope_1": (re.compile(r"\bscope\s*1\b", re.IGNORECASE), 2.0),
    "scope_2": (re.compile(r"\bscope\s*2\b", re.IGNORECASE), 2.0),
    "scope_3": (re.compile(r"\bscope\s*3\b", re.IGNORECASE), 2.0),
    # Written a dozen ways across languages: CO2e, CO2-eq, CO2 ekv, CO2-aequiv.
    "co2_equivalent": (
        re.compile(r"CO\s*2\s*[-\s]?(?:e\b|eq|equiv|æq|ekv|äquiv)", re.IGNORECASE),
        1.0,
    ),
    "ghg_abbreviation": (re.compile(r"\b(?:GHG|THG)\b"), 0.5),
}

#: A Scope reference is the only marker that implies emissions *figures*.
#:
#: **This used to claim the scopes are never translated. That is false**, and a
#: filing in the corpus disproves it: Floridienne writes "Émissions brutes de GES
#: du champ d'application 1" in its E1-6 table and heads the section "périmètres
#: 1, 2, 3". OVS translates once too. The patterns below still match only the
#: literal form, so a filing that *only* ever translates would be counted as
#: naming no scope.
#:
#: The patterns are deliberately left alone for now. They produced the published
#: 65.0% companion estimate over a fixed-seed 200-filing sample, and widening
#: them would silently make that figure irreproducible from the recipe in
#: `CENSUS.md`. The direction of the error is known - the true share can only be
#: higher, never lower - and both corpus filings that translate also use the
#: literal form somewhere, so they are caught anyway. Measure the difference on
#: the same 200-filing sample before changing anything here, and if it moves,
#: say so in a census v1.0.1 rather than quietly restating the number.
_EMISSIONS_MARKERS = ("scope_1", "scope_2", "scope_3")

#: These say the filing engages with ESRS E1 without implying it reports
#: emissions. Four filings in the corpus cite the standard and never mention a
#: scope, which is exactly the distinction a boolean would hide.
_STANDARD_MARKERS = ("esrs_e1", "e1_6")

#: The markers that imply printed *figures*: a scope reference, or a unit. Both
#: cluster where a report states numbers. Standard references do not - they
#: cluster wherever it enumerates the standard, which in several filings is a
#: compliance index carrying no figure at all. See `find_climate_region` for the
#: measurement that made this a separate set rather than a comment.
_FIGURE_MARKERS = frozenset(_EMISSIONS_MARKERS) | {"co2_equivalent"}

#: Two marker positions belong to the same section if they are closer than this.
#: Sized from the corpus: climate sections run to tens of thousands of
#: characters and the gap to the next mention elsewhere in an annual report is
#: far larger.
_CLUSTER_GAP = 25_000

#: Context kept on either side of the cluster, so a table caption or a
#: methodology note just outside the outermost marker is not cut off.
_PADDING = 5_000


@dataclass(frozen=True)
class Region:
    """A character span of the document, with the evidence that selected it."""

    start: int
    end: int
    score: float
    #: Marker name -> hits inside this region.
    markers: dict[str, int]

    @property
    def length(self) -> int:
        return self.end - self.start

    def text(self, document: ParsedDocument) -> str:
        return document.slice(self.start, self.end)


def marker_hits(text: str) -> dict[str, int]:
    """Count every marker in a text. Useful on its own for triage."""
    return {name: len(pattern.findall(text)) for name, (pattern, _weight) in MARKERS.items()}


def triage(document: ParsedDocument) -> str:
    """How much emissions content this filing plausibly holds.

    Three answers, not two, because the middle case is real and common:

    ``"strong"``
        Scope 1, 2 or 3 is named. Emissions figures are almost certainly present
        and this filing belongs in a gold set.
    ``"weak"``
        ESRS E1 or a datapoint reference appears, but no scope is ever named.
        The filing engages with the standard without reporting emissions -
        typically a materiality assessment concluding that climate is not
        material, or a statement of intent to report later.
    ``"none"``
        No marker at all. A valid ESEF financial report from a company below the
        CSRD threshold.

    The distinction matters most when measuring an extractor: scoring zero on a
    ``"none"`` filing is correct behaviour, and averaging it into a recall
    figure understates the extractor by however many such filings the corpus
    happens to contain.
    """
    hits = marker_hits(document.text)
    if any(hits[name] for name in _EMISSIONS_MARKERS):
        return "strong"
    if any(hits[name] for name in _STANDARD_MARKERS):
        return "weak"
    return "none"


def has_sustainability_content(document: ParsedDocument) -> bool:
    """Whether an extractor should be run at all."""
    return triage(document) != "none"


def _weighted_positions(text: str) -> list[tuple[int, str, float]]:
    found: list[tuple[int, str, float]] = []
    for name, (pattern, weight) in MARKERS.items():
        if weight < 1.0:  # weak markers locate nothing; they only corroborate
            continue
        found.extend((match.start(), name, weight) for match in pattern.finditer(text))
    return sorted(found)


def _total_weight(cluster: list[tuple[int, str, float]]) -> float:
    return sum(weight for _pos, _name, weight in cluster)


def _figure_weight(cluster: list[tuple[int, str, float]]) -> float:
    """Weight from markers implying printed figures, ignoring standard references."""
    return sum(weight for _pos, name, weight in cluster if name in _FIGURE_MARKERS)


def find_climate_region(document: ParsedDocument) -> Region | None:
    """The span most likely to hold the E1 emissions figures.

    Marker positions are clustered by proximity, then the cluster is chosen in
    two stages. **A cluster containing a Scope reference always beats one that
    does not**, and within that eligible set the cluster carrying the most
    *figure* evidence wins - scope and CO2-equivalent references only, never
    standard references.

    The ordering is deliberate and has been wrong twice, the same way each time.
    Ranking purely by weight picked, for one filing, a dense run of "ESRS E1"
    references that was an index of disclosure requirements, while the emissions
    table sat elsewhere in a cluster the scoring never reached. Standard
    references cluster wherever a report enumerates the standard; scope
    references cluster where it reports numbers, and numbers are the target.

    **Requiring a Scope reference fixed that filing, not the general case.** A
    report whose index enumerates *scope* disclosures puts scope references in
    the index cluster too. Both clusters then qualify, and total weight decides
    again - standard references included, which is the original bug wearing the
    guard as a hat. Measured on Cabka N.V., found 2026-08-08 while annotating
    it: the index cluster scores 102 against the E1-6 table's 64 and contains no
    emissions unit whatsoever, because 75 of that 102 is 25 "ESRS E1" and "E1-6"
    references. Ranked by figure weight the table wins, 55 against 27.

    The consequence was not a worse region but an unusable one. The annotator
    browses this window; Cabka's held the auditor's report, two compliance
    indexes and a methodology note, so all five concepts were unreachable and
    five false absences were one keystroke away - in the rows that exist to
    measure false positives.

    Measured across the 25 cached documents, this ranking moves exactly one
    region: Cabka's, onto its table. The other 24 are unchanged, so nothing that
    was extracted from them can move. `MARKERS`, `marker_hits` and `triage` are
    untouched, so the published 65.0% companion estimate does not depend on any
    of this.

    Returns ``None`` when the filing carries no sustainability content, which is
    a real and common answer rather than a failure.
    """
    positions = _weighted_positions(document.text)
    if not positions:
        return None

    clusters: list[list[tuple[int, str, float]]] = [[positions[0]]]
    for entry in positions[1:]:
        if entry[0] - clusters[-1][-1][0] <= _CLUSTER_GAP:
            clusters[-1].append(entry)
        else:
            clusters.append([entry])

    with_scopes = [
        cluster
        for cluster in clusters
        if any(name in _EMISSIONS_MARKERS for _pos, name, _weight in cluster)
    ]
    eligible = with_scopes or clusters
    # Total weight remains the tie-break, so a corpus where figure evidence does
    # not separate two clusters behaves exactly as it did before.
    best = max(eligible, key=lambda cluster: (_figure_weight(cluster), _total_weight(cluster)))
    start = max(0, best[0][0] - _PADDING)
    end = min(len(document.text), best[-1][0] + _PADDING)

    return Region(
        start=start,
        end=end,
        score=_total_weight(best),
        markers=marker_hits(document.text[start:end]),
    )
