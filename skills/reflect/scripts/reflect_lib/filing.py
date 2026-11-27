"""stage-new — write ONE new entry file and lint it immediately.

Convenience for a filing worker (phase 2, §4 architecture) so it never
hand-writes frontmatter.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from . import common, lint

# I: stage-new --from-json's required/optional keys, shared with the usage-error check in
# reflect.py's cmd_stage_new (which flags giving --from-json together with any field flag).
FROM_JSON_REQUIRED_KEYS = {"title", "type", "conf", "fact", "why", "do", "ev"}
FROM_JSON_OPTIONAL_KEYS = {"tags", "supersedes", "binding"}
FROM_JSON_ALLOWED_KEYS = FROM_JSON_REQUIRED_KEYS | FROM_JSON_OPTIONAL_KEYS


def stage_new(target: Path, title: str, typ: str, conf: str, fact: str, why: str,
              do: str, ev: str, tags=None, supersedes=None, binding: bool = False) -> int:
    shelf = common.find_shelf_dir(target)
    if shelf is None:
        shelf = target / "knowledge"
    entries = common.entries_dir(shelf)

    # W2: validate EVERY field before creating any directory — a usage error (bad type/conf,
    # a bad --binding combination) must never leave a freshly-created, now-orphaned entries/
    # directory behind just because the validation that would have caught it ran too late.
    if typ not in common.TYPES:
        print(f"FAIL: bad type '{typ}', must be one of {sorted(common.TYPES)}")
        return 2
    if conf not in common.CONF:
        print(f"FAIL: bad conf '{conf}', must be one of {sorted(common.CONF)}")
        return 2
    if binding and typ != "convention":
        print(f"FAIL: --binding requires --type convention, got '{typ}'")
        return 2

    slug = common.slugify(title)
    fname = f"kb-{slug}.md"
    path = entries / fname
    if path.exists():
        print(f"FAIL: {path} already exists — choose a different title or edit it directly")
        return 1

    # W2 (confirm-round gap): record EVERY directory THIS call creates — the shelf itself
    # (knowledge/) as well as entries/ — not just entries/. guarded_mkdir(target, entries)
    # creates both together, in one call, whenever neither pre-existed, so a run that starts
    # from a bare store (no knowledge/ at all) must be able to clean up BOTH on any later
    # failure, deepest first, and never touch a directory that existed before this call.
    created_dirs = []
    if not shelf.is_dir():
        created_dirs.append(shelf)
    if not entries.is_dir():
        created_dirs.append(entries)

    def _cleanup_created_dirs() -> None:
        # Deepest first (entries/ before its parent shelf/), and only ever a directory this
        # call itself created. guarded_rmdir_if_empty no-ops on anything not empty, so a
        # pre-existing shelf that happens to hold other content is never at risk — but we
        # don't even offer it, since it's excluded from created_dirs to begin with.
        for d in sorted(created_dirs, key=lambda p: len(p.parts), reverse=True):
            try:
                common.guarded_rmdir_if_empty(target, d)
            except common.UnsafeWriteError:
                pass  # best-effort; the ORIGINAL failure is still what gets reported

    # Use the guarded mkdir, not a raw one — a symlinked `knowledge/` would otherwise have
    # entries/ created THROUGH it, outside the target, before the write-path guard ever gets
    # a chance to refuse the write that follows.
    try:
        common.guarded_mkdir(target, entries)
    except common.UnsafeWriteError as exc:
        print(f"FAIL: {exc}")
        _cleanup_created_dirs()
        return 1

    fm_lines = [
        "---",
        f"id: kb-{slug}",
        f"title: {title}",
        f"type: {typ}",
        f"ver: {common.today_str()}",
        f"conf: {conf}",
    ]
    if tags:
        fm_lines.append(f"tags: [{', '.join(tags)}]")
    if binding:
        fm_lines.append("binding: true")
    if supersedes:
        fm_lines.append(f"supersedes: [{', '.join(supersedes)}]")
    fm_lines.append("---")

    body_lines = [
        "",
        f"FACT: {fact}",
        f"WHY: {why}",
        f"DO: {do}",
        f"EV: {ev}",
        "",
    ]
    try:
        common.guarded_write_text(target, path, "\n".join(fm_lines) + "\n" + "\n".join(body_lines))
    except common.UnsafeWriteError as exc:
        print(f"FAIL: {exc}")
        # W2 (confirm-round gap): this branch used to return with zero cleanup, leaving a
        # freshly created, now-empty entries/ (and knowledge/, from a bare store) behind.
        _cleanup_created_dirs()
        return 1

    ok, lines = lint.lint_one_entry(shelf, path)
    for line in lines:
        print(line)
    if not ok:
        # Never leave an invalid entry in the store. Two things go wrong if we do:
        # a later `gate` fails far from the cause, and the natural recovery —
        # same title, corrected prose — trips the "already exists" guard above,
        # which reports a different error and hides the real lint failure.
        # U4: this cleanup goes through the guard too — we just wrote `path` ourselves via
        # guarded_write_text, so we know it's safe, but a raw unlink() here would be the one
        # unguarded mutation left in this file, and an audit shouldn't have to special-case it.
        # W2 (confirm-round gap): also remove every directory THIS call created (entries/ and,
        # from a bare store, knowledge/ itself), deepest first — never a pre-existing one.
        try:
            common.guarded_unlink(target, path)
            _cleanup_created_dirs()
        except common.UnsafeWriteError as exc:
            print(f"FAIL: could not clean up {path} after a lint failure: {exc}")
            return 1
        print(f"FAIL: {path} — not written (lint failed; nothing left on disk, retry is clean)")
        return 1
    print(f"PASS: {path}")
    return 0


def _read_json_source(path_or_dash: str) -> str:
    if path_or_dash == "-":
        return sys.stdin.read()
    return Path(path_or_dash).read_text(encoding="utf-8")


def stage_new_from_json(target: Path, path_or_dash: str) -> int:
    """I: stage-new --from-json <file> (or '-' for stdin). Reads a JSON OBJECT with the same
    fields the flag path takes, validates it the SAME way, and calls the SAME stage_new() —
    shared code, not a duplicate write path. Exists because entry text about code routinely
    holds shell-hostile substrings (->, >=, <root>, touch, quotes, embedded newlines) that a
    argument safety check reads as a redirect or a write when passed as argv."""
    try:
        raw = _read_json_source(path_or_dash)
    except OSError as exc:
        print(f"FAIL: cannot read {path_or_dash}: {exc}")
        return 2

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"FAIL: invalid JSON in {path_or_dash}: {exc}")
        return 2

    if not isinstance(data, dict):
        print(f"FAIL: --from-json expects a JSON object, got {type(data).__name__}")
        return 2

    unknown = sorted(set(data) - FROM_JSON_ALLOWED_KEYS)
    if unknown:
        print(f"FAIL: unknown key(s) in --from-json input: {', '.join(unknown)}")
        return 2

    missing = sorted(FROM_JSON_REQUIRED_KEYS - set(data))
    if missing:
        print(f"FAIL: missing required key(s) in --from-json input: {', '.join(missing)}")
        return 2

    for key in FROM_JSON_REQUIRED_KEYS:
        if not isinstance(data[key], str):
            print(f"FAIL: key '{key}' must be a string, got {type(data[key]).__name__}")
            return 2

    def _list_or_comma(value, key_name):
        if value is None:
            return None, None
        if isinstance(value, str):
            return [v.strip() for v in value.split(",") if v.strip()], None
        if isinstance(value, list):
            # C10: every element must be a str, or this reaches ', '.join(...) downstream
            # (stage_new's fm_lines construction) and raises a TypeError traceback instead of
            # a clean usage error.
            if not all(isinstance(v, str) for v in value):
                return None, f"key '{key_name}' must be a list of strings"
            return value, None
        return None, f"key '{key_name}' must be a list or a comma-separated string"

    tags, err = _list_or_comma(data.get("tags"), "tags")
    if err:
        print(f"FAIL: {err}")
        return 2
    supersedes, err = _list_or_comma(data.get("supersedes"), "supersedes")
    if err:
        print(f"FAIL: {err}")
        return 2

    binding = data.get("binding", False)
    if not isinstance(binding, bool):
        print(f"FAIL: key 'binding' must be a boolean, got {type(binding).__name__}")
        return 2

    return stage_new(
        target, title=data["title"], typ=data["type"], conf=data["conf"],
        fact=data["fact"], why=data["why"], do=data["do"], ev=data["ev"],
        tags=tags, supersedes=supersedes, binding=binding,
    )
