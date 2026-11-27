"""Bare scaffold. Builds the EMPTY canonical shape.

Idempotent: anything already on disk is left alone and reported as skipped.
Shared with migrate.py's step 1 (structure), which calls ensure_structure()
on top of an existing, non-empty shelf.
"""
from __future__ import annotations

from pathlib import Path

from . import common, indexer

SCHEMA_MD = f"""---
id: KB-SCHEMA
title: canonical entry schema
type: convention
ver: {{ver}}
conf: sourced
{common.CANONICAL_STAMP}
---

# Entry schema (canonical, reflect)

FACT: Every fact in this store is ONE file under `entries/`, named `kb-<slug>.md`, with this exact
frontmatter and body contract. `{common.CANONICAL_STAMP}` on THIS file is what `reflect.py detect`
looks for to call a store canonical.

WHY: One fact per file makes dedupe, supersede and lint tractable; a shared contract is what lets a
generic script (not a project-specific one) lint and index every store built this way.

DO: Frontmatter — `id` (must equal filename minus `.md`), `title`, `type`, `ver` (`YYYY-MM-DD`),
`conf`, optional `tags: [a, b]`, `src`, `binding: true` (only on `type: convention`), `status:
superseded` + `supersedes: [id, ...]` when a fact replaces an older one. Body: four inline lines,
`FACT:` / `WHY:` / `DO:` / `EV:`, prose capped at {common.CAP_PROSE_WORDS} words (code blocks and
tables exempt). `type` one of: {", ".join(sorted(common.TYPES))}. `conf` one of: {", ".join(sorted(common.CONF))}
— `inferred` MUST say in the body what would confirm it. Caveman prose; literals (commands, paths,
SQL, errors, quotes) stay exact.

EV: `reflect.py lint` enforces every rule above, plus: no credential-shaped string anywhere in the
file; `binding: true` requires `type: convention`; `supersedes` must name an id that exists.
"""

TOKEN_ECONOMICS_MD = """# Token economics — the rules (project-agnostic)

This file ships with every canonical store `reflect.py scaffold`/`migrate` creates. It carries the
RULES, not this project's measured numbers — run `reflect.py stats` for those.

## 1. Log and store are different things

A session log (transcript, `session index`, a `session log`) is append-only, grows forever, and
is read rarely, by search. This store is deduplicated, current, and is read every session. Never
merge them — the log's value is completeness, the store's value is staying small.

## 2. Progressive disclosure

Read order is `INDEX.md` -> the one `_index/<type>.md` list you need -> the one entry file you need
-> nothing else. `INDEX.md` never carries payload, only counts, links and the 10 newest facts.

## 3. Entry format

Caveman prose, one fact per file, ~120 prose words enforced by `reflect.py lint`. Code blocks and
tables are exempt from the cap. Compressed frontmatter (`ver`, `conf`, `src`, not `verified`,
`confidence`, `sources`). Omit defaults — no `status` unless superseded, no `supersedes` unless
non-empty. Inline `FACT:`/`WHY:`/`DO:`/`EV:` instead of four headings. Literals (commands, SQL,
paths, error text, quotes) are never cavemanned.

## 4. `conf` is the anti-rework field

`measured` = someone ran it. `sourced` = a human said it, quoted. `inferred` = neither, and the
entry MUST say what would confirm it. Without this every reader re-verifies, or trusts a guess.

## 5. Supersede, never overwrite

A fact discovered wrong gets a NEW entry with `supersedes: [old-id]`; the old entry gets
`status: superseded`. Overwriting erases the record that the question was ever settled, and invites
re-litigating it.

## 6. Delegation is a context strategy

A subagent's context is not the caller's. Scouts return conclusions, not file dumps. Workers write
to files (`_staging/`, gitignored) and are curated from disk, not pasted into the conversation raw.

## 7. Anti-patterns

| Don't | Do |
|---|---|
| Read a whole big file to find one fact | `grep`/`reflect.py stats --similar` first |
| File the same fact reworded every session | Dedupe against `_index/<type>.md` and titles first |
| Overwrite a wrong entry | `supersedes` + `status: superseded` |
| Hand-edit `INDEX.md` or `_index/*.md` | `reflect.py index` |
| Put a rule with no reason in `entries/` | `FACT`/`WHY` together — a rule without WHY gets argued with |
| Store a credential or connection string in `EV:` | Point at where it lives (a secret manager) |

## 8. Enforcement

```
python3 scripts/reflect.py lint <path>     # cap, required fields, valid type/conf, id==filename,
                                            # ver format, FACT/WHY/DO/EV, credential scan, binding rule
python3 scripts/reflect.py index <path>    # regenerate INDEX.md + _index/<type>.md
python3 scripts/reflect.py gate <path>     # lint + index --check
```

Run `gate` before reporting a reflect run done.
"""

HANDOFF_TEMPLATE = """# HANDOFF

Generated {gen_date} by `reflect.py scaffold`. Rewritten by `/reflect` at the end of each session,
newest-first. This is the ONE handoff file for this workspace — never a `HANDOFF-<date>.md` or
`NEXT-SESSION.md` sibling.

## {gen_date}

### Where work was left off
(nothing yet — this workspace was just scaffolded)

### Next
(nothing yet)

### Open decisions
(none yet)

### Held in reserve
(none)

### Traps that bit this session
(none)

### Scripts
(none)
"""

GITIGNORE_STAGING_LINE = "{shelf_name}/_staging/"


def ensure_structure(shelf: Path, ver: str = None):
    """Create the canonical directory/file skeleton under `shelf` (knowledge/
    or context/). Idempotent — anything already present is skipped and
    reported. Returns (created:list[str], skipped:list[str]).
    """
    ver = ver or common.today_str()
    created, skipped = [], []

    target = shelf.parent
    for sub in ("entries", "cases", "_archive", "_staging", "_index"):
        d = shelf / sub
        if d.is_dir():
            skipped.append(str(d))
        else:
            common.guarded_mkdir(target, d)
            created.append(str(d))

    schema = shelf / "SCHEMA.md"
    if schema.is_file():
        text = common.read_text(schema)
        if common.canonical_stamp_in(text) is None:
            # Stamp an existing SCHEMA.md rather than overwrite its content —
            # migrate uses this path; scaffold's own SCHEMA.md always has it.
            common.guarded_write_text(target, schema, text.rstrip("\n") + f"\n\n{common.CANONICAL_STAMP}\n")
            created.append(f"{schema} (stamped)")
        else:
            skipped.append(str(schema))
    else:
        common.guarded_write_text(target, schema, SCHEMA_MD.format(ver=ver))
        created.append(str(schema))

    econ = shelf / "TOKEN_ECONOMICS.md"
    if econ.is_file():
        skipped.append(str(econ))
    else:
        common.guarded_write_text(target, econ, TOKEN_ECONOMICS_MD)
        created.append(str(econ))

    return created, skipped


def ensure_index_files(shelf: Path):
    """Make sure INDEX.md and _index/*.md exist (empty lists ok)."""
    if not (shelf / "INDEX.md").is_file() or not any((shelf / "_index").glob("*.md")):
        # G: preserve a hand-written INDEX.md (archive + carry 'live state') before it is
        # replaced by the generated one.
        indexer.archive_handwritten_index(shelf.parent, shelf)
        indexer.write(shelf.parent)


def ensure_handoff(target: Path):
    handoff = target / "HANDOFF.md"
    if handoff.is_file():
        return False
    common.guarded_write_text(target, handoff, HANDOFF_TEMPLATE.format(gen_date=common.today_str()))
    return True


def ensure_gitignore(target: Path, shelf_name: str):
    gi = target / ".gitignore"
    line = GITIGNORE_STAGING_LINE.format(shelf_name=shelf_name)
    if gi.is_file():
        text = common.read_text(gi)
        if line in text.splitlines():
            return False
        sep = "" if text.endswith("\n") or text == "" else "\n"
        common.guarded_write_text(target, gi, text + sep + line + "\n")
        return True
    common.guarded_write_text(target, gi, line + "\n")
    return True


def scaffold(target: Path) -> int:
    shelf = common.find_shelf_dir(target)
    two = common.find_all_shelf_dirs(target)
    if len(two) > 1:
        print(f"two shelves found ({', '.join(str(s) for s in two)}) — STOP, ask the user which one")
        return 1
    if shelf is not None and shelf.name == "context":
        # C8: scaffold must NEVER create or write into a legacy context/ shelf — that
        # contradicts D's one-name rule (knowledge/ only). Route to migrate --yes instead,
        # which renames context/ -> knowledge/ (and is a no-op on an already-canonical one).
        print(f"legacy context/ shelf found at {shelf} — scaffold never writes into context/. "
              f"Run `reflect.py migrate --yes` first (it renames context/ to knowledge/), "
              f"then scaffold again if still needed.")
        return 1
    if shelf is None:
        shelf = target / "knowledge"

    # V2: scaffold runs inside the same transaction machinery as migrate --yes/--archive —
    # snapshot everything it might touch BEFORE the first write, and roll back to it if any
    # step raises (a write-path guard refusal, or anything else).
    scaffold_snapshot_paths = [
        shelf, target / "HANDOFF.md", target / ".gitignore", target / "CLAUDE.md",
    ]
    try:
        snapshot = common.snapshot_paths(scaffold_snapshot_paths)
    except BaseException as exc:  # noqa: BLE001
        print(f"FAIL: could not snapshot the workspace before scaffolding: "
              f"{type(exc).__name__}: {exc}")
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return 1

    run_error = None
    try:
        created, skipped = ensure_structure(shelf)
        ensure_index_files(shelf)
        handoff_created = ensure_handoff(target)
        gi_created = ensure_gitignore(target, shelf.name)
    except BaseException as exc:  # noqa: BLE001 — V2/T3: ANY failure rolls back EVERYTHING
        run_error = exc

    if run_error is not None:
        print(f"FAIL: scaffold step failed: {type(run_error).__name__}: {run_error}")
        print("restoring the shelf/HANDOFF.md/.gitignore/CLAUDE.md to their pre-run state:")
        restore_problems = common.restore_snapshot(target, snapshot)
        if restore_problems:
            print("FAIL: could not fully restore state — the path(s) below may still hold a "
                  "partial change:")
            for p, rexc in restore_problems:
                print(f"  {p} ({type(rexc).__name__}: {rexc})")
        if isinstance(run_error, (KeyboardInterrupt, SystemExit)):
            raise run_error
        return 1

    for c in created:
        print(f"created {c}")
    for s in skipped:
        print(f"skipped (already exists) {s}")
    print(f"{'created' if handoff_created else 'skipped (already exists)'} {target / 'HANDOFF.md'}")
    print(f"{'updated' if gi_created else 'skipped (already present)'} {target / '.gitignore'} "
          f"({shelf.name}/_staging/ line)")

    claude_md = target / "CLAUDE.md"
    pointer = f"Read {shelf.name}/INDEX.md before planning. Reflect at session end: /reflect."
    if claude_md.is_file() and not claude_md.is_symlink():
        text = common.read_text(claude_md)
        if pointer not in text:
            candidate = text.rstrip("\n") + "\n\n" + pointer + "\n"
            if common.approx_tokens(candidate) <= 800:
                try:
                    common.guarded_write_text(target, claude_md, candidate)
                    print(f"appended pointer line to {claude_md}")
                except common.UnsafeWriteError as exc:
                    print(f"pointer NOT added: {exc} — add this line by hand:\n  {pointer}")
            else:
                print(f"CLAUDE.md is at/near its 800-token budget — add this line by hand:\n  {pointer}")
        else:
            print(f"{claude_md} already carries the pointer line")
    elif claude_md.is_symlink():
        print(f"pointer NOT added: {claude_md} is a symlink — add this line by hand:\n  {pointer}")
    else:
        print(f"no CLAUDE.md found — add this line by hand when one exists:\n  {pointer}")

    print("no host-integration edit made — host setup owns that step")
    return 0
