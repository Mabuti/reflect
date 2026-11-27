#!/usr/bin/env python3
"""U1/U2 test support: four scenarios that exercise the guard-safe/minimal rollback restore
(U1) and the promotion of a post-move guard failure to a transaction failure (U2). Separate
subprocess from tests/run.py itself, same pattern as s2_move_failure_harness.py.

Usage: python3 u1_u2_transaction_harness.py <target_dir> <mode>
  mode = preexisting-symlink | restore-escape | indexer-guard | handoff-guard

Each mode prints one line; see the per-mode function for its exact fields.
"""
from __future__ import annotations

import shutil
import sys
from io import StringIO
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TESTS_DIR.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from reflect_lib import common, migrate  # noqa: E402


def preexisting_symlink(target: Path) -> None:
    """_index/ is ALREADY a symlink before the run; a post-move failure (indexer.write
    raising) must roll everything else back WITHOUT touching that pre-existing symlink."""
    outside = target.parent / f"{target.name}-outside-index"
    outside.mkdir()
    (outside / "trap.md").write_text("outside\n", encoding="utf-8")
    shutil.rmtree(target / "knowledge" / "_index")
    (target / "knowledge" / "_index").symlink_to(outside, target_is_directory=True)

    old = migrate.indexer.write

    def fail(*args, **kwargs):
        raise RuntimeError("injected post-move failure")

    migrate.indexer.write = fail
    try:
        rc = migrate.run_archive(target, yes=True, accept_refs=True)
    finally:
        migrate.indexer.write = old

    outside_marker_text = (outside / "trap.md").read_text(encoding="utf-8")
    outside_untouched = (outside_marker_text == "outside\n")
    print(f"rc={rc} index_still_symlink={(target / 'knowledge' / '_index').is_symlink()} "
          f"readme_restored={(target / 'knowledge' / 'README.md').is_file()} "
          f"outside_untouched={outside_untouched}")


def restore_escape(target: Path) -> None:
    """indexer.write REPLACES _index/ (a real dir at snapshot time) with a symlink, then
    raises. Restore must never write "through" that new symlink to whatever it points at."""
    outside = target.parent / f"{target.name}-outside-index"
    outside.mkdir()
    marker = outside / "trap.md"
    marker.write_text("outside marker\n", encoding="utf-8")

    old = migrate.indexer.write

    def swap_then_fail(*args, **kwargs):
        shutil.rmtree(target / "knowledge" / "_index")
        (target / "knowledge" / "_index").symlink_to(outside, target_is_directory=True)
        raise RuntimeError("injected after replacing _index with a symlink")

    migrate.indexer.write = swap_then_fail
    try:
        rc = migrate.run_archive(target, yes=True, accept_refs=True)
    finally:
        migrate.indexer.write = old

    marker_unchanged = (marker.read_text(encoding="utf-8") == "outside marker\n")
    print(f"rc={rc} marker_unchanged={marker_unchanged} "
          f"index_is_symlink={(target / 'knowledge' / '_index').is_symlink()}")


def indexer_guard(target: Path) -> None:
    """_index/ is a symlink from the start — indexer.write's OWN guarded write refuses (a
    return value, not a raised exception) — that refusal must still roll back the whole
    archive, never report GATE PASSED."""
    outside = target.parent / f"{target.name}-outside-index"
    outside.mkdir()
    original = target / "knowledge" / "_index" / "trap.md"
    (outside / "trap.md").write_bytes(original.read_bytes())
    shutil.rmtree(target / "knowledge" / "_index")
    (target / "knowledge" / "_index").symlink_to(outside, target_is_directory=True)

    captured = StringIO()
    old_stdout = sys.stdout
    sys.stdout = captured
    try:
        rc = migrate.run_archive(target, yes=True, accept_refs=True)
    finally:
        sys.stdout = old_stdout
    text = captured.getvalue()
    archive = target / "knowledge" / "_archive" / f"pre-canonical-{common.today_str()}"
    print(f"rc={rc} gate_passed={'GATE PASSED' in text} archive_dir_exists={archive.is_dir()} "
          f"index_still_symlink={(target / 'knowledge' / '_index').is_symlink()}")


def handoff_guard(target: Path) -> None:
    """HANDOFF.md is a symlink from the start — G's live-state carry refuses to write through
    it (a report line, not a raised exception) — that refusal must roll back the archive too,
    never report GATE PASSED."""
    outside = target.parent / f"{target.name}-outside-handoff.md"
    outside.write_text("outside handoff\n", encoding="utf-8")
    (target / "HANDOFF.md").symlink_to(outside)

    captured = StringIO()
    old_stdout = sys.stdout
    sys.stdout = captured
    try:
        rc = migrate.run_archive(target, yes=True, accept_refs=True)
    finally:
        sys.stdout = old_stdout
    text = captured.getvalue()
    archive = target / "knowledge" / "_archive" / f"pre-canonical-{common.today_str()}"
    print(f"rc={rc} gate_passed={'GATE PASSED' in text} archive_dir_exists={archive.is_dir()} "
          f"handoff_still_symlink={(target / 'HANDOFF.md').is_symlink()}")


MODES = {
    "preexisting-symlink": preexisting_symlink,
    "restore-escape": restore_escape,
    "indexer-guard": indexer_guard,
    "handoff-guard": handoff_guard,
}


def main() -> int:
    target = Path(sys.argv[1]).resolve()
    mode = sys.argv[2]
    fn = MODES.get(mode)
    if fn is None:
        print(f"unknown mode: {mode}")
        return 2
    fn(target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
