---
id: kb-one-fact
title: fixture store is canonical by construction
type: environment
ver: 2026-01-01
conf: measured
---

FACT: This is a small synthetic fact used only to exercise the L1 fixture.
WHY: detect needs at least one lint-clean entry to call a store canonical (or canonical-pending).
DO: Keep this file short and schema-valid; it is not real project knowledge.
EV: tests/run.py asserts detect prints canonical-pending for this fixture tree.
