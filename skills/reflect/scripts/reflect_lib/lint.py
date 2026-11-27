"""Entry linter — follows the reference entry-checking logic (read-only reference,
not imported) plus the new canonical checks:

  (a) no credential-shaped strings anywhere in an entry file
  (b) binding: true requires type: convention
  (c) supersedes must reference an id that exists (warn if it isn't itself
      marked status: superseded)

Plus the workspace-root "two handoff files" anti-pattern.
"""
from __future__ import annotations

import os
from pathlib import Path

from . import common


def _lint_entry_file(path: Path, ids_present: set):
    """Return (fails:list[str], warns:list[str]) for one entry file."""
    fails, warns = [], []
    name = path.name
    text = common.read_text(path)
    meta, body = common.parse_frontmatter(text)
    if meta is None:
        return [f"FAIL {name}: no frontmatter"], []

    for k in common.REQUIRED_FRONTMATTER:
        if k not in meta:
            fails.append(f"FAIL {name}: missing '{k}'")

    if meta.get("type") not in common.TYPES:
        fails.append(f"FAIL {name}: bad type '{meta.get('type')}'")
    if meta.get("conf") not in common.CONF:
        fails.append(f"FAIL {name}: bad conf '{meta.get('conf')}'")
    if meta.get("id") and meta["id"] != name[:-3]:
        fails.append(f"FAIL {name}: id '{meta['id']}' != filename")
    import re as _re
    if not _re.match(r"^\d{4}-\d{2}-\d{2}$", str(meta.get("ver", ""))):
        fails.append(f"FAIL {name}: bad ver '{meta.get('ver')}'")
    if meta.get("conf") == "inferred" and "confirm" not in body.lower():
        fails.append(f"FAIL {name}: inferred but does not say what would confirm it")

    w = common.prose_words(body)
    if w > common.CAP_PROSE_WORDS:
        fails.append(f"FAIL {name}: {w} prose words > {common.CAP_PROSE_WORDS}")

    for lab in ("FACT:", "WHY:", "DO:", "EV:"):
        if lab not in body:
            fails.append(f"FAIL {name}: missing {lab}")

    # (a) credential-shaped strings — scan whole file (frontmatter + body).
    for lineno, label in common.scan_text_for_credentials(text):
        fails.append(f"FAIL {name}:{lineno}: credential-shaped string found ({label})")

    # (b) binding: true requires type: convention
    if meta.get("binding") is True and meta.get("type") != "convention":
        fails.append(f"FAIL {name}: binding: true requires type: convention, got '{meta.get('type')}'")

    # (c) supersedes must reference an existing id (warn only past existence)
    supersedes = meta.get("supersedes")
    if supersedes:
        if isinstance(supersedes, str):
            supersedes = [supersedes]
        for sid in supersedes:
            if sid not in ids_present:
                fails.append(f"FAIL {name}: supersedes '{sid}' but no entry with that id exists")

    return fails, warns


def _lint_supersede_status(entries_meta: dict) -> list:
    """Recommended (warn, not fail): an entry referenced by 'supersedes'
    should itself carry status: superseded."""
    warns = []
    superseded_by = {}
    for fname, meta in entries_meta.items():
        supersedes = meta.get("supersedes")
        if not supersedes:
            continue
        if isinstance(supersedes, str):
            supersedes = [supersedes]
        for sid in supersedes:
            superseded_by.setdefault(sid, []).append(meta.get("id", fname))
    for sid, by in superseded_by.items():
        target_meta = entries_meta.get(f"{sid}.md")
        if target_meta is not None and target_meta.get("status") != "superseded":
            warns.append(f"WARN {sid}.md: superseded by {', '.join(by)} but status != 'superseded'")
    return warns


def _lint_root_handoff(target: Path) -> list:
    handoff = target / "HANDOFF.md"
    # C: apply the SAME handoff-heading test as detect.py/migrate.py — a filename-shaped
    # sibling with no qualifying heading (e.g. HANDOFF-TO-DEVS.md) is an ordinary document,
    # never a second handoff file, and must never trip this FAIL.
    candidates = common.root_handoff_glob_candidates(target)
    siblings = common.qualifying_handoff_files(candidates)
    if handoff.is_file() and siblings:
        names = ", ".join(p.name for p in siblings)
        return [f"FAIL HANDOFF.md: second handoff-shaped file(s) present alongside it: {names}"]
    return []


def _lint_credential_file(path: Path, display_name: str) -> list:
    """Scan a commit-scope document with the same refusal-shaped credential report."""
    try:
        if path.is_symlink():
            data = os.fsencode(os.readlink(path))
        else:
            size = path.stat().st_size
            if size > common.CREDENTIAL_SCAN_CAP_BYTES:
                return [common.credential_scan_cap_message(display_name, size)]
            data = path.read_bytes()
            if len(data) > common.CREDENTIAL_SCAN_CAP_BYTES:
                return [common.credential_scan_cap_message(display_name, len(data))]
    except OSError as exc:
        return [f"FAIL: could not read {display_name} for credential scan ({exc}) — nothing committed"]
    fails = []
    for view_name, text in common.scan_views(data):
        seen = set()
        for lineno, label in common.scan_text_for_credentials(text):
            if (lineno, label) in seen:
                continue
            seen.add((lineno, label))
            view_label = label if view_name == "utf-8" else f"{label}, {view_name} view"
            fails.append(
                f"FAIL: credential-shaped string in {display_name}:{lineno} "
                f"({view_label}) — nothing committed"
            )
    return fails


def _lint_pre_canonical(shelf: Path) -> list:
    """A: WARN (never FAIL) on pre-canonical content — so `gate` still passes on a store
    mid-migration. Mirrors detect.py's canonical-pending evidence lines."""
    if shelf is None:
        return []
    pre = common.scan_pre_canonical(shelf)
    if not pre:
        return []
    warns = [f"WARN {line} of pre-canonical content"
              for line in common.pre_canonical_evidence_lines(shelf, pre)]
    warns.extend(f"WARN {line}" for line in common.pre_canonical_symlink_evidence_lines(shelf, pre))
    warns.append("WARN pre-canonical content present — finish content conversion, then: "
                  "reflect.py migrate --archive")
    return warns


def lint_store(target: Path, shelf: Path = None):
    """Return (ok: bool, lines: list[str]).

    `lines` mixes FAIL and WARN lines in file order; caller decides how to
    print them. ok is False iff at least one FAIL line exists.
    """
    if shelf is None:
        shelf = common.find_shelf_dir(target)
    fails, warns = [], []

    if shelf is not None:
        files = common.list_entry_files(shelf)
        # First pass: collect ids and per-file meta for cross-checks.
        ids_present = set()
        entries_meta = {}
        for f in files:
            meta, _ = common.parse_frontmatter(common.read_text(f))
            if meta:
                entries_meta[f.name] = meta
                if meta.get("id"):
                    ids_present.add(meta["id"])
        for f in files:
            ffails, fwarns = _lint_entry_file(f, ids_present)
            fails.extend(ffails)
            warns.extend(fwarns)
        warns.extend(_lint_supersede_status(entries_meta))
        warns.extend(_lint_pre_canonical(shelf))

    fails.extend(_lint_root_handoff(target))
    for name in ("HANDOFF.md", "CLAUDE.md"):
        path = target / name
        if path.is_file():
            fails.extend(_lint_credential_file(path, name))

    lines = fails + warns
    return (len(fails) == 0), lines


def lint_one_entry(shelf: Path, path: Path):
    """Lint a single entry file against the rest of the store. Used by
    `stage-new` right after it writes a new file. Returns (ok, lines)."""
    ids_present = set()
    for f in common.list_entry_files(shelf):
        meta, _ = common.parse_frontmatter(common.read_text(f))
        if meta and meta.get("id"):
            ids_present.add(meta["id"])
    fails, warns = _lint_entry_file(path, ids_present)
    return (len(fails) == 0), fails + warns


def run(target: Path) -> int:
    ok, lines = lint_store(target)
    n_fail = sum(1 for l in lines if l.startswith("FAIL"))
    n_warn = sum(1 for l in lines if l.startswith("WARN"))
    for line in lines:
        print(line)
    shelf = common.find_shelf_dir(target)
    n_entries = len(common.list_entry_files(shelf)) if shelf else 0
    if not ok:
        print(f"\n{n_fail} failure(s), {n_warn} warning(s) across {n_entries} entries")
        return 1
    print(f"OK — {n_entries} entries, {n_warn} warning(s), all within "
          f"{common.CAP_PROSE_WORDS} prose words and schema-valid")
    return 0
