#!/usr/bin/env python3
"""T1 test support: inject a failure AFTER the move phase completes (in EV repointing, or in
index regeneration), proving the WHOLE archive transaction — not just the move loop — rolls
back on failure. Separate subprocess from tests/run.py itself, same pattern as
s2_move_failure_harness.py.

Usage: python3 t1_post_move_failure_harness.py <target_dir> <repoint|index>
Prints one line: "rc=<int> archive_readme=<bool> knowledge_readme=<bool>
knowledge_learnings=<bool> knowledge_policy=<bool>"
"""
from __future__ import annotations

import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from reflect_lib import common, indexer, migrate  # noqa: E402


def main() -> int:
    target = Path(sys.argv[1]).resolve()
    mode = sys.argv[2]

    if mode == "repoint":
        old = migrate._repoint_ev_lines

        def fail(*args, **kwargs):
            raise RuntimeError("injected repoint failure")

        migrate._repoint_ev_lines = fail
        try:
            rc = migrate.run_archive(target, yes=True, accept_refs=True)
        finally:
            migrate._repoint_ev_lines = old
    elif mode == "index":
        old = indexer.write

        def fail(*args, **kwargs):
            raise RuntimeError("injected index-write failure")

        migrate.indexer.write = fail
        try:
            rc = migrate.run_archive(target, yes=True, accept_refs=True)
        finally:
            migrate.indexer.write = old
    else:
        print(f"unknown mode: {mode}")
        return 2

    archive = target / "knowledge" / "_archive" / f"pre-canonical-{common.today_str()}"
    print(f"rc={rc} archive_readme={(archive / 'README.md').exists()} "
          f"knowledge_readme={(target / 'knowledge' / 'README.md').exists()} "
          f"knowledge_learnings={(target / 'knowledge' / 'learnings').exists()} "
          f"knowledge_policy={(target / 'knowledge' / 'policy').exists()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
