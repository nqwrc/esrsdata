"""Tests for the public export.

The one that matters is the negative one, as everywhere else in this repository:
put a private file in the tree and require the export to refuse it. An export
that always succeeds is a decoration, and here the cost of a decoration is
publishing somebody else's words.

**Nothing here names a held-back file.** The boundary is the ``private/`` prefix,
so the tests assert the prefix. That is the property that lets this module be
exported at all: the version that listed paths and reasons was itself the
disclosure it existed to prevent.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from scripts.export_public import (
    PRIVATE,
    ExportError,
    ambiguous_basenames,
    export,
    forbidden_in,
    is_private,
    mentions_held_back,
    plan,
    private_contents,
    tracked_files,
)

REPOSITORY = Path(__file__).resolve().parents[1]

#: Whether this tree is the source repository, the one the class below asserts about.
#:
#: The export is a plain directory without ``private/``, so in an exported tree those
#: assertions have nothing to be true or false about. That holds just as much once the
#: export is turned into a git repository and cloned: a public clone has ``.git`` and
#: still no ``private/``, and would meet failures describing a boundary it does not
#: have. Skipping there is the honest answer.
#:
#: The guard is the absence of ``private/``, not the presence of ``.git``. The cost is
#: that deleting ``private/`` from the source repository now skips these tests; the
#: export itself still refuses to run without it (see
#: ``test_a_missing_private_directory_stops_the_export``), so the failure stays loud
#: where it matters.
IN_SOURCE_REPOSITORY = (REPOSITORY / PRIVATE).is_dir()


def git(*arguments: str, cwd: Path) -> None:
    subprocess.run(["git", *arguments], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    """A tiny git repository with a private directory and ordinary files."""
    root = tmp_path / "repo"
    (root / PRIVATE).mkdir(parents=True)
    (root / PRIVATE / "MEMORY.md").write_text("internal\n", encoding="utf-8")
    (root / PRIVATE / "notes.json").write_text("{}\n", encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "library.py").write_text("VALUE = 1\n", encoding="utf-8")
    (root / "README.md").write_text("# public\n", encoding="utf-8")
    git("init", "-q", cwd=root)
    git("add", "-A", cwd=root)
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x", cwd=root)
    return root


class TestIsPrivate:
    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            (f"{PRIVATE}/anything.md", True),
            (f"{PRIVATE}/nested/deep.json", True),
            (PRIVATE, True),
            ("docs/corpus-structure.md", False),
            ("src/esrsdata/extract/rules.py", False),
            # The prefix has to be a path component, not a string prefix.
            (f"{PRIVATE}-notes/thing.md", False),
        ],
    )
    def test_the_prefix_is_a_path_component(self, path: str, expected: bool) -> None:
        assert is_private(path) is expected


@pytest.mark.skipif(
    not IN_SOURCE_REPOSITORY,
    reason="an exported tree has no working repository to assert about",
)
class TestTheRealRepository:
    """The rule has to describe this repository, not an imagined one."""

    def test_the_private_directory_exists_and_holds_something(self) -> None:
        assert (REPOSITORY / PRIVATE).is_dir()
        assert private_contents(REPOSITORY)

    def test_nothing_never_publish_is_tracked_outside_private(self) -> None:
        """The third-party paper and the correspondence stay untracked."""
        exported, _ = plan(tracked_files(REPOSITORY))
        assert forbidden_in(exported) == []

    def test_everything_held_back_is_under_the_prefix(self) -> None:
        _, held = plan(tracked_files(REPOSITORY))
        assert held
        assert all(is_private(path) for path in held)

    def test_the_library_and_the_worksheet_are_exported(self) -> None:
        """The census data and the labelled gold set are published."""
        exported, _ = plan(tracked_files(REPOSITORY))
        assert "README.md" in exported
        assert "data/evaluation/fy2024_2025_gold_working.csv" in exported
        assert "research/census/census.csv" in exported

    def test_no_exported_file_names_anything_held_back(self) -> None:
        """The `.gitignore` leak, pinned so a helpful comment cannot restore it.

        Its comments named a withheld paper, pointed at a withheld document and
        stated that a withheld draft carried replies from named individuals at
        named institutions - all of it shipping in the export while the files
        themselves did not.
        """
        mentions, _ = mentions_held_back(REPOSITORY, plan(tracked_files(REPOSITORY))[0])
        assert mentions == []


class TestExport:
    def test_it_copies_the_tree_without_the_private_directory(
        self, repository: Path, tmp_path: Path
    ) -> None:
        written = export(repository, tmp_path / "out")

        assert "src/library.py" in written
        assert "README.md" in written
        assert not any(is_private(path) for path in written)
        assert not (tmp_path / "out" / PRIVATE).exists()

    def test_a_forbidden_file_added_by_force_is_refused(
        self, repository: Path, tmp_path: Path
    ) -> None:
        """`.gitignore` stops the ordinary route; this is the other one.

        The paper and the correspondence are untracked, so they cannot reach an
        export unless someone re-adds them deliberately. That is exactly when a
        backstop has to hold - and outside `private/`, where the prefix does not
        cover them.
        """
        (repository / "docs").mkdir()
        (repository / "docs" / "paper.pdf").write_bytes(b"%PDF-1.4\n")
        git("add", "-f", "docs/paper.pdf", cwd=repository)
        git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "y", cwd=repository)

        with pytest.raises(ExportError, match="never-publish"):
            export(repository, tmp_path / "out")

    def test_it_refuses_a_destination_that_holds_work(
        self, repository: Path, tmp_path: Path
    ) -> None:
        destination = tmp_path / "out"
        destination.mkdir()
        (destination / "existing.txt").write_text("do not clobber\n", encoding="utf-8")

        with pytest.raises(ExportError, match="not empty"):
            export(repository, destination)

        assert (destination / "existing.txt").read_text(encoding="utf-8") == "do not clobber\n"

    def test_a_tracked_file_missing_from_disk_stops_the_export(
        self, repository: Path, tmp_path: Path
    ) -> None:
        """An uncommitted deletion, found by running this against the real tree.

        Copying around it writes an export silently missing a document the index
        still lists, and the bare OSError it used to raise arrived with half a
        tree already on disk.
        """
        (repository / "src" / "library.py").unlink()

        with pytest.raises(ExportError, match="not on disk"):
            export(repository, tmp_path / "out")

    def test_a_missing_private_directory_stops_the_export(
        self, repository: Path, tmp_path: Path
    ) -> None:
        """Refusing beats assuming there is nothing to hold back.

        A renamed or deleted directory would otherwise export the whole tree and
        report success, which is the one failure this mechanism cannot afford.
        """
        for item in (repository / PRIVATE).iterdir():
            item.unlink()
        (repository / PRIVATE).rmdir()

        with pytest.raises(ExportError, match="does not exist"):
            export(repository, tmp_path / "out")


class TestMentionsHeldBack:
    """Excluding a file while publishing a sentence about it is still a leak."""

    def test_a_path_reference_is_found(self, repository: Path) -> None:
        (repository / "README.md").write_text(
            f"# public\n\nBackground lives in {PRIVATE}/MEMORY.md.\n", encoding="utf-8"
        )
        exported, _ = plan(tracked_files(repository))

        mentions, _ = mentions_held_back(repository, exported)

        assert any("README.md:3" in mention for mention in mentions)

    def test_a_bare_basename_is_found_too(self, repository: Path) -> None:
        """`see MEMORY.md` discloses as much as the full path, and dangles the same."""
        (repository / "README.md").write_text("# public\n\nSee MEMORY.md.\n", encoding="utf-8")
        exported, _ = plan(tracked_files(repository))

        mentions, _ = mentions_held_back(repository, exported)

        assert any("MEMORY.md" in mention for mention in mentions)

    def test_untracked_private_material_is_a_needle_too(self, repository: Path) -> None:
        """What must never be committed is exactly what must never be named.

        The needles are read from the directory rather than from git, so a file
        that is private *and* untracked still counts.
        """
        (repository / PRIVATE / "correspondence-draft.md").write_text("x\n", encoding="utf-8")
        (repository / "README.md").write_text(
            "# public\n\nSee correspondence-draft.md.\n", encoding="utf-8"
        )
        exported, _ = plan(tracked_files(repository))

        mentions, _ = mentions_held_back(repository, exported)

        assert any("correspondence-draft.md" in mention for mention in mentions)

    def test_a_basename_the_export_uses_too_is_not_a_needle(self, repository: Path) -> None:
        """An ordinary name held back turns every honest sentence into a hit.

        Found on the real tree: a held-back file was given a name the exported
        tree already uses, and the check went red on ten findings, none of which
        named anything held back. A needle that matches the public file and the
        private one equally well distinguishes nothing.
        """
        (repository / PRIVATE / "README.md").write_text("internal\n", encoding="utf-8")
        (repository / "README.md").write_text(
            "# public\n\nSee README.md for the overview.\n", encoding="utf-8"
        )
        exported, _ = plan(tracked_files(repository))

        mentions, _ = mentions_held_back(repository, exported)

        assert mentions == []

    def test_the_full_path_still_fires_when_the_basename_is_ambiguous(
        self, repository: Path
    ) -> None:
        """Dropping the bare word must not drop the reference that dangles.

        This is the half of the rule worth keeping: the sentence that points at
        the held-back file by path is both a disclosure and a broken link in the
        export, and an ambiguous basename is no reason to stop seeing it.
        """
        (repository / PRIVATE / "README.md").write_text("internal\n", encoding="utf-8")
        (repository / "README.md").write_text(
            f"# public\n\nThe gate is in {PRIVATE}/README.md.\n", encoding="utf-8"
        )
        exported, _ = plan(tracked_files(repository))

        mentions, _ = mentions_held_back(repository, exported)

        assert any("README.md:3" in mention for mention in mentions)

    def test_the_weakened_needle_is_reported_not_silent(self, repository: Path) -> None:
        """Same standard as the binary files: a blind spot is not a clean result."""
        (repository / PRIVATE / "README.md").write_text("internal\n", encoding="utf-8")
        exported, _ = plan(tracked_files(repository))

        assert ambiguous_basenames(repository, exported) == ["README.md"]

    def test_a_clean_tree_reports_nothing(self, repository: Path) -> None:
        exported, _ = plan(tracked_files(repository))

        mentions, unreadable = mentions_held_back(repository, exported)

        assert mentions == []
        assert unreadable == 0

    def test_binary_files_are_counted_not_silently_skipped(self, repository: Path) -> None:
        """A reported blind spot is a different thing from a clean result."""
        (repository / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\xff\xfe\x00binary")
        git("add", "-A", cwd=repository)
        git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "z", cwd=repository)
        exported, _ = plan(tracked_files(repository))

        mentions, unreadable = mentions_held_back(repository, exported)

        assert mentions == []
        assert unreadable == 1
