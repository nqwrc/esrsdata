"""Tests for the region refresh, which is the only tool that can rewrite the
gold worksheet with no human at a prompt.

Its one safety property is that a filing carrying human labels is never
rewritten, and the tests lead with that. Everything else here exists so a change
that quietly widens what the tool may touch fails loudly.
"""

from __future__ import annotations

from scripts.refresh_regions import WRITABLE, apply_plan, plan

from tests.shared.gold import build_gold_rows as gold_rows


def label(rows: list[dict[str, str]], filing: str, concept: str = "scope1") -> None:
    row = next(r for r in rows if r["filing_id"] == filing and r["concept_key"] == concept)
    row.update(label_status="present", annotator="A. Nnotator", review_status="single")


class TestPlan:
    def test_a_moved_region_is_reported(self) -> None:
        rows = gold_rows()
        changes = plan(rows, {"filings.xbrl.org:0": ("500", "900")})
        assert len(changes) == 1
        assert changes[0].stored == ("0", "100")
        assert changes[0].fresh == ("500", "900")

    def test_an_unchanged_region_is_not_a_change(self) -> None:
        rows = gold_rows()
        assert plan(rows, {"filings.xbrl.org:0": ("0", "100")}) == []

    def test_a_filing_that_could_not_be_parsed_is_ignored(self) -> None:
        """Absence from the region map means "unknown", never "move it"."""
        assert plan(gold_rows(), {}) == []

    def test_a_labelled_filing_is_marked_protected(self) -> None:
        rows = gold_rows()
        label(rows, "filings.xbrl.org:0")
        changes = plan(rows, {"filings.xbrl.org:0": ("500", "900")})
        assert changes[0].protected
        assert changes[0].labelled == 1


class TestApplyPlan:
    """The guard, exercised on the write path rather than only on the report."""

    def test_a_protected_filing_is_not_rewritten(self) -> None:
        rows = gold_rows()
        label(rows, "filings.xbrl.org:0")
        changes = plan(rows, {"filings.xbrl.org:0": ("500", "900")})

        moved = apply_plan(rows, changes)

        assert moved == 0
        assert all(
            row["region_start"] == "0" for row in rows if row["filing_id"] == "filings.xbrl.org:0"
        )

    def test_one_label_protects_the_whole_filing(self) -> None:
        """Its four unlabelled rows share the metadata signature of the labelled one.

        `validate_gold_rows` requires every row of a filing to carry identical
        metadata, so moving four of five would break the sheet in a way the
        annotator never asked for.
        """
        rows = gold_rows()
        label(rows, "filings.xbrl.org:0", "energy_total")
        apply_plan(rows, plan(rows, {"filings.xbrl.org:0": ("500", "900")}))
        stored = {
            (row["region_start"], row["region_end"])
            for row in rows
            if row["filing_id"] == "filings.xbrl.org:0"
        }
        assert stored == {("0", "100")}

    def test_an_unlabelled_filing_is_rewritten(self) -> None:
        rows = gold_rows()
        changes = plan(rows, {"filings.xbrl.org:1": ("500", "900")})

        assert apply_plan(rows, changes) == 1

        moved = [row for row in rows if row["filing_id"] == "filings.xbrl.org:1"]
        assert len(moved) == 5
        assert all((row["region_start"], row["region_end"]) == ("500", "900") for row in moved)

    def test_other_filings_are_left_where_they_were(self) -> None:
        rows = gold_rows()
        apply_plan(rows, plan(rows, {"filings.xbrl.org:1": ("500", "900")}))
        untouched = [row for row in rows if row["filing_id"] != "filings.xbrl.org:1"]
        assert all(row["region_start"] == "0" for row in untouched)

    def test_nothing_outside_the_two_offset_columns_moves(self) -> None:
        """A refresh that touched a hash or a concept would repoint the row."""
        rows = gold_rows()
        before = [dict(row) for row in rows]
        apply_plan(rows, plan(rows, {"filings.xbrl.org:1": ("500", "900")}))

        changed: set[str] = set()
        for old, new in zip(before, rows, strict=True):
            changed.update(column for column in old if old[column] != new[column])
        assert changed <= set(WRITABLE)

    def test_a_protected_and_a_movable_filing_in_one_run(self) -> None:
        """The guard is per filing, not a switch that stops the whole run."""
        rows = gold_rows()
        label(rows, "filings.xbrl.org:0")
        changes = plan(
            rows,
            {
                "filings.xbrl.org:0": ("500", "900"),
                "filings.xbrl.org:1": ("700", "1100"),
            },
        )

        assert apply_plan(rows, changes) == 1

        kept = next(row for row in rows if row["filing_id"] == "filings.xbrl.org:0")
        moved = next(row for row in rows if row["filing_id"] == "filings.xbrl.org:1")
        assert (kept["region_start"], kept["region_end"]) == ("0", "100")
        assert (moved["region_start"], moved["region_end"]) == ("700", "1100")
