---
id: kb-a
title: fixture entry
type: environment
ver: 2026-01-01
conf: measured
---

FACT: C8 fixture — a legacy context/ store. `reflect.py scaffold` must never write into it.
WHY: D says the canonical shelf name is knowledge/ only; scaffold writing context/INDEX.md
contradicts that.
DO: Keep this file short and schema-valid.
EV: tests/run.py asserts scaffold refuses and routes to `migrate --yes`.
