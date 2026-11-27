---
id: kb-a
title: fixture entry
type: environment
ver: 2026-01-01
conf: measured
---

FACT: C7 fixture — a context/ entries-dialect store coexists with a `knowledge` FILE (not a
directory) at the target root.
WHY: migrate --yes must refuse this (two-shelves-style), not crash with NotADirectoryError.
DO: Keep this file short and schema-valid.
EV: tests/run.py asserts migrate --yes refuses and writes nothing.
