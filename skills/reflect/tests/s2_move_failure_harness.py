#!/usr/bin/env python3
"""S2 test support: run migrate.run_archive with shutil.move monkeypatched to fail on the
SECOND call, proving the transactional rollback. This is a separate process from
tests/run.py's own (which stays subprocess-only per its header) — invoked BY a test function
in tests/run.py as its own subprocess, exactly as the S2 ticket's "monkeypatch shutil.move in
a subprocess test harness" option describes. Never imported directly by tests/run.py.

Usage: python3 s2_move_failure_harness.py <target_dir>
Prints one line: "rc=<int> calls=<int> readme_at_original=<bool> policy_untouched=<bool>
learnings_untouched=<bool>"
"""
from __future__ import annotations

import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from reflect_lib import migrate  # noqa: E402


def main() -> int:
    target = Path(sys.argv[1]).resolve()

    real_move = migrate.shutil.move
    calls = []

    def fail_second(src, dst):
        calls.append((src, dst))
        if len(calls) == 2:
            raise PermissionError("injected move failure (S2 test harness)")
        return real_move(src, dst)

    migrate.shutil.move = fail_second
    try:
        rc = migrate.run_archive(target, yes=True, accept_refs=True)
    finally:
        migrate.shutil.move = real_move

    readme_at_original = (target / "knowledge" / "README.md").is_file()
    policy_untouched = (target / "knowledge" / "policy" / "PO-1-fixture-policy.md").is_file()
    learnings_untouched = (target / "knowledge" / "learnings" / "NS-1-fixture-lesson.md").is_file()

    print(f"rc={rc} calls={len(calls)} readme_at_original={readme_at_original} "
          f"policy_untouched={policy_untouched} learnings_untouched={learnings_untouched}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
