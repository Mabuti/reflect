---
id: kb-one-fact
title: fixture store is canonical by construction
type: environment
ver: 2026-01-01
conf: measured
---

FACT: This entry exists only so `reflect.py lint` has one valid file to check in the canonical
fixture tree.
WHY: `detect` calls `lint_store` and only returns `canonical` when it passes, so a canonical
fixture needs at least one lint-clean entry.
DO: Treat this file as a template. Do not extend it with real project facts.
EV: tests/run.py asserts `detect` prints `canonical` for this fixture tree.
