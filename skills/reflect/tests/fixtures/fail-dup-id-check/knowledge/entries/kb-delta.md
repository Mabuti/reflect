---
id: kb-shared
title: delta fact sharing gamma's id
type: environment
ver: 2026-01-04
conf: measured
---

FACT: delta fact body, deliberately reusing kb-gamma's id in frontmatter.
WHY: exercising indexer's own dup-id check via `index --check`, independent of lint.
DO: nothing special.
EV: synthetic fixture, tests/run.py must-fail dup-id-check.
