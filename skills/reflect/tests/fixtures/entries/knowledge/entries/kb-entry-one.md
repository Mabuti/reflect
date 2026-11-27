---
id: kb-entry-one
title: fixture entry number one
type: environment
ver: 2026-01-01
conf: measured
---

FACT: This is a small synthetic fact used only to exercise the entries dialect fixture.
WHY: The entries dialect needs at least one valid entry so migrate/lint have something to check.
DO: Keep this file short and schema-valid; it is not real project knowledge.
EV: tests/run.py asserts `detect` prints `entries` for this fixture tree.
