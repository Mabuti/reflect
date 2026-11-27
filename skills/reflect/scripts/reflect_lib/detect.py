"""Dialect detection. First match wins.

canonical | canonical-pending | entries | shelf | memory | other | bare
"""
from __future__ import annotations

import json
from pathlib import Path

from . import common

_SWEEP_SKIP_NAMES = {"node_modules"}
_NESTED_SKIP_NAMES = {".git", "node_modules", "_archive"}
_NESTED_SKIP_PATH_SUBSTR = ".claude/worktrees"


def detect(target: Path):
    """Return (result, evidence:list[str])."""
    evidence = []
    shelves = common.find_all_shelf_dirs(target)

    # --- canonical -----------------------------------------------------
    for shelf in shelves:
        schema = shelf / "SCHEMA.md"
        index_dir = shelf / "_index"
        if not schema.is_file():
            continue
        try:
            text = common.read_text(schema)
        except OSError:
            continue
        stamp = common.canonical_stamp_in(text)
        if stamp is None:
            continue
        if not index_dir.is_dir():
            evidence.append(f"{schema} carries '{stamp}' but {index_dir} is missing")
            continue
        # lazy import to avoid a cycle at module load time
        from . import lint as lint_mod
        ok, lint_lines = lint_mod.lint_store(target, shelf)
        if not ok:
            n_fail = sum(1 for l in lint_lines if l.startswith("FAIL"))
            evidence.append(f"{schema} carries '{stamp}' and {index_dir} exists, "
                             f"but lint fails ({n_fail} problem line(s)) — not canonical yet")
            continue

        evidence.append(f"{schema} carries '{stamp}'")
        evidence.append(f"{index_dir} exists")
        evidence.append("lint passes")

        # A/D: canonical-pending — the store would otherwise be canonical, but (a) pre-canonical
        # content still holds a dialect's originals, or (b) the shelf is named context/ (the
        # canonical shelf name is knowledge/ only).
        pending_content = False
        pending_name = False
        pre = common.scan_pre_canonical(shelf)
        if pre:
            evidence.extend(common.pre_canonical_evidence_lines(shelf, pre))
            evidence.extend(common.pre_canonical_symlink_evidence_lines(shelf, pre))
            pending_content = True
        if shelf.name == "context":
            pending_name = True

        if not pending_content and not pending_name:
            return "canonical", evidence

        if pending_content:
            evidence.append("next: finish content conversion, then: reflect.py migrate --archive")
        if pending_name:
            evidence.append("next: rename context/ -> knowledge/: reflect.py migrate --yes")
        return "canonical-pending", evidence

    # --- entries ---------------------------------------------------------
    for shelf in shelves:
        entries = shelf / "entries"
        checker = shelf / "scripts" / "check-entries.py"
        if entries.is_dir():
            evidence.append(f"{entries} exists")
            return "entries", evidence
        if checker.is_file():
            evidence.append(f"{checker} exists")
            return "entries", evidence

    # --- shelf -------------------------------------------------------
    for shelf in shelves:
        readme = shelf / "README.md"
        learnings = shelf / "learnings"
        if readme.is_file():
            try:
                text = common.read_text(readme)
            except OSError:
                text = ""
            if "KB-INDEX" in text:
                evidence.append(f"{readme} contains 'KB-INDEX'")
                return "shelf", evidence
        if learnings.is_dir():
            evidence.append(f"{learnings} exists")
            return "shelf", evidence

    # --- memory ------------------------------------------------------
    for shelf in shelves:
        memory = shelf / "MEMORY.md"
        if memory.is_file():
            evidence.append(f"{memory} exists")
            return "memory", evidence

    # --- other ---------------------------------------------------------
    # C: docs/ and notes/ no longer count toward "other" at all — only loose .md directly
    # under knowledge/ or context/ still does, as before.
    loose_md = []
    for d in ("knowledge", "context"):
        dp = target / d
        if dp.is_dir():
            loose_md.extend(sorted(dp.rglob("*.md")))
    root_candidates = common.root_handoff_glob_candidates(target)
    qualifying = common.qualifying_handoff_files(root_candidates)
    non_qualifying = [p for p in root_candidates if p not in qualifying]
    if loose_md:
        evidence.append(f"{len(loose_md)} .md file(s) under knowledge/context, e.g. {loose_md[0]}")
        return "other", evidence
    if qualifying:
        evidence.append(f"root handoff-shaped file(s) present: {', '.join(p.name for p in qualifying)}")
        return "other", evidence

    # --- bare ------------------------------------------------------------
    # C: a HANDOFF-*.md-shaped file with no qualifying heading is an ordinary document, not a
    # store — report it, but the result is still bare (there's nothing to migrate).
    if non_qualifying:
        evidence.append(f"documents present, no store: {', '.join(p.name for p in non_qualifying)}")
    else:
        evidence.append("no knowledge/context shelf, no root handoff-shaped files")
    return "bare", evidence


# ---------------------------------------------------------------------------
# E: detect --sweep <dir> — one row per immediate child of `dir`, plus any NESTED store found
# 1-4 directories below that child (a shelf-named dir that isn't the child's own top-level
# shelf — e.g. azure/audit/knowledge/ nested a level below azure/'s own top-level shelf).
# ---------------------------------------------------------------------------

_NESTED_MARKER_FILES = {"SCHEMA.md", "INDEX.md", "00-INDEX.md", "MEMORY.md"}
_NESTED_MARKER_DIRS = {"entries", "learnings"}


def _looks_like_a_store(p: Path) -> bool:
    """L3: a candidate knowledge/context dir counts as a nested store only if it DIRECTLY
    (not recursively) contains one of the marker files, or an entries/ or learnings/ dir —
    not just any loose .md file anywhere inside it (that over-matched a plain docs/context/
    notes folder that was never a store)."""
    if any((p / name).is_file() for name in _NESTED_MARKER_FILES):
        return True
    if any((p / name).is_dir() for name in _NESTED_MARKER_DIRS):
        return True
    return False


def _find_nested_stores(child: Path, own_shelf) -> list:
    """Directories named knowledge/ or context/ at depth 1-4 below `child` that are NOT
    `own_shelf` (child's own top-level shelf, already reported in the row itself), skipping
    .git/, node_modules/, _archive/, .claude/worktrees/, and that look like a real store
    (`_looks_like_a_store`). Returns sorted Paths."""
    own_resolved = own_shelf.resolve() if own_shelf is not None else None
    found = []

    def walk(d: Path, depth: int):
        if depth > 4:
            return
        try:
            subdirs = sorted(p for p in d.iterdir() if p.is_dir())
        except OSError:
            return
        for p in subdirs:
            if p.name in _NESTED_SKIP_NAMES:
                continue
            rel = p.relative_to(child).as_posix()
            if _NESTED_SKIP_PATH_SUBSTR in rel:
                continue
            if p.name in ("knowledge", "context"):
                if own_resolved is None or p.resolve() != own_resolved:
                    if _looks_like_a_store(p):
                        found.append(p)
                continue  # never descend below a matched shelf dir
            walk(p, depth + 1)

    walk(child, 1)
    return sorted(set(found))


def sweep(dir_path: Path, as_json: bool = False) -> int:
    """E: one row per immediate child directory of `dir_path` (skipping names starting with
    '.' or '_', and node_modules) — `dir_path` itself is a container, never reported. Each row
    is the child's own detect result, entry count, and pending-pre-canonical-file count, plus
    any nested store found below it."""
    rows = []
    try:
        children = sorted(p for p in dir_path.iterdir() if p.is_dir())
    except OSError as exc:
        print(f"FAIL: cannot list {dir_path}: {exc}")
        return 0

    for child in children:
        name = child.name
        if name.startswith(".") or name.startswith("_") or name in _SWEEP_SKIP_NAMES:
            continue
        result, _evidence = detect(child)
        shelf = common.find_shelf_dir(child)
        n_entries = len(common.list_entry_files(shelf)) if shelf is not None else 0
        pre = common.scan_pre_canonical(shelf) if shelf is not None else {}
        n_pending = sum(len(files) for files in pre.values())

        nested_rows = []
        for nested_dir in _find_nested_stores(child, shelf):
            nested_result, _ne = detect(nested_dir.parent)
            nested_rows.append({
                "relpath": str(nested_dir.relative_to(child)),
                "result": nested_result,
            })

        rows.append({
            "name": name, "result": result, "entries": n_entries, "pending": n_pending,
            "nested": nested_rows,
        })

    if as_json:
        print(json.dumps(rows, indent=2))
        return 0

    for row in rows:
        print(f"{row['name']}  {row['result']}  entries={row['entries']}  pending={row['pending']}")
        for n in row["nested"]:
            print(f"  nested: {n['relpath']} ({n['result']})")
    return 0
