"""Export the tracked tree into a fresh directory, minus what stays private.

The publication route this repository settled on is *not* rewriting history: the
private history stays intact as the working record, and the public repository is
started from an exported tree. The handoff in `private/` argues why - a rewrite can
miss a blob, and `8e929f5` carries a third-party paper and correspondence that no
`filter-repo` invocation is guaranteed to catch in every form.

**The boundary is a directory, not a list.** Everything not shared lives under
``private/``, and this script drops that prefix. The first version kept a
five-entry mapping of path to reason instead, and two things went wrong with it
that a directory does not have:

* **A list has to be kept correct.** A file moves, the entry stops matching, and
  the list protects nothing while still reading as protection. There is a drift
  check here for that, but the check exists because the shape needed one.
* **A list is an inventory, and an inventory discloses.** Naming a document and
  then explaining why it is withheld describes what was withheld and what is in
  it. That is exactly what `.gitignore`'s comments used to do, and then what this
  file did: `mentions_held_back` caught it here on its first run after this
  script was committed. A prefix rule needs no inventory, so this file and its
  tests disclose nothing and are exported like anything else.

What is behind the prefix, and the reasons for each, live in the handoff under
`private/`, where they are not published. In summary it is the project's own memory - the
handoff, the decision record, the competitive analysis - plus research notes
nothing in the tracked tree references, plus working material that is not under
version control at all.

**What this does not decide.** The census CSVs stay in the export deliberately:
they are 92% of its weight and are already open on Zenodo, but `verify_census`
and two test modules read them from disk and assert their presence, so dropping
them is a change to four modules rather than a deletion. That trade-off is the
author's and is recorded in the private handoff, not settled here.

    python scripts/export_public.py                 # report, change nothing
    python scripts/export_public.py --to ../esrsdata-public

The export is a plain directory of files. It is deliberately not a git
repository and nothing is committed, pushed or published: turning the tree into
a public repository is a separate action needing its own confirmation.
"""

from __future__ import annotations

import argparse
import fnmatch
import shutil
import subprocess
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

#: The one prefix that does not go. Everything under it is held back, whether it
#: is tracked or not, and no file needs listing anywhere for that to be true.
PRIVATE = "private"

#: Patterns that must never appear in an export whatever the tracked state says.
#: These mirror `.gitignore`, so the ordinary route already stops them; this is
#: the backstop for a `git add -f`, checked against the tree that was produced.
#: Matched by shape rather than by name, for the same reason `.gitignore` is:
#: this file is exported, and a pattern naming a withheld document would
#: disclose it.
_FORBIDDEN: tuple[str, ...] = (
    "*.pdf",
    "*-draft.md",
    "*.xbri",
    "repomix-output.*",
)


class ExportError(RuntimeError):
    """The export would have published something it must not."""


def tracked_files(repository: Path) -> list[str]:
    """Every path git tracks, as forward-slash relative paths."""
    result = subprocess.run(
        ["git", "-C", str(repository), "ls-files"],
        capture_output=True,
        text=True,
        check=True,
    )
    return [line for line in result.stdout.splitlines() if line]


def is_private(path: str) -> bool:
    return path == PRIVATE or path.startswith(f"{PRIVATE}/")


def plan(tracked: list[str]) -> tuple[list[str], list[str]]:
    """Split the tracked tree into what is exported and what is held back."""
    held = [path for path in tracked if is_private(path)]
    exported = [path for path in tracked if not is_private(path)]
    return exported, held


def private_contents(repository: Path) -> list[str]:
    """Everything under ``private/`` on disk, tracked or not.

    Read from the filesystem rather than from git on purpose: the untracked
    material there - the third-party paper, the correspondence - is exactly what
    must not be named in an exported file, and asking git would not see it.
    """
    root = repository / PRIVATE
    if not root.is_dir():
        return []
    return sorted(
        str(item.relative_to(repository)).replace("\\", "/")
        for item in root.rglob("*")
        if item.is_file()
    )


def forbidden_in(paths: list[str]) -> list[str]:
    return sorted(
        path
        for path in paths
        if any(fnmatch.fnmatch(Path(path).name, pattern) for pattern in _FORBIDDEN)
    )


def ambiguous_basenames(repository: Path, exported: list[str]) -> list[str]:
    """Held-back basenames the exported tree also uses for a file of its own.

    Such a basename cannot discriminate. A held-back ``private/x/README.md``
    makes the string ``README.md`` a needle, and the exported tree is full of
    honest sentences about its own `README.md` - the packaging metadata, the
    release allow-list, this module's own tests. Every one of those is a hit
    that names nothing held back.
    """
    held = {Path(path).name for path in private_contents(repository)}
    return sorted(held & {Path(path).name for path in exported})


def mentions_held_back(repository: Path, exported: list[str]) -> tuple[list[str], int]:
    """Exported files that name something under ``private/``, and how many were unreadable.

    Holding a file back does not hold back a sentence about it. `.gitignore`
    shipped with the export and explained, in plain words, that a withheld draft
    carried replies from four named individuals at two named institutions: the
    file was held back and its contents disclosed anyway.

    The needles are read from the directory at run time rather than written
    down, so this check does not itself become the inventory it exists to
    prevent. The basename counts as well as the path, because naming the file
    alone discloses as much as naming it with its directory, and dangles the same.

    **A basename the exported tree uses too is dropped**, because it cannot tell
    the two apart - see `ambiguous_basenames`. The full path stays a needle
    either way, so a sentence pointing at the held-back file still fires; only
    the bare word stops. Keeping it turned this check permanently red the day a
    held-back file was given an ordinary name, and a gate that is always red is
    a gate nobody reads.

    Matching this loosely produces occasional innocent hits - an exported
    document may legitimately mention an internal record - which is why this
    reports rather than refuses. The check mode still exits 1 on it, so it is a
    gate a human passes deliberately instead of a warning that scrolls by.

    Binary files cannot be searched and are counted rather than passed over in
    silence: a reported blind spot is a different thing from a clean result.
    """
    contents = private_contents(repository)
    ambiguous = set(ambiguous_basenames(repository, exported))
    needles = sorted(set(contents) | ({Path(path).name for path in contents} - ambiguous))
    found: list[str] = []
    unreadable = 0
    for path in exported:
        try:
            text = (repository / path).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            unreadable += 1
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            hit = next((needle for needle in needles if needle in line), None)
            if hit is not None:
                found.append(f"{path}:{number} names {hit}")
    return found, unreadable


def export(repository: Path, destination: Path) -> list[str]:
    """Copy the exportable tree, then verify what was actually written.

    The verification reads the destination rather than the plan. A check that
    only re-examines its own intentions cannot catch a copy that went wrong, and
    this is the step where being wrong means publishing something.
    """
    tracked = tracked_files(repository)
    if not (repository / PRIVATE).is_dir():
        raise ExportError(
            f"{PRIVATE}/ does not exist; refusing rather than assuming there is "
            f"nothing to hold back"
        )

    exported, _ = plan(tracked)
    forbidden = forbidden_in(exported)
    if forbidden:
        raise ExportError(f"tracked tree contains never-publish paths: {', '.join(forbidden)}")

    # A tracked path with no file behind it is an uncommitted deletion, and
    # copying around it would produce an export quietly missing a document the
    # index still promises. Named here rather than surfacing as a bare OSError
    # from the middle of the copy, with half a tree already written.
    absent = [path for path in exported if not (repository / path).is_file()]
    if absent:
        raise ExportError(
            f"git tracks paths that are not on disk (uncommitted deletions?): {', '.join(absent)}"
        )

    if destination.exists() and any(destination.iterdir()):
        raise ExportError(f"{destination} exists and is not empty")

    for path in exported:
        target = destination / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(repository / path, target)

    written = sorted(
        str(item.relative_to(destination)).replace("\\", "/")
        for item in destination.rglob("*")
        if item.is_file()
    )
    leaked = sorted(path for path in written if is_private(path))
    if leaked:
        raise ExportError(f"private paths reached the export: {', '.join(leaked)}")
    still_forbidden = forbidden_in(written)
    if still_forbidden:
        raise ExportError(f"never-publish paths reached the export: {', '.join(still_forbidden)}")
    if written != sorted(exported):
        missing = sorted(set(exported) - set(written))
        extra = sorted(set(written) - set(exported))
        raise ExportError(f"export does not match the plan; missing {missing}, extra {extra}")
    return written


def _report(repository: Path) -> int:
    tracked = tracked_files(repository)
    exported, held = plan(tracked)

    def weight(paths: list[str]) -> int:
        return sum(
            (repository / path).stat().st_size for path in paths if (repository / path).is_file()
        )

    print(f"tracked: {len(tracked)} files, {weight(tracked):,} bytes\n")

    if not (repository / PRIVATE).is_dir():
        print(f"{PRIVATE}/ does not exist. --to would refuse rather than assume")
        print("there is nothing to hold back.")
        return 1

    on_disk = private_contents(repository)
    print(f"held back: the whole {PRIVATE}/ directory")
    print(f"  {len(held)} tracked, {len(on_disk) - len(held)} untracked, {len(on_disk)} files")
    print(f"  {weight(on_disk):,} bytes")
    print(f"  what is in it, and why, is recorded in the handoff under {PRIVATE}/ -")
    print("  not here, because this file is exported and a list of what was")
    print("  withheld describes what was withheld.")
    print(f"\nwould export: {len(exported)} files, {weight(exported):,} bytes")

    forbidden = forbidden_in(exported)
    if forbidden:
        print("\nnever-publish paths are tracked outside private/ and would be exported:")
        for path in forbidden:
            print(f"  {path}")
        return 1
    absent = [path for path in exported if not (repository / path).is_file()]
    if absent:
        print("\ngit tracks paths that are not on disk, so --to would refuse:")
        for path in absent:
            print(f"  {path}")
        print("  record the deletion (git rm <path>) or restore the file.")
        return 1

    mentions, unreadable = mentions_held_back(repository, exported)
    if unreadable:
        print(f"\n{unreadable} exported file(s) could not be searched (binary).")
    # The count and not the names: which ordinary word a held-back file happens
    # to be called is itself a small disclosure, and this report is read aloud
    # in the exported tree.
    ambiguous = ambiguous_basenames(repository, exported)
    if ambiguous:
        print(f"\n{len(ambiguous)} held-back basename(s) are also names of exported files, so")
        print("  the bare name cannot discriminate and only the full path is searched")
        print("  for those. Renaming the held-back file restores the stronger check.")
    if mentions:
        print(f"\nexported files that name something under {PRIVATE}/:")
        for mention in mentions:
            print(f"  {mention}")
        print("\n  A held-back file named in an exported one is either a dangling")
        print("  reference or a disclosure of what was withheld. Neither is")
        print("  necessarily wrong - decide, do not silence.")
        return 1

    print(f"\nnothing never-publish is tracked outside {PRIVATE}/, every tracked path")
    print("is on disk, and no exported file names anything held back.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--to",
        type=Path,
        help="write the export here; the directory must be absent or empty",
    )
    parser.add_argument(
        "--repository",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="the repository to export from (default: this one)",
    )
    args = parser.parse_args()

    if args.to is None:
        return _report(args.repository)

    try:
        written = export(args.repository, args.to)
    except (ExportError, subprocess.CalledProcessError, OSError) as exc:
        parser.exit(2, f"export error: {exc}\n")

    print(f"exported {len(written)} files to {args.to}")
    print(f"held back: the whole {PRIVATE}/ directory")

    mentions, _ = mentions_held_back(args.repository, written)
    if mentions:
        print(f"\nWARNING: {len(mentions)} exported file(s) name something held back:")
        for mention in mentions:
            print(f"  {mention}")
        print("Run without --to for the full report.")

    print("\nNot a git repository and nothing was published. Creating a public")
    print("remote from this tree is a separate decision.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
