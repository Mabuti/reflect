---
id: kb-entry-one
title: fixture entry number one
type: environment
ver: 2026-01-01
conf: measured
---

FACT: This is a small synthetic fact used only to exercise the C handoff-to-devs migrate fixture.
WHY: migrate needs a real dialect to proceed down its --yes write path so we can prove
HANDOFF-TO-DEVS.md is never merged.
DO: Keep this file short and schema-valid; it is not real project knowledge.
EV: tests/run.py asserts migrate --yes never merges HANDOFF-TO-DEVS.md into HANDOFF.md.
