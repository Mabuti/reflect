"""migrate — deterministic structural migration steps only.

Implements steps 1 (structure), 3 (index), 4 (handoff merge), 5 (print the
CLAUDE.md pointer line), 7 (gate). Step 2 (converting shelf lessons / memory
facts / entries-dialect frontmatter gaps into canonical entries) is LLM work
and is explicitly NOT this script's job — see references/migrate-ticket.md. The
optional host-integration step is skipped here because its path varies by
workspace; hardcoding it would break portability.

Idempotent: already-canonical in -> no-op out. Refuses (no writes) on two
shelves, on a dirty git shelf, or on a shelf dialect with >200 lesson-like
files.
"""
from __future__ import annotations

import datetime
import difflib
import os
import shutil
from pathlib import Path

from . import common, detect as detect_mod, gate as gate_mod, indexer, scaffold

INFRA_NAMES = {"INDEX.md", "README.md", "SCHEMA.md", "TOKEN_ECONOMICS.md", "index.json"}
INFRA_DIRS = {"_archive", "_staging", "_index", "entries"}


def _count_shelf_lessons(shelf: Path) -> int:
    """.md files under learnings/policy/cases (shelf dialect) — the step-2
    conversion candidates. Used for both the preflight count and the >200
    refusal. Excludes files named exactly README.md at any depth under those
    dirs (mirrors _count_loose_md's own README.md exclusion below) — those
    are scaffold-generated placeholders, not real lesson content, and were
    inflating this count in large stores."""
    count = 0
    for sub in ("learnings", "policy", "cases"):
        d = shelf / sub
        if not d.is_dir():
            continue
        count += sum(1 for f in d.rglob("*.md") if f.name != "README.md")
    return count


def _count_loose_md(shelf: Path) -> int:
    count = 0
    for p in shelf.rglob("*.md"):
        rel = p.relative_to(shelf)
        if rel.parts[0] in INFRA_DIRS:
            continue
        if len(rel.parts) == 1 and p.name in INFRA_NAMES:
            continue
        count += 1
    return count


def _remaining_content_note(result: str, shelf: Path) -> str:
    """After a structural --yes migration, describe what step-2 content
    conversion (a separate worker — see references/migrate-ticket.md) still
    has to do, or return "" when there is nothing left (canonical/entries
    input, or bare). Reuses the same counting logic as the preflight report
    so the number here never drifts from what was quoted before migrating.
    A report saying only 'MIGRATION DONE ... gate clean' can read as fully done
    even though shelf/memory/other content is left completely unconverted."""
    if result == "shelf":
        n = _count_shelf_lessons(shelf)
        if n:
            return f"{n} lesson/policy/case file(s) under {shelf} still need conversion to entries/"
    elif result == "memory":
        mem = shelf / "MEMORY.md"
        if mem.is_file():
            return f"1 file ({mem}) still needs to be split into entries/"
    elif result == "other":
        n = _count_loose_md(shelf)
        if n:
            return f"{n} loose .md file(s) under {shelf} still need conversion to entries/ (or deliberate exclusion)"
    return ""


def _root_handoff_siblings(target: Path) -> list:
    """Handoff-shaped files to merge: the workspace-root glob patterns
    (common.HANDOFF_SIBLING_GLOBS — HANDOFF-*.md, NEXT-SESSION.md,
    STATUS_LOG.md, SESSION-MEMORY.md, all root-only) PLUS a finite, explicit
    list of known alternate locations (common.HANDOFF_ALTERNATE_PATHS —
    currently just sessions/NEXT-SESSION.md, an alternate handoff location).
    Deliberately not a recursive
    full-tree glob: that would risk pulling in unrelated .md files with
    handoff-ish names from deep in a large repo."""
    found = common.root_handoff_glob_candidates(target)
    for rel in common.HANDOFF_ALTERNATE_PATHS:
        p = target / rel
        if p.is_file():
            found.append(p)
    # C: same handoff-heading test as detect.py/lint.py — a filename-shaped sibling with no
    # qualifying heading (e.g. HANDOFF-TO-DEVS.md) is an ordinary document, never merged.
    return sorted(set(common.qualifying_handoff_files(found)))


def _preflight_report(target: Path, result: str, evidence: list, shelf, dirty) -> None:
    print(f"detected dialect: {result}")
    for e in evidence:
        print(f"  evidence: {e}")

    print("\nfile fate (informational — step-2 content conversion is a separate worker, not this command):")
    if shelf is not None:
        if result == "entries":
            n = len(common.list_entry_files(shelf))
            print(f"  {n} file(s) already under {shelf / 'entries'} — become entries as-is "
                  f"(frontmatter gaps, if any, need step-2's worker)")
        elif result == "shelf":
            n = _count_shelf_lessons(shelf)
            print(f"  {n} lesson/policy/case file(s) under {shelf} — need step-2's worker to convert to entries")
        elif result == "memory":
            mem = shelf / "MEMORY.md"
            print(f"  1 file ({mem}) — needs step-2's worker to split into entries")
        elif result == "other":
            n = _count_loose_md(shelf)
            print(f"  {n} loose .md file(s) under {shelf} — left in place; NOTHING is mined "
                  f"(opt-in only, not this command)")

    siblings = _root_handoff_siblings(target)
    if siblings:
        print(f"  {len(siblings)} root handoff-shaped file(s) merge into ONE HANDOFF.md, "
              f"then move to _archive/: {', '.join(p.name for p in siblings)}")
    else:
        print("  no extra root handoff-shaped files to merge")

    print("\ngit state:")
    if dirty is None:
        print(f"  not inside a git repo — reflect.py cannot verify a backup exists outside a git "
              f"repo, so --yes will NOT refuse to migrate here (only a found-and-dirty repo blocks "
              f"below). Recommended, not enforced: copy the shelf to "
              f"{(shelf or target / 'knowledge')}/_archive/pre-canonical-{common.today_str()}/ "
              f"by hand first, as a safety net")
    elif dirty:
        print(f"  {shelf} has UNCOMMITTED CHANGES — commit or stash before migrating")
    else:
        print(f"  {shelf} is clean")

    print("\nEXIT WITHOUT WRITING — this is the one-confirm gate. Re-run with --yes after reviewing.")


def _merge_handoff(target: Path, shelf: Path) -> list:
    """Step 4. Returns list of (original_path, archived_path) moved.

    BUGFIX (found while implementing G): this used to run whenever HANDOFF.md already
    existed, even with ZERO actual siblings — it would then "merge" HANDOFF.md with itself,
    wrapping its own content in a new '## from `HANDOFF.md`' section every migrate --yes run.
    That path was unreachable by any prior fixture (none pre-created a root HANDOFF.md before
    migrating), so it was latent; G's step 2b now writes HANDOFF.md before this step runs,
    which triggers it deterministically. Fix: only merge when there is at least one real
    sibling to merge IN — a lone pre-existing HANDOFF.md with nothing beside it is a no-op."""
    siblings = _root_handoff_siblings(target)
    if not siblings:
        return []
    existing = target / "HANDOFF.md"
    all_files = list(siblings)
    if existing.is_file():
        all_files.append(existing)

    all_files = sorted(set(all_files), key=lambda p: p.stat().st_mtime, reverse=True)

    lines = [
        "# HANDOFF",
        "",
        f"Merged {common.today_str()} by `reflect.py migrate` from: "
        + ", ".join(p.name for p in all_files) + ". Newest-first by file mtime.",
        "",
    ]
    for p in all_files:
        mtime = datetime.datetime.fromtimestamp(p.stat().st_mtime).date().isoformat()
        lines.append(f"## from `{p.name}` (mtime {mtime})")
        lines.append("")
        lines.append(common.read_text(p).rstrip())
        lines.append("")
    common.guarded_write_text(target, existing, "\n".join(lines))

    archive_dir = shelf / "_archive"
    common.guarded_mkdir(target, archive_dir)
    moved = []
    for p in all_files:
        if p == existing:
            continue
        # V3: collision-free archive name — a same-named file may already be sitting in
        # _archive/ from an earlier run (or a coincidence). Never overwrite it; suffix -2,
        # -3, ... the same pattern G's INDEX preservation already uses.
        dest = archive_dir / p.name
        n = 1
        while dest.is_symlink() or dest.exists():
            n += 1
            dest = archive_dir / f"{p.stem}-{n}{p.suffix}"
        common.guarded_move(target, p, dest)
        moved.append((p, dest))
    return moved


_SCAN_SKIP_DIR_NAMES = {".git", "node_modules"}
_SCAN_SKIP_PATH_SUBSTR = ".claude/worktrees"
_SCAN_MAX_FILE_BYTES = 2 * 1024 * 1024
_SCAN_MAX_REPORT_LINES = 200


def _is_probably_binary(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            chunk = f.read(8192)
    except OSError:
        return True
    return b"\x00" in chunk


def _iter_reference_scan_files(target: Path, shelf: Path):
    """H: files to search for references — under `target`, skipping .git/, node_modules/,
    .claude/worktrees/, the shelf itself, binaries, and files over 2 MB."""
    shelf_resolved = shelf.resolve()
    for p in sorted(target.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(target)
        if any(part in _SCAN_SKIP_DIR_NAMES for part in rel.parts[:-1]):
            continue
        if _SCAN_SKIP_PATH_SUBSTR in rel.as_posix():
            continue
        try:
            p.resolve().relative_to(shelf_resolved)
            continue  # inside the shelf — H scans OUTSIDE it
        except ValueError:
            pass
        try:
            if p.stat().st_size > _SCAN_MAX_FILE_BYTES:
                continue
        except OSError:
            continue
        if _is_probably_binary(p):
            continue
        yield p, rel


def scan_references(target: Path, shelf: Path, items: dict) -> tuple:
    """H: for every pre-canonical item about to move (`items`: {key: is_dir}), search the
    project OUTSIDE the shelf for the literal, case-sensitive substring
    `<shelfname>/<item>[/]` (e.g. 'knowledge/learnings/', 'knowledge/00-INDEX.md').

    Returns ({key: ['path:line: text', ...capped at 200]}, {key: total_match_count})."""
    substrings = {key: f"{shelf.name}/{key}{'/' if is_dir else ''}" for key, is_dir in items.items()}
    lines_out = {key: [] for key in items}
    counts = {key: 0 for key in items}
    for p, rel in _iter_reference_scan_files(target, shelf):
        try:
            text = common.read_text(p)
        except (OSError, UnicodeDecodeError):
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            for key, sub in substrings.items():
                if sub in line:
                    counts[key] += 1
                    if len(lines_out[key]) < _SCAN_MAX_REPORT_LINES:
                        lines_out[key].append(f"{rel}:{lineno}: {line}")
    return lines_out, counts


_CITATION_PRECEDE_CHARS = set(" \t`'\"(;")
_CITATION_FOLLOW_CHARS = set(" \t`'\")/,;")


def _repoint_one_citation(text: str, candidate: str, archived: str) -> tuple:
    """C5: replace every DELIMITED occurrence of `candidate` in `text` with `archived`, and
    return (new_text, count). A delimited occurrence is preceded by start-of-string,
    whitespace, a backtick, a quote, '(' or ';', and followed by '/', whitespace, a backtick,
    a quote, ')', ',', ';', end-of-string, or '.' when that '.' is the last character — i.e. a
    whole path TOKEN, never a substring caught mid-word or mid-path (so 'learnings/' embedded
    inside '.../pre-canonical-<date>/learnings/' — preceded by '/' — is never re-matched, and
    'learnings' inside an unrelated word is never matched either)."""
    count = 0
    out = text
    idx = 0
    while True:
        pos = out.find(candidate, idx)
        if pos == -1:
            break
        end = pos + len(candidate)
        before_ok = (pos == 0) or (out[pos - 1] in _CITATION_PRECEDE_CHARS)
        if end >= len(out):
            after_ok = True
        elif out[end] in _CITATION_FOLLOW_CHARS:
            after_ok = True
        elif out[end] == "." and end + 1 == len(out):
            after_ok = True
        else:
            after_ok = False
        if before_ok and after_ok:
            out = out[:pos] + archived + out[end:]
            count += 1
            idx = pos + len(archived)
        else:
            idx = pos + 1
    return out, count


def _repoint_ev_lines(target: Path, shelf: Path, moved: dict, date: str) -> tuple:
    """B: after moving pre-canonical items to _archive/pre-canonical-<date>/, repoint EVERY
    delimited citation (C5's rule — never arbitrary prose) of every moved path on an EV: line
    to its archived path — prefixed and unprefixed, MULTIPLE per line, never stopping after
    the first (S4: a line can hold both a prefixed and an unprefixed citation to the SAME
    moved key, e.g. 'EV: knowledge/learnings/x.md and learnings/x.md', or citations to several
    DIFFERENT moved keys on one line — the earlier version's `break` after the first
    successful candidate left every citation after it stale).

    Returns (n_lines_changed, n_entries_changed) — S4/C11: `lines` counts once per EV: line
    that ended up different from how it started, regardless of how many citations on it
    changed or how many different keys matched; `entries` counts once per entry FILE that had
    at least one such line. The earlier version incremented `lines` once per citation MATCH
    (so two different paths on one line over-reported as two changed lines) — this checks the
    line's before/after text once, after every key and every candidate has had its turn."""
    n_lines = 0
    n_entries = 0
    for f in common.list_entry_files(shelf):
        text = common.read_text(f)
        lines = text.splitlines()
        file_changed = False
        new_lines = []
        for line in lines:
            new_line = line
            if line.strip().startswith("EV:"):
                for key, is_dir in moved.items():
                    # Neither the candidate NOR `archived` carries a trailing slash — the
                    # follow-char set (C5) includes '/', which is what lets a directory
                    # citation that continues deeper ('knowledge/learnings/NS-1-lesson.md')
                    # match on the 'knowledge/learnings' prefix and leave the ORIGINAL '/' (and
                    # everything after it) untouched in `out[end:]`, giving
                    # 'knowledge/_archive/.../learnings' + '/NS-1-lesson.md' — one slash, not
                    # two. A bare citation with nothing after it (or followed by
                    # whitespace/punctuation) still matches too.
                    archived = f"{shelf.name}/_archive/pre-canonical-{date}/{key}"
                    # S4: try BOTH candidate forms, never break — a line can cite the same
                    # key both ways, or cite several different moved keys.
                    for candidate in (f"{shelf.name}/{key}", f"{key}"):
                        new_line, _n = _repoint_one_citation(new_line, candidate, archived)
                if new_line != line:
                    file_changed = True
                    n_lines += 1
            new_lines.append(new_line)
        if file_changed:
            n_entries += 1
            suffix_nl = "\n" if text.endswith("\n") else ""
            common.guarded_write_text(target, f, "\n".join(new_lines) + suffix_nl)
    return n_lines, n_entries


# snapshot_paths / restore_snapshot moved to common.py (V2) so scaffold.py can share them too.


def _rollback_moves(target: Path, journal: list) -> tuple:
    """T3/T4: undo completed (src, dest) moves, in reverse order, through the SAME guarded
    move helper a forward move uses (T4 — a rollback step is not exempt from the write-path
    guard). Returns (problems, interrupt): `problems` is [(src, dest, exc), ...] for every
    step that could not be undone (still sitting at `dest`, belongs at `src`) — including,
    after a KeyboardInterrupt/SystemExit, every step that was never even attempted, so the
    leftover report is complete even when a SECOND interrupt arrives during rollback itself.
    `interrupt` is the KeyboardInterrupt/SystemExit to re-raise once reporting is done, or
    None."""
    problems = []
    interrupt = None
    remaining = list(reversed(journal))
    for i, (done_src, done_dest) in enumerate(remaining):
        try:
            common.guarded_move(target, done_dest, done_src)
            print(f"  rolled back {done_dest} -> {done_src}")
        except (KeyboardInterrupt, SystemExit) as exc:
            problems.append((done_src, done_dest, exc))
            interrupt = exc
            for later_src, later_dest in remaining[i + 1:]:
                problems.append((later_src, later_dest,
                                  RuntimeError("rollback interrupted before this item was "
                                               "attempted")))
            break
        except BaseException as exc:  # noqa: BLE001 — T3: any failure, never just Exception
            problems.append((done_src, done_dest, exc))
    return problems, interrupt


def _cleanup_created_dirs(target: Path, created_dirs: list) -> list:
    """U3: remove directories the run created (the archive-date dir, and `_archive/` itself
    if this was its first use), deepest-first, once every file that was moved into them has
    been rolled back out. Only ever removes an EMPTY directory (guarded_rmdir_if_empty is a
    no-op otherwise) — this never deletes content, only the run's own now-empty scaffolding.
    Returns [(path, exc), ...] for anything that could not be removed."""
    problems = []
    for d in reversed(created_dirs):
        try:
            common.guarded_rmdir_if_empty(target, d)
        except BaseException as exc:  # noqa: BLE001 — T3: never let this escape either
            problems.append((d, exc))
    return problems


def _report_rollback_problems(problems: list) -> None:
    print("\nFAIL: rollback could not complete for the path(s) below — they are STILL "
          "sitting in the archive location and must be fixed BY HAND:")
    for done_src, done_dest, rexc in problems:
        print(f"  {done_dest} belongs back at {done_src} ({type(rexc).__name__}: {rexc})")


def _report_dir_cleanup_problems(problems: list) -> None:
    print("\nFAIL: could not remove the now-empty directory(ies) below, left over from this "
          "run — check by hand:")
    for d, exc in problems:
        print(f"  {d} ({type(exc).__name__}: {exc})")


def run_archive(target: Path, yes: bool, accept_refs: bool) -> int:
    """B: migrate --archive — move converted pre-canonical originals into
    <shelf>/_archive/pre-canonical-<date>/<same relative path>. H's reference scan runs first
    and gates --yes (not the preflight print) on --accept-refs.

    W1: refuses a two-shelf workspace BEFORE detection/planning — detect() returns the first
    matching shelf only, so without this check --archive would silently archive INTO whichever
    shelf detect happened to pick while a second, un-migrated shelf sat right beside it."""
    shelves = common.find_all_shelf_dirs(target)
    if len(shelves) > 1:
        print("two shelves found — STOP, ask the user which one")
        for s in shelves:
            print(f"  {s}")
        return 1

    result, evidence = detect_mod.detect(target)
    if result not in ("canonical", "canonical-pending"):
        print(f"FAIL: --archive is only valid on a store detect calls canonical or "
              f"canonical-pending (this one is '{result}') — run structural `migrate --yes` "
              f"first.")
        return 1

    shelf = common.find_shelf_dir(target)
    if shelf is None:
        print("FAIL: no knowledge/context shelf found")
        return 1

    # C1: refuse a symlinked shelf, or one that resolves outside the target, before touching
    # anything — following it would read/write through it to wherever it really points.
    if shelf.is_symlink() or not common.path_is_contained(shelf, target):
        print(f"FAIL: {shelf} is a symlink or resolves outside the target — refusing --archive.")
        return 1
    archive_root = shelf / "_archive"
    if archive_root.is_symlink() or (
        archive_root.exists() and not common.path_is_contained(archive_root, target)
    ):
        print(f"FAIL: {archive_root} is a symlink or resolves outside the target — refusing "
              f"--archive.")
        return 1

    pre = common.scan_pre_canonical(shelf)
    if not pre:
        print("nothing to archive — no pre-canonical content found")
        return 0

    # S3 (supersedes C12's top-level-only check): a symlink ANYWHERE under pre-canonical
    # content — a top-level item that is itself a symlink, or one nested inside an otherwise
    # real pre-canonical directory — is never followed or moved. Refuse the whole run.
    deep_symlinks = common.pre_canonical_symlinks_in(pre)
    if deep_symlinks:
        print("FAIL: pre-canonical content holds symlink(s) — never followed or moved by "
              "--archive. Resolve them by hand (replace the symlink with a real file/directory, "
              "or remove it), then re-run:")
        for p in deep_symlinks:
            print(f"  {shelf.name}/{p.relative_to(shelf).as_posix()}")
        return 1

    n_entries = len(common.list_entry_files(shelf))
    pre_has_md = any(f.suffix == ".md" for files in pre.values() for f in files if not f.is_symlink())
    if n_entries == 0 and pre_has_md:
        print("FAIL: entries/ has zero entries while pre-canonical content holds .md file(s) — "
              "content conversion is not done yet. See references/migrate-ticket.md for that "
              "step; re-run --archive once entries/ holds the converted entries.")
        return 1

    date = common.today_str()
    items = {key: (shelf / key).is_dir() for key in pre}

    print("plan:")
    for key in sorted(items):
        tail = "/" if items[key] else ""
        print(f"  move {shelf.name}/{key}{tail} -> "
              f"{shelf.name}/_archive/pre-canonical-{date}/{key}{tail}")

    print("\nH: reference scan (outside the shelf) for each item about to move:")
    ref_lines, ref_counts = scan_references(target, shelf, items)
    any_refs = False
    for key in sorted(items):
        tail = "/" if items[key] else ""
        total = ref_counts[key]
        if total:
            any_refs = True
            print(f"  {shelf.name}/{key}{tail}: {total} reference(s)")
            for line in ref_lines[key]:
                print(f"    {line}")
            if total > _SCAN_MAX_REPORT_LINES:
                print(f"    ... and {total - _SCAN_MAX_REPORT_LINES} more")
        else:
            print(f"  {shelf.name}/{key}{tail}: no references found")

    if not yes:
        print("\nEXIT WITHOUT WRITING — this is the one-confirm gate. Re-run with --yes after "
              "reviewing.")
        return 0

    if any_refs and not accept_refs:
        print("\nFAIL: reference(s) found to path(s) about to move — rewrite them first "
              "(CLAUDE.md, HANDOFF.md, runbooks, code) or pass --accept-refs after reviewing.")
        return 1

    # C4: PLAN every move first (every check, for every item) BEFORE moving anything. If any
    # item would collide or fail a check, refuse the WHOLE run and write nothing — a partial
    # archive (some items moved, one crashed mid-way) is worse than refusing up front, and a
    # mid-run crash also skips the repoint/index/gate steps entirely.
    plan = []
    problems = []
    for key in sorted(items):
        is_dir = items[key]
        src = shelf / key
        dest = shelf / "_archive" / f"pre-canonical-{date}" / key
        # lexists-equivalent: dest.exists() alone misses a DANGLING symlink (a symlink whose
        # target doesn't exist) sitting at the destination — is_symlink() catches that too.
        if dest.is_symlink() or dest.exists():
            problems.append(f"{dest} already exists (or is a symlink) — refusing to overwrite")
            continue
        if not common.path_is_contained(src, target) or not common.path_is_contained(
            dest.parent, target
        ):
            problems.append(f"{src} -> {dest} would resolve outside the target — refusing")
            continue
        plan.append((key, is_dir, src, dest))

    if problems:
        print("\nFAIL: refusing the WHOLE archive run — the following item(s) failed a "
              "pre-move check (nothing was moved):")
        for p in problems:
            print(f"  {p}")
        return 1

    # U3: directories the move phase is ABOUT to create (guarded_move creates dest.parent —
    # the archive-date dir, and _archive/ itself if this is the first archive ever) — recorded
    # BEFORE any move runs, shallowest first, so a failed run can remove them again,
    # deepest-first, once every file has been rolled back out of them. Without this, a failed
    # archive on a project that already had an _archive/ from a previous run leaves a new,
    # empty pre-canonical-<date>/ directory behind as residue.
    archive_date_dir = shelf / "_archive" / f"pre-canonical-{date}"
    created_archive_dirs = [p for p in (shelf / "_archive", archive_date_dir) if not p.exists()]

    # V4: snapshot BEFORE the first move, not after — a store with something unreadable
    # already sitting under _archive/ (a previous, unrelated archive) used to let the snapshot
    # attempt escape uncaught AFTER moves had already happened, leaving a partial archive with
    # no rollback ever triggered. Refuse the whole run, with NOTHING moved, if the snapshot
    # itself cannot be taken.
    post_move_snapshot_paths = [
        shelf / "entries", shelf / "INDEX.md", shelf / "_index",
        shelf / "_archive", target / "HANDOFF.md",
    ]
    try:
        snapshot = common.snapshot_paths(post_move_snapshot_paths)
    except BaseException as exc:  # noqa: BLE001 — T3: even this must never crash uncaught
        print(f"\nFAIL: could not snapshot the store before archiving (nothing moved): "
              f"{type(exc).__name__}: {exc}")
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return 1

    # S2/T1/T3: TRANSACTIONAL move phase. Planning (above) already cleared every check up
    # front, but a move can still fail mid-run for a reason planning can't predict (a race, a
    # permission change, an injected fault, a KeyboardInterrupt) — every completed move is
    # journaled, and ANY failure (BaseException — T3, not just Exception, so a
    # KeyboardInterrupt/SystemExit is caught, rolled back, and re-raised rather than
    # corrupting the archive on the way out) rolls back every completed move, in reverse
    # order, before reporting.
    print("\nmoving:")
    moved = {}
    journal = []  # [(src, dest), ...] — completed moves, oldest first
    move_error = None
    for key, is_dir, src, dest in plan:
        tail = "/" if is_dir else ""
        try:
            common.guarded_move(target, src, dest)
        except BaseException as exc:  # noqa: BLE001 — T3: ANY failure triggers rollback
            # T1: a move that raises may still have completed as a side effect (shutil.move
            # renamed successfully, then something downstream in the same call raised) —
            # check before deciding whether this item also needs rolling back.
            if (not src.exists()) and (not src.is_symlink()) and (
                dest.exists() or dest.is_symlink()
            ):
                journal.append((src, dest))
                moved[key] = is_dir
                print(f"  moved {shelf.name}/{key}{tail} -> {dest} "
                      f"(then raised: {type(exc).__name__})")
            move_error = (key, src, dest, exc)
            break
        journal.append((src, dest))
        moved[key] = is_dir
        print(f"  moved {shelf.name}/{key}{tail} -> {dest}")

    if move_error is not None:
        bad_key, bad_src, bad_dest, exc = move_error
        print(f"\nFAIL: move failed for {shelf.name}/{bad_key} -> {bad_dest}: "
              f"{type(exc).__name__}: {exc}")
        print("rolling back completed moves (reverse order), writing nothing else:")
        rollback_problems, interrupt = _rollback_moves(target, journal)
        if rollback_problems:
            _report_rollback_problems(rollback_problems)
            if interrupt is not None:
                raise interrupt
            return 1
        dir_problems = _cleanup_created_dirs(target, created_archive_dirs)
        if dir_problems:
            _report_dir_cleanup_problems(dir_problems)
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise exc
        return 1

    # T1: the transaction does NOT end at the move loop — G's INDEX preservation, EV
    # repointing, and index regeneration are all still "the archive", and a failure in any of
    # them must undo not just itself but the moves that already happened. The snapshot taken
    # above (before the first move, V4) covers exactly what these three steps could touch.
    post_move_error = None
    try:
        n_lines, n_entries_changed = _repoint_ev_lines(target, shelf, moved, date)
        print(f"\nrepointed {n_lines} EV: line(s) across {n_entries_changed} entr"
              f"{'y' if n_entries_changed == 1 else 'ies'} to the archived path(s)")

        print("\n=== step: preserve hand-written INDEX.md (if any) ===")
        # V1: archive_handwritten_index now RAISES (UnsafeWriteError) on failure instead of
        # returning a 'FAIL:' report line a caller could drop — the report list it returns is
        # SUCCESS reporting only.
        g_report = indexer.archive_handwritten_index(target, shelf)
        if g_report:
            for line in g_report:
                print(line)
        else:
            print("no hand-written INDEX.md to preserve (absent, or already generated)")

        print("\n=== index ===")
        # V1: indexer.write now RAISES (StepFailed / UnsafeWriteError) instead of returning a
        # nonzero exit code a caller could ignore.
        indexer.write(target)
    except BaseException as exc:  # noqa: BLE001 — T1/T3: ANY failure here rolls back EVERYTHING
        post_move_error = exc

    if post_move_error is not None:
        print(f"\nFAIL: archive post-move step failed: "
              f"{type(post_move_error).__name__}: {post_move_error}")
        # V4: roll back the MOVES first (using the journal, independent of the snapshot) —
        # only THEN restore the pre-move snapshot. The snapshot was taken before any move, so
        # it does not know about the just-moved files sitting in _archive/; restoring it first
        # would delete them out from under the move-rollback, which needs them still there to
        # move back.
        print("rolling back completed moves (reverse order):")
        rollback_problems, interrupt = _rollback_moves(target, journal)
        if rollback_problems:
            _report_rollback_problems(rollback_problems)
            if interrupt is not None:
                raise interrupt
            return 1
        print("\nrestoring entries/INDEX.md/_index/_archive/HANDOFF.md to their pre-run state:")
        restore_problems = common.restore_snapshot(target, snapshot)
        if restore_problems:
            print("\nFAIL: could not fully restore the post-move state — the path(s) below "
                  "may still hold a partial change:")
            for p, rexc in restore_problems:
                print(f"  {p} ({type(rexc).__name__}: {rexc})")
        dir_problems = _cleanup_created_dirs(target, created_archive_dirs)
        if dir_problems:
            _report_dir_cleanup_problems(dir_problems)
        if isinstance(post_move_error, (KeyboardInterrupt, SystemExit)):
            raise post_move_error
        return 1

    print("\n=== gate ===")
    # The gate itself returning "failed" (e.g. a lint failure) is NOT a rollback trigger —
    # the archive succeeded; report gate's result as-is, same as every other command here.
    return gate_mod.run(target)


def _add_claude_md_pointer(target: Path, shelf_name: str) -> list:
    """F: actually ADD the CLAUDE.md pointer line (not just print it for a human) when
    CLAUDE.md exists and doesn't already carry it — append it as its own paragraph under a
    '## Knowledge' heading at the end, and print a unified diff of the change.

    C2: a SYMLINKED CLAUDE.md is treated as non-writable — editing it would write through to
    wherever it really points (possibly outside the target), so it gets the same
    "pointer NOT added" fallback as a genuine write failure, never a silent follow.

    S5/C6: the file's EXISTING bytes are never rewritten or normalized — mixed CRLF/LF/CR
    line endings and a missing final newline are byte-for-byte preserved, and a UTF-8 BOM is
    preserved too. Only the substring-replace paths (the exact-sentence and bare-marker
    rewrites below) touch existing text at all, and only within a single line that never
    itself contains a newline, so they cannot disturb any OTHER line's ending. The
    append-a-new-paragraph path adds bytes using common.append_block (S5): the file's own
    newline style, one line ending before the block if the file didn't already end with one
    (and no trailing ending after it in that case), or a full blank-line separator plus a
    trailing ending if it did.

    C9: "already has a pointer" is decided by the SUBSTRING '{shelf_name}/INDEX.md' being
    present anywhere — not by requiring the exact, complete pointer sentence — so a CLAUDE.md
    that already mentions the same path in different words is never duplicated. D: if
    CLAUDE.md mentions the OTHER shelf name's INDEX.md (e.g. right after this same run
    renamed the shelf to knowledge/), rewrite that mention in place instead of appending a
    second pointer.

    C2: a SYMLINKED CLAUDE.md is treated as non-writable — editing it would write through to
    wherever it really points (possibly outside the target), so it gets the same
    "pointer NOT added" fallback as a genuine write failure, never a silent follow.

    If CLAUDE.md is absent, print the line for a human (unchanged behavior). A write failure
    (PermissionError/OSError — some hosts refuse edits to instruction files) is reported,
    never fails the migration."""
    pointer = f"Read {shelf_name}/INDEX.md before planning. Reflect at session end: /reflect."
    claude_md = target / "CLAUDE.md"

    if claude_md.is_symlink():
        return [f"pointer NOT added: {claude_md} is a symlink (an edit would write through it "
                f"to wherever it points) — add this line by hand:\n  {pointer}"]
    if not claude_md.is_file():
        return [f"no CLAUDE.md found — add this line by hand when one exists:\n  {pointer}"]

    try:
        raw = claude_md.read_bytes()
    except OSError as exc:
        return [f"pointer NOT added: {exc} — add this line by hand:\n  {pointer}"]

    # S5: preserve a UTF-8 BOM exactly — strip it off for text processing, re-prepend on write.
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    body = raw[len(bom):]
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        return [f"pointer NOT added: {exc} — add this line by hand:\n  {pointer}"]

    marker = f"{shelf_name}/INDEX.md"
    other_name = "context" if shelf_name == "knowledge" else "knowledge"
    other_marker = f"{other_name}/INDEX.md"
    old_pointer = f"Read {other_marker} before planning. Reflect at session end: /reflect."

    if marker in text:
        return [f"{claude_md} already carries the pointer line"]
    elif old_pointer in text:
        new_text = text.replace(old_pointer, pointer)
    elif other_marker in text:
        # D: some OTHER phrasing mentions the old shelf's INDEX.md path — repoint just the
        # path substring rather than leave it naming a shelf that no longer exists.
        new_text = text.replace(other_marker, marker)
    else:
        new_text = common.append_block(text, f"## Knowledge\n\n{pointer}")

    diff = list(difflib.unified_diff(
        text.splitlines(), new_text.splitlines(),
        fromfile=str(claude_md), tofile=str(claude_md), lineterm="",
    ))

    out_bytes = bom + new_text.encode("utf-8")
    try:
        common.guarded_write_bytes(target, claude_md, out_bytes)
    except (common.UnsafeWriteError, PermissionError, OSError) as exc:
        return [f"pointer NOT added: {exc} — add this line by hand:\n  {pointer}"]

    report = [f"added pointer line to {claude_md}"]
    report.extend(diff)
    return report


def run(target: Path, yes: bool) -> int:
    result, evidence = detect_mod.detect(target)

    if result == "canonical":
        print("already canonical — no-op")
        for e in evidence:
            print(f"  {e}")
        return 0

    shelves = common.find_all_shelf_dirs(target)
    if len(shelves) > 1:
        print("two shelves found — STOP, ask the user which one")
        for s in shelves:
            print(f"  {s}")
        return 1

    shelf = shelves[0] if shelves else None

    if result == "bare":
        print("bare workspace — nothing to migrate. Run `reflect.py scaffold` instead.")
        return 0

    if result == "shelf" and shelf is not None:
        n_lessons = _count_shelf_lessons(shelf)
        if n_lessons > 200:
            print(f"{n_lessons} lesson/policy/case file(s) under {shelf} — over 200, that's step 2's "
                  f"territory and needs a human-costed decision, not this script guessing. Stopping.")
            return 1

    dirty = common.git_root_dirty(target, shelf) if shelf is not None else None

    if not yes:
        _preflight_report(target, result, evidence, shelf, dirty)
        return 0

    # --yes path -----------------------------------------------------
    if dirty:
        print(f"FAIL: {shelf} has uncommitted git changes — refusing to migrate. Commit or stash first.")
        return 1

    # V2: structural migrate --yes runs inside the SAME transaction machinery as --archive —
    # the context/ -> knowledge/ rename is journaled (so it can be undone like any other
    # move), and everything after it is snapshotted and restored on any failure.
    rename_journal = []  # [(context_shelf, knowledge_shelf)] — only populated on a rename

    if shelf is None:
        shelf = target / "knowledge"
        print(f"no existing shelf — creating {shelf} as the canonical shelf")
    elif shelf.name == "context":
        # D: one shelf name — knowledge/ only. C7: the top-of-run "two shelves" refusal only
        # counts DIRECTORIES named knowledge/context (common.find_all_shelf_dirs uses
        # .is_dir()), so a pre-existing `knowledge` that is a FILE (or a symlink) slips past
        # it — shelf.rename() would then raise an uncaught NotADirectoryError. Check with
        # lexists (is_symlink() or exists()) here and give the same documented two-shelves
        # refusal for ANY existing `knowledge` path, whatever it is.
        new_shelf = target / "knowledge"
        if new_shelf.is_symlink() or new_shelf.exists():
            print("two shelves found — STOP, ask the user which one")
            print(f"  {shelf}")
            print(f"  {new_shelf}")
            return 1
        print(f"=== step 0: rename {shelf.name}/ -> {new_shelf.name}/ (D: one shelf name) ===")
        try:
            common.guarded_move(target, shelf, new_shelf)
        except BaseException as exc:  # noqa: BLE001 — V2/T3: even step 0 rolls back cleanly
            print(f"FAIL: {exc}")
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            return 1
        rename_journal.append((shelf, new_shelf))
        shelf = new_shelf
        print(f"renamed to {shelf}")

    # V2: snapshot everything the rest of this run might touch — the whole shelf (as it
    # stands right now, post-rename if any), .gitignore, HANDOFF.md, CLAUDE.md, and any root
    # handoff-shaped file about to be merged — BEFORE the first write (V4's principle applied
    # here too). If the snapshot itself fails, refuse with nothing written beyond the rename,
    # and roll that back too.
    snapshot_paths = [shelf, target / ".gitignore", target / "HANDOFF.md", target / "CLAUDE.md"]
    snapshot_paths.extend(_root_handoff_siblings(target))
    try:
        snapshot = common.snapshot_paths(snapshot_paths)
    except BaseException as exc:  # noqa: BLE001
        print(f"\nFAIL: could not snapshot the workspace before migrating: "
              f"{type(exc).__name__}: {exc}")
        if rename_journal:
            print("rolling back the context/ -> knowledge/ rename:")
            rb_problems, interrupt = _rollback_moves(target, rename_journal)
            if rb_problems:
                _report_rollback_problems(rb_problems)
                if interrupt is not None:
                    raise interrupt
                return 1
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return 1

    run_error = None
    try:
        if rename_journal:
            gi = target / ".gitignore"
            if gi.is_file():
                gi_lines = common.read_text(gi).splitlines()
                if "context/_staging/" in gi_lines:
                    gi_lines = ["knowledge/_staging/" if l == "context/_staging/" else l
                                for l in gi_lines]
                    common.guarded_write_text(target, gi, "\n".join(gi_lines) + "\n")
                    print(f"updated {gi}: context/_staging/ -> knowledge/_staging/")

        print("=== step 1: structure ===")
        created, skipped = scaffold.ensure_structure(shelf)
        for c in created:
            print(f"created {c}")
        for s in skipped:
            print(f"skipped (already exists) {s}")
        # _staging/ is a per-run audit trail and is documented as gitignored. scaffold
        # does this; migrate did not, so every store created down THIS path shipped a
        # commit-eligible digest, contradicting the documented contract.
        gi_created = scaffold.ensure_gitignore(target, shelf.name)
        print(f"{'updated' if gi_created else 'skipped (already present)'} "
              f"{target / '.gitignore'} ({shelf.name}/_staging/ line)")

        print("\n=== step 2b: preserve hand-written INDEX.md (if any) ===")
        # V1: archive_handwritten_index/indexer.write now RAISE on failure — never a return
        # value this loop could silently drop.
        g_report = indexer.archive_handwritten_index(target, shelf)
        if g_report:
            for line in g_report:
                print(line)
        else:
            print("no hand-written INDEX.md to preserve (absent, or already generated)")

        print("\n=== step 3: index ===")
        indexer.write(target)

        print("\n=== step 4: handoff merge ===")
        moved = _merge_handoff(target, shelf)
        if moved:
            for src, dest in moved:
                print(f"merged and archived {src.name} -> {dest}")
            print(f"rewrote {target / 'HANDOFF.md'}")
        else:
            print("no extra root handoff-shaped files found — nothing to merge")

        print("\n=== step 5: door pointer ===")
        for line in _add_claude_md_pointer(target, shelf.name):
            print(line)
        print("(step 6, host integration, is skipped — outside this portable script's scope)")
    except BaseException as exc:  # noqa: BLE001 — V2/T1/T3: ANY failure rolls back EVERYTHING
        run_error = exc

    if run_error is not None:
        print(f"\nFAIL: migration step failed: {type(run_error).__name__}: {run_error}")
        print("restoring the shelf/.gitignore/HANDOFF.md/CLAUDE.md/root-handoff-files to their "
              "pre-run state:")
        restore_problems = common.restore_snapshot(target, snapshot)
        if restore_problems:
            print("\nFAIL: could not fully restore state — the path(s) below may still hold a "
                  "partial change:")
            for p, rexc in restore_problems:
                print(f"  {p} ({type(rexc).__name__}: {rexc})")
        if rename_journal:
            print("\nrolling back the context/ -> knowledge/ rename:")
            rb_problems, interrupt = _rollback_moves(target, rename_journal)
            if rb_problems:
                _report_rollback_problems(rb_problems)
                if interrupt is not None:
                    raise interrupt
                return 1
        if isinstance(run_error, (KeyboardInterrupt, SystemExit)):
            raise run_error
        return 1

    print("\n=== step 7: gate ===")
    gate_rc = gate_mod.run(target)

    if gate_rc != 0:
        print("\nFAIL: migration post-merge gate failed. Everything written stays on disk; fix and re-run.")
        if moved:
            print("archive path(s) written in this run (inspect these too when a credential was "
                  "reported above):")
            for _source, archive_path in moved:
                print(f"  {archive_path}")
        return 1

    print("\nMIGRATION DONE — structure, index, handoff merged, gate clean.")

    remaining = _remaining_content_note(result, shelf)
    if remaining:
        print(f"\n{'*' * 70}")
        print("STRUCTURAL migration only — content conversion (step 2) is NOT done:")
        print(f"  {remaining}")
        print(f"  See references/migrate-ticket.md for what step 2's worker does.")
        print(f"{'*' * 70}")

    return 0
