"""gate — lint + index --check, the single command SKILL.md runs before reporting done."""
from __future__ import annotations

from pathlib import Path

from . import indexer, lint


def run(target: Path) -> int:
    print("=== lint ===")
    lint_ok = lint.run(target) == 0

    print("\n=== index --check ===")
    idx_ok = indexer.check(target) == 0

    overall_ok = lint_ok and idx_ok
    print(f"\nGATE {'PASSED' if overall_ok else 'FAILED'} "
          f"(lint={'ok' if lint_ok else 'FAIL'}, index --check={'ok' if idx_ok else 'FAIL'})")
    return 0 if overall_ok else 1
