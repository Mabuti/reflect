#!/usr/bin/env python3
"""T1 test support: shutil.move performs the rename (side effect) and THEN raises on the
SECOND call, proving the item is still journaled (and rolled back) even though the exception
made it look like the move never happened. Separate subprocess from tests/run.py itself, same
pattern as s2_move_failure_harness.py.

Usage: python3 t1_move_side_effect_harness.py <target_dir>
Prints one line: "rc=<int> calls=<int> archive_readme=<bool> archive_learnings=<bool>
knowledge_readme=<bool> knowledge_learnings=<bool>"
"""
from __future__ import annotations

import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from reflect_lib import common, migrate  # noqa: E402


def main() -> int:
    target = Path(sys.argv[1]).resolve()

    real_move = migrate.shutil.move
    calls = []

    def move_then_fail_second(src, dst):
        calls.append((src, dst))
        result = real_move(src, dst)
        if len(calls) == 2:
            raise PermissionError("injected failure after move side effect")
        return result

    migrate.shutil.move = move_then_fail_second
    try:
        rc = migrate.run_archive(target, yes=True, accept_refs=True)
    finally:
        migrate.shutil.move = real_move

    archive = target / "knowledge" / "_archive" / f"pre-canonical-{common.today_str()}"
    print(f"rc={rc} calls={len(calls)} "
          f"archive_readme={(archive / 'README.md').exists()} "
          f"archive_learnings={(archive / 'learnings' / 'NS-1-fixture-lesson.md').exists()} "
          f"knowledge_readme={(target / 'knowledge' / 'README.md').exists()} "
          f"knowledge_learnings={(target / 'knowledge' / 'learnings').exists()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
