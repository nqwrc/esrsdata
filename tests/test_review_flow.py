"""Tests for the blind second reading and the agreement it produces.

The flow exists to satisfy `require_independent_review`, so the tests that
matter check the properties that make a second reading worth having at all:
that the copy leaks nothing, that agreement is about the answer rather than the
route to it, and that nothing anywhere picks a winner.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from scripts.annotate_gold import WRITABLE, write_rows
from scripts.compare_readings import (
    agrees,
    apply_review,
    compare,
    sole_annotator,
)
from scripts.evaluate_gold import (
    GOLD_COLUMNS,
    GoldEvaluationError,
    read_csv_rows,
    require_independent_review,
    validate_gold_rows,
)
from scripts.prepare_review import already_started, interleave

from tests.shared.gold import build_gold_rows as gold_rows


def labelled(row: dict[str, str], value: str, annotator: str) -> dict[str, str]:
    """A complete present row, so a test can vary one thing at a time."""
    row.update(
        label_status="present",
        value=value,
        unit="tCO2e" if row["concept_key"] != "energy_total" else "MWh",
        value_reported=value,
        unit_reported="t CO2e",
        xpath="/html/body/table[1]/tr[2]/td[3]",
        snippet=f"Scope 1 {value} t CO2e",
        annotator=annotator,
        review_status="single",
        notes="",
    )
    return row


class TestBlindCopy:
    """A copy that leaks the first reading measures suggestion, not agreement."""

    def test_no_label_survives_the_copy(self) -> None:
        rows = [labelled(row, "100", "A") for row in gold_rows()]
        copy = [dict(row) for row in rows]
        for row in copy:
            for column in WRITABLE:
                row[column] = ""
        assert not any(row[column].strip() for row in copy for column in WRITABLE)

    def test_the_copy_still_validates_as_an_empty_worksheet(self) -> None:
        """Blanking must not break the set-level contract it has to satisfy."""
        copy = [dict.fromkeys(GOLD_COLUMNS, "") | dict(row) for row in gold_rows()]
        for row in copy:
            for column in WRITABLE:
                row[column] = ""
        validate_gold_rows(copy, allow_incomplete=True)

    def test_interleaving_spreads_an_early_stop_across_every_filing(self) -> None:
        """The reason row order is not left alone.

        A reader stopping after one row per filing must have touched every
        filing, or an agreement rate from a partial pass describes a corner of
        the set rather than the set.
        """
        rows = gold_rows()
        filings = len({row["filing_id"] for row in rows})
        ordered = interleave(rows, seed=1)
        assert len({row["filing_id"] for row in ordered[:filings]}) == filings

    def test_interleaving_keeps_every_row_exactly_once(self) -> None:
        rows = gold_rows()
        ordered = interleave(rows, seed=1)
        key = lambda row: (row["filing_id"], row["concept_key"])  # noqa: E731
        assert sorted(map(key, ordered)) == sorted(map(key, rows))

    def test_interleaving_is_deterministic_under_a_seed(self) -> None:
        rows = gold_rows()
        assert interleave(rows, seed=7) == interleave(rows, seed=7)

    def test_an_output_holding_work_is_detected(self, tmp_path: Path) -> None:
        """`prepare_review` refuses to overwrite a reader's hours."""
        path = tmp_path / "second.csv"
        write_rows(path, gold_rows())
        assert already_started(path) is False

        rows = read_csv_rows(path, GOLD_COLUMNS)
        rows[0] = labelled(rows[0], "100", "B")
        write_rows(path, rows)
        assert already_started(path) is True


class TestAgreement:
    """Agreement is about the answer, not about how it was reached."""

    def test_the_same_figure_written_differently_still_agrees(self) -> None:
        first = labelled(gold_rows()[0], "80604.7", "A")
        second = labelled(dict(first), "80604.70", "B")
        assert agrees(first, second)

    def test_a_different_figure_disagrees(self) -> None:
        first = labelled(gold_rows()[0], "80604.7", "A")
        second = labelled(dict(first), "80604.8", "B")
        assert not agrees(first, second)

    def test_present_against_absent_disagrees(self) -> None:
        """The case that matters most: the absences measure false positives."""
        first = labelled(gold_rows()[0], "100", "A")
        second = dict(first)
        for column in ("value", "unit", "value_reported", "unit_reported", "xpath", "snippet"):
            second[column] = ""
        second["label_status"] = "absent"
        assert not agrees(first, second)

    def test_a_different_anchor_on_the_same_figure_is_not_a_disagreement(self) -> None:
        """Two readers can point at different blocks carrying one number."""
        first = labelled(gold_rows()[0], "100", "A")
        second = labelled(dict(first), "100", "B")
        second["xpath"] = "/html/body/table[1]/tr[2]/td[4]"
        assert agrees(first, second)

        comparisons, faults = compare([first], [second])
        assert not faults
        assert comparisons[0].agree
        assert comparisons[0].same_anchor is False

    def test_a_row_only_one_reader_reached_is_not_compared(self) -> None:
        first = labelled(gold_rows()[0], "100", "A")
        second = dict(first)
        for column in WRITABLE:
            second[column] = ""
        comparisons, faults = compare([first], [second])
        assert not faults
        assert comparisons == []

    def test_readings_about_different_documents_are_refused(self) -> None:
        """An agreement rate over mismatched documents would be meaningless."""
        first = labelled(gold_rows()[0], "100", "A")
        second = labelled(dict(first), "100", "B")
        second["report_sha256"] = "1" * 64
        comparisons, faults = compare([first], [second])
        assert comparisons == []
        assert any("disagree on" in fault for fault in faults)


class TestApply:
    """What gets written, and everything that does not."""

    def test_only_agreeing_rows_are_marked_reviewed(self) -> None:
        rows = [labelled(row, "100", "A") for row in gold_rows()]
        second = [labelled(dict(row), "100", "B") for row in rows]
        second[0]["value"] = "999"

        changed = apply_review(rows, second, "B")

        assert changed == len(rows) - 1
        assert rows[0]["review_status"] == "single"
        assert rows[0]["reviewer"] == ""
        assert rows[1]["review_status"] == "reviewed"
        assert rows[1]["reviewer"] == "B"

    def test_the_first_reading_is_never_overwritten(self) -> None:
        """A second reading confirms a row; it does not replace it."""
        rows = [labelled(row, "100", "A") for row in gold_rows()]
        second = [labelled(dict(row), "100.0", "B") for row in rows]
        for row in second:
            row["snippet"] = "something else entirely"
            row["value_reported"] = "different"

        apply_review(rows, second, "B")

        assert all(row["value"] == "100" for row in rows)
        assert all(row["snippet"] == "Scope 1 100 t CO2e" for row in rows)
        assert all(row["annotator"] == "A" for row in rows)

    def test_a_row_the_second_reader_skipped_stays_single(self) -> None:
        rows = [labelled(row, "100", "A") for row in gold_rows()]
        second = [labelled(dict(row), "100", "B") for row in rows]
        for column in WRITABLE:
            second[0][column] = ""

        apply_review(rows, second, "B")

        assert rows[0]["review_status"] == "single"

    def test_agreement_makes_the_set_scorable_and_partial_review_does_not(self) -> None:
        """The property the whole flow exists for, and its honest limit."""
        rows = [labelled(row, "100", "A") for row in gold_rows()]
        second = [labelled(dict(row), "100", "B") for row in rows]

        skipped = second[0]
        for column in WRITABLE:
            skipped[column] = ""
        apply_review(rows, second, "B")
        with pytest.raises(GoldEvaluationError, match="requires review_status"):
            require_independent_review(rows)

        second[0] = labelled(skipped, "100", "B")
        apply_review(rows, second, "B")
        require_independent_review(rows)

    def test_the_result_still_validates(self) -> None:
        rows = [labelled(row, "100", "A") for row in gold_rows()]
        second = [labelled(dict(row), "100", "B") for row in rows]
        apply_review(rows, second, "B")
        validate_gold_rows(rows)

    def test_one_person_signing_both_readings_is_caught(self) -> None:
        """The failure the contract exists to prevent, arriving by the back door."""
        rows = [labelled(row, "100", "A") for row in gold_rows()]
        second = [labelled(dict(row), "100", "A") for row in rows]
        assert sole_annotator(rows) == sole_annotator(second) == "A"

        # Were it applied anyway, the contract still refuses it.
        apply_review(rows, second, "A")
        with pytest.raises(GoldEvaluationError, match="distinct from annotator"):
            require_independent_review(rows)
