#!/usr/bin/env python3
"""T3 test support: inject a KeyboardInterrupt during the move phase, or during the ROLLBACK
that follows a forward failure, proving BaseException (not just Exception) is caught, rolled
back where possible, reported, and re-raised so the process still exits as interrupted.
Separate subprocess from tests/run.py itself, same pattern as s2_move_failure_harness.py.

Usage: python3 t3_interrupt_harness.py <target_dir> <move|rollback>
Prints one line: "outcome=<raised:TYPE|returned:N> calls=<int> left=<comma-sep-relpaths>
knowledge_readme=<bool>"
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
    mode = sys.argv[2]

    real_move = migrate.shutil.move
    calls = []

    if mode == "move":
        def patched(src, dst):
            calls.append((src, dst))
            if len(calls) == 2:
                raise KeyboardInterrupt("injected BaseException in move phase")
            return real_move(src, dst)
    elif mode == "rollback":
        def patched(src, dst):
            calls.append((src, dst))
            if len(calls) == 3:
                raise PermissionError("injected forward failure")
            if len(calls) == 4:
                raise KeyboardInterrupt("injected BaseException during rollback")
            return real_move(src, dst)
    else:
        print(f"unknown mode: {mode}")
        return 2

    migrate.shutil.move = patched
    try:
        try:
            rc = migrate.run_archive(target, yes=True, accept_refs=True)
            outcome = f"returned:{rc}"
        except BaseException as exc:  # noqa: BLE001 — the harness must observe it either way
            outcome = f"raised:{type(exc).__name__}"
    finally:
        migrate.shutil.move = real_move

    archive = target / "knowledge" / "_archive" / f"pre-canonical-{common.today_str()}"
    left = sorted(str(p.relative_to(target)) for p in archive.rglob("*") if p.is_file()) \
        if archive.is_dir() else []
    print(f"outcome={outcome} calls={len(calls)} left={','.join(left) or '-'} "
          f"knowledge_readme={(target / 'knowledge' / 'README.md').exists()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
