---
id: kb-one-fact
title: fixture store is canonical by construction
type: environment
ver: 2026-01-01
conf: measured
---

FACT: This is a small synthetic fact used only to exercise the E sweep fixture's proj-a child.
WHY: proj-a must detect canonical so the sweep row shows entries=1 pending=0.
DO: Keep this file short and schema-valid; it is not real project knowledge.
EV: tests/run.py asserts detect --sweep on this fixture lists proj-a as canonical.
