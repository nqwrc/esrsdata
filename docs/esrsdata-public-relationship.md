# What `esrsdata-public/` is, measured rather than assumed

Both backlogs ask the same question from opposite sides. This repository's asks whether the
public tree should become a GitHub repository; the public tree's asks for "the relationship to
esrsdata/ explicitly (this looks like a staged export, not an independent fork) before either one
grows further". Neither can be answered without knowing whether the second tree is output or
source.

**Measured on 2026-08-21.** This tree at `cfd46d1`, the public tree at its only commit,
`6edb749`. Nothing in the public tree was written to; the comparison is `git ls-files` on both, a
recursive content diff excluding `.git`, `private/`, `.venv`, `.pytest_cache` and bytecode caches,
and one cache-suppressed test run. Every count below is as of `cfd46d1` and is left there rather
than rolled forward: this note and `scripts/check.ps1` were added immediately after it, which
makes the live totals 113 tracked here against 99 there, and 14 differences instead of 12. The
two files added are the two files added; nothing else about the comparison moved.

## It is output, not a copy someone maintained

| | |
|---|---|
| Tracked files here | 111 |
| Tracked files there | 99 |
| Tracked here and not there | 12 |
| Tracked there and not here | **0** |
| Present in both and byte-identical | **97 of 99** |
| Present in both and divergent | 2 |

Zero files exist only in the public tree, which is the number that settles it. A hand copy that
had been worked on would have accumulated something of its own; this one accumulated one file's
prose, and that file is discussed below.

The 12 differences are exactly what `scripts/export_public.py` is specified to drop: the 11
tracked files under `private/`, plus `data/evaluation/fy2024_2025_gold_reader_b.csv`. That
worksheet is not private and would be exported today — it was committed here on 2026-08-09,
after the export was taken.

The dates agree with that reading. The public files carry timestamps from 2026-08-08 20:20,
minutes after `fe8d202`, "Let the exported tree pass its own test suite". Everything committed
here since is either absent there or one of the two divergences.

**A content diff also reports 15 paths present only here, all under `data/`.** Fourteen are
gitignored local artifacts — the filing index, the sample, the smoke-run outputs — and are
correctly absent from an export that copies only what git tracks. One is the worksheet above.
The tracked-file comparison is the authoritative one; the filesystem diff overstates the drift by
fourteen.

## The two divergences

**`.gitignore`** gained seven lines here on 2026-08-09, re-including the second reader's
worksheet and explaining why it starts blank. The public copy predates that and is otherwise
identical. Pure lag: a regenerate resolves it.

**`STATUS.md`** is the interesting one. It exists in both, and neither was derived from the
other. The public one was written by hand on 2026-08-13 at 19:29; this tree's was committed the
same minute, from the same project-kit change, as a sibling rather than a source. Their `## now`
sections describe different things — one describes a pre-alpha library and its published census,
the other describes being a mirror of it.

**This is the only content in the public tree that exists nowhere else, and a regenerate would
overwrite it.** It is roughly ten lines of prose. Whatever is decided below, that file is the
whole of what would be lost.

## Turning the export into a git repository broke a guard it was given

`scripts/export_public.py` says the export "is deliberately not a git repository and nothing is
committed". A `git init` and one commit happened there on 2026-08-13 anyway, and
`tests/test_export_public.py` keys its skip on `.git` existing — deliberately, so that deleting
`private/` could not silently skip the tests that police it.

The consequence is measurable. Running this tree's interpreter against the public tree, with
caches suppressed so nothing was written:

```
2 failed, 419 passed, 1 skipped
FAILED tests/test_export_public.py::TestTheRealRepository::test_the_private_directory_exists_and_holds_something
FAILED tests/test_export_public.py::TestTheRealRepository::test_everything_held_back_is_under_the_prefix
```

Both failures say "this tree has no `private/`", which is true and is the point of it. The guard
assumed a plain directory stays a plain directory. Anyone who clones the public repository today
meets two failures describing a boundary their copy does not have — the exact outcome the skip
was written to avoid.

## Three ways to hold it, and what each costs

**Regenerate on release.** Treat the public tree as build output with no lifetime between
releases: delete it, re-run the export, publish. Cheapest to keep honest, because there is
nothing to keep in sync. Costs the hand-written `STATUS.md` unless it is moved somewhere first,
and needs the skip guard fixed or a public clone opens on two red tests. Note the mechanics:
`export()` refuses a destination that is not empty, so this means exporting into a fresh
directory and moving any history across, not pointing `--to` at the existing tree.

**Fold back.** Read the public tree for anything worth keeping and delete it. The measurement
above is what makes this cheap to evaluate: there is exactly one file to read, and it is ten
lines. Leaves one tree and no synchronisation question at all, at the cost of having to re-export
when publication is actually decided.

**Freeze.** Leave it, mark it as a 2026-08-08 snapshot in its own `STATUS.md`, and treat any
divergence as a defect. Costs nothing today and buys nothing; the drift measured here is small
only because neither tree moved much in two weeks.

## Recommendation

**Regenerate on release**, and until a release is decided, freeze rather than maintain. The
public tree carries no work of its own, so maintaining it can only mean copying — and the
comparison above shows it has already fallen behind by one tracked file and seven lines of
`.gitignore` without anyone noticing. Whichever way, the `.git` directory there should either go
or be understood as making the export a repository that its own test suite does not fit.

**The decision is the owner's and is not taken here.** The backlog line asking whether this
becomes a public GitHub repository stands unchanged; this document only removes the excuse that
the relationship was unclear.

## Outcome, 2026-09-08

The owner deleted `D:\esrsdata-public` on 2026-09-08. The staged export no longer exists, which
resolves the freeze-or-maintain question above in the only way that costs nothing: there is
nothing left to fall behind. `scripts/export_public.py` remains the way to regenerate a public
tree on release. The public-repository decision itself is still open and still the owner's.
