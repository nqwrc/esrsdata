"""Brief the annotator on a filing before they open it.

Three things decide how a filing will go, and all three are knowable in advance:

* **Does it carry table markup?** If it does, anchoring shows cell ordinals and
  `audit_gold` can check the column, the row label and the printed change. If it
  does not, the annotator's reading of the heading is the only control there is,
  and the audit will say so rather than pretend otherwise.
* **Does it translate the scopes?** Floridienne writes ``champ d'application``;
  a reader expecting ``Scope`` looks in the wrong place and can conclude the
  figure is absent.
* **Where is each concept named?** The same marker search the pager runs, all
  five concepts at once, so a whole filing can be planned before it is opened.

Navigation only. It reports where things are discussed and how the document is
built; which figure is the reported one is never touched, and a concept it fails
to locate is reported as *not located*, never as absent.

    python scripts/survey_gold.py data/evaluation/fy2024_2025_gold_working.csv
    python scripts/survey_gold.py <worksheet> --all      # include finished ones
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

from esrsdata.documents import Block

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.annotate_gold import (
    CONCEPT_MARKERS,
    _blocks_for,
    candidates,
    fold,
    has_figures_near,
    table_place,
    undecodable_blocks,
)
from scripts.evaluate_gold import (
    GOLD_COLUMNS,
    TARGET_CONCEPTS,
    GoldEvaluationError,
    document_records,
    read_csv_rows,
)

#: A scope written in something other than English. Kept separate from
#: `CONCEPT_MARKERS` because here the question is which vocabulary the filing
#: uses, not where the concept is.
_TRANSLATED = re.compile(
    r"champ\s+d['’]application\s*[123]|p[ée]rim[èe]tres?\s*[123]"
    r"|[àa]mbito\s*[123]|alcance\s*[123]|bereik\s*[123]|omfang\s*[123]",
    re.IGNORECASE,
)
_LITERAL = re.compile(r"\bscope\s*[123]\b", re.IGNORECASE)

#: How many jump points to print per concept.
_SHOWN = 4


@dataclass(frozen=True)
class Survey:
    name: str
    country: str
    period_end: str
    blocks: int
    marked: int
    literal: int
    translated: int
    glyph_blocks: int
    glyphs: int
    done: int
    located: dict[str, list[tuple[int, str]]]

    @property
    def markup_share(self) -> float:
        return self.marked / self.blocks if self.blocks else 0.0


def survey(row: dict[str, str], blocks: list[Block], done: int) -> Survey:
    text = " ".join(fold(block.text) for block in blocks)
    glyph_blocks, glyphs = undecodable_blocks(blocks)
    located = {
        concept: [
            (index, snippet)
            for index, snippet in candidates(blocks, concept)
            if has_figures_near(blocks, index)
        ]
        for concept in TARGET_CONCEPTS
        if concept in CONCEPT_MARKERS
    }
    return Survey(
        name=row["entity_name"][:34],
        country=row["country"],
        period_end=row["period_end"],
        blocks=len(blocks),
        marked=sum(1 for index in range(len(blocks)) if table_place(blocks, index) is not None),
        literal=len(_LITERAL.findall(text)),
        translated=len(_TRANSLATED.findall(text)),
        glyph_blocks=glyph_blocks,
        glyphs=glyphs,
        done=done,
        located=located,
    )


def report(item: Survey) -> str:
    lines = [
        f"\n{'=' * 78}",
        f"{item.name}  {item.country}  period_end {item.period_end}  [{item.done}/5 done]",
        f"{item.blocks} blocks, {item.markup_share:.0%} inside table markup"
        + (
            "  -> anchoring shows cell ordinals; the audit can check the column"
            if item.markup_share > 0.2
            else "  -> NO cell ordinals: the audit cannot check the column here,"
            " and your reading of the heading is the only control"
        ),
    ]
    if item.translated:
        lines.append(
            f"scopes: {item.literal} written in English, {item.translated} translated"
            "  -> read the labels, not just the word 'Scope'"
        )
    if item.glyph_blocks:
        # Ligatures are folded away before anything here counts them, so what is
        # left is the genuinely unreachable residue: private-use codepoints whose
        # meaning is in an embedded font. Say the size of the hole rather than
        # let a search come back empty and read as silence.
        lines.append(
            f"{item.glyphs} private-use glyph(s) in {item.glyph_blocks} block(s)"
            "  -> no search reaches that text; a miss there is not an absence"
        )
    for concept, found in item.located.items():
        if not found:
            lines.append(f"  {concept:<16} not located - browse it; this is not an absence")
            continue
        head = ", ".join(f"g{index + 1}" for index, _ in found[:_SHOWN])
        more = f" (+{len(found) - _SHOWN})" if len(found) > _SHOWN else ""
        lines.append(f"  {concept:<16} {head}{more}")
        lines.append(f"  {'':16} {found[0][1][:56]}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("worksheet", type=Path)
    parser.add_argument("--documents", type=Path, default=Path("data/documents.parquet"))
    parser.add_argument("--all", action="store_true", help="include finished filings")
    args = parser.parse_args()

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")

    try:
        rows = read_csv_rows(args.worksheet, GOLD_COLUMNS)
        records = document_records(args.documents)
    except (GoldEvaluationError, OSError, csv.Error) as exc:
        parser.exit(2, f"survey error: {exc}\n")

    by_filing: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        by_filing.setdefault(row["filing_id"], []).append(row)

    surveyed = 0
    for filing, filing_rows in by_filing.items():
        done = sum(1 for row in filing_rows if row["label_status"].strip())
        if done == len(filing_rows) and not args.all:
            continue
        record = records.get(filing)
        if record is None:
            print(f"{filing}: absent from {args.documents}")
            continue
        try:
            blocks = _blocks_for(filing_rows[0], record)
        except (OSError, KeyError, ValueError, zipfile.BadZipFile) as exc:
            print(f"{filing}: cannot parse: {exc}")
            continue
        print(report(survey(filing_rows[0], blocks, done)))
        surveyed += 1

    print(f"\n{surveyed} filing(s) surveyed. Nothing here says which figure is the answer.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
