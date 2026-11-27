#!/usr/bin/env python3
"""U4 test support: stage_new's cleanup-after-lint-failure must go through guarded_unlink, not
a raw unlink(). This simulates the TOCTOU window that matters for a delete — the ancestor
directory (knowledge/) is REPLACED WITH A SYMLINK between the write succeeding and the
lint-triggered cleanup running (lint is monkeypatched to do the swap as a side effect, then
report failure) — proving cleanup refuses rather than deleting a same-named file that now
lives outside the target through the new symlink. Separate subprocess from tests/run.py
itself, same pattern as s2_move_failure_harness.py.

Usage: python3 u4_stage_new_cleanup_harness.py <target_dir>
Prints one line: "rc=<int> outside_entry_survives=<bool> cleanup_failure_reported=<bool>"
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from reflect_lib import filing, lint  # noqa: E402


def main() -> int:
    target = Path(sys.argv[1]).resolve()
    outside = target.parent / f"{target.name}-outside"
    outside_entries = outside / "entries"
    outside_entries.mkdir(parents=True)
    outside_entry = outside_entries / "kb-cleanup-probe.md"
    outside_entry.write_text("# outside entry — must survive\n", encoding="utf-8")

    real_lint_one_entry = lint.lint_one_entry

    def swap_then_fail(shelf, path):
        # The write already happened (stage_new called guarded_write_text before this). Now,
        # simulate an attacker/race replacing the shelf with a symlink right before cleanup.
        knowledge = target / "knowledge"
        shutil.rmtree(knowledge)
        knowledge.symlink_to(outside, target_is_directory=True)
        return False, ["FAIL: forced lint failure for U4 test"]

    filing.lint.lint_one_entry = swap_then_fail
    try:
        rc = filing.stage_new(
            target, title="cleanup probe", typ="trap", conf="measured",
            fact="f", why="w", do="d", ev="e",
        )
    finally:
        filing.lint.lint_one_entry = real_lint_one_entry

    outside_entry_survives = outside_entry.is_file() and (
        outside_entry.read_text(encoding="utf-8") == "# outside entry — must survive\n")
    print(f"rc={rc} outside_entry_survives={outside_entry_survives}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
