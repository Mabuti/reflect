---
id: kb-entry-two
title: fixture entry number two
type: trap
ver: 2026-01-02
conf: sourced
---

FACT: A second synthetic entry, distinct type, so the fixture has more than one file.
WHY: Exercises index/stats code paths that behave differently with 1 vs 2+ entries.
DO: Keep this file short and schema-valid; it is not real project knowledge.
EV: tests/run.py asserts `detect` prints `entries` for this fixture tree.
