#!/usr/bin/env python3
"""W2 confirm-round test support: stage_new's write-error branch used to return with ZERO
cleanup, leaving a freshly-created, now-empty entries/ (and, starting from a bare store with
no knowledge/ at all, the shelf itself) behind. This forces guarded_write_text to raise AFTER
guarded_mkdir has already created knowledge/ and knowledge/entries/, and checks that both are
gone afterward (neither existed before the call, so both are this run's to clean up).

Separate subprocess from tests/run.py itself, same pattern as u4_stage_new_cleanup_harness.py.

Usage: python3 w_stage_new_write_failure_harness.py <target_dir>
Prints one line: "rc=<int> knowledge_exists=<bool> entries_exists=<bool>"
"""
from __future__ import annotations

import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from reflect_lib import common, filing  # noqa: E402


def main() -> int:
    target = Path(sys.argv[1]).resolve()

    real_guarded_write_text = common.guarded_write_text

    def write_then_fail(target_arg, path, text):
        raise common.UnsafeWriteError("injected write failure for W2 confirm-round test")

    common.guarded_write_text = write_then_fail
    try:
        rc = filing.stage_new(
            target, title="write failure probe", typ="trap", conf="measured",
            fact="f", why="w", do="d", ev="e",
        )
    finally:
        common.guarded_write_text = real_guarded_write_text

    knowledge_exists = (target / "knowledge").is_dir()
    entries_exists = (target / "knowledge" / "entries").is_dir()
    print(f"rc={rc} knowledge_exists={knowledge_exists} entries_exists={entries_exists}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
