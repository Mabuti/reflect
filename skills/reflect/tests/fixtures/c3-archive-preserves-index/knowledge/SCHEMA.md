---
id: KB-SCHEMA
title: canonical entry schema (fixture copy)
type: convention
ver: 2026-01-01
conf: sourced
canonical: reflect/1
---

# Entry schema (fixture)

C3 fixture: a canonical-pending store with a HAND-WRITTEN INDEX.md (no generated marker) still in
place — `migrate --archive --yes` must preserve it (G) before regenerating, not just call
`indexer.write` directly.
