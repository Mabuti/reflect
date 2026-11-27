---
id: kb-one-fact
title: fixture store is canonical by construction, under context/
type: environment
ver: 2026-01-01
conf: measured
---

FACT: This entry exists only so `reflect.py lint` has one valid file to check in the
context-canonical fixture tree.
WHY: `detect` calls `lint_store` and only returns canonical/canonical-pending when it passes, so
this fixture needs at least one lint-clean entry.
DO: Treat this file as a template. Do not extend it with real project facts.
EV: tests/run.py asserts `detect` prints `canonical-pending` for this fixture tree (D: context/ is
the legacy shelf name), then `canonical` after `migrate --yes` renames it to `knowledge/`.
