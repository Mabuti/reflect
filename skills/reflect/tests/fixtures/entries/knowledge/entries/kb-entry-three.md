---
id: kb-entry-three
title: fixture entry number three
type: decision
ver: 2026-01-03
conf: inferred
---

FACT: A third synthetic entry, marked inferred, to exercise the inferred-must-confirm rule.
WHY: `conf: inferred` requires the body to say what would confirm the fact.
DO: Confirm this by running `reflect.py lint` against the fixture and reading its output.
EV: tests/run.py asserts `detect` prints `entries` for this fixture tree.
