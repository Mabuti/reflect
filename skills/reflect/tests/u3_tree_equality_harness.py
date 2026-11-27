#!/usr/bin/env python3
"""U3 test support: a failed archive run on a project that ALREADY had an _archive/ directory
(from some earlier, unrelated archive) must leave the whole tree byte-for-byte equal to its
pre-run state — no new empty archive-date directory left behind as residue. Separate
subprocess from tests/run.py itself, same pattern as s2_move_failure_harness.py.

Usage: python3 u3_tree_equality_harness.py <target_dir> <repoint|index>
Prints one line: "rc=<int> tree_equal=<bool> extra=<comma-sep-relpaths-or-dash>"
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from reflect_lib import common, migrate  # noqa: E402


def tree_state(root: Path) -> dict:
    out = {}
    for p in sorted(root.rglob("*")):
        rel = str(p.relative_to(root))
        if p.is_symlink():
            out[rel] = ("symlink", os.readlink(p))
        elif p.is_dir():
            out[rel] = ("dir",)
        elif p.is_file():
            out[rel] = ("file", p.read_bytes())
    return out


def main() -> int:
    target = Path(sys.argv[1]).resolve()
    mode = sys.argv[2]

    # A pre-existing _archive/ from some earlier, unrelated archive run.
    old_archive = target / "knowledge" / "_archive" / "old"
    old_archive.mkdir(parents=True)
    (old_archive / "keep.txt").write_text("old archive\n", encoding="utf-8")

    before = tree_state(target)

    if mode == "repoint":
        real = common.guarded_write_text
        state = {"n": 0}

        def write_then_fail(t, path, text):
            real(t, path, text)
            if path.parent == target / "knowledge" / "entries":
                state["n"] += 1
                if state["n"] == 1:
                    raise RuntimeError("injected after first EV write")

        common.guarded_write_text = write_then_fail
        try:
            rc = migrate.run_archive(target, yes=True, accept_refs=True)
        finally:
            common.guarded_write_text = real
    elif mode == "index":
        real = common.guarded_write_text

        def write_index_then_fail(t, path, text):
            real(t, path, text)
            if path.parent == target / "knowledge" / "_index":
                raise RuntimeError("injected after first _index write")

        common.guarded_write_text = write_index_then_fail
        try:
            rc = migrate.run_archive(target, yes=True, accept_refs=True)
        finally:
            common.guarded_write_text = real
    else:
        print(f"unknown mode: {mode}")
        return 2

    after = tree_state(target)
    extra = sorted(set(after) - set(before))
    print(f"rc={rc} tree_equal={before == after} extra={','.join(extra) or '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
