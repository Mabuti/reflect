---
id: KB-SCHEMA
title: canonical entry schema (fixture copy)
type: convention
ver: 2026-01-01
conf: sourced
canonical: reflect/1
---

# Entry schema (fixture)

Minimal fixture stand-in for the real SCHEMA.md `reflect.py scaffold` ships, under the legacy
`context/` shelf name (D). Only the frontmatter stamp `canonical: reflect/1` matters to
`detect` — this file's own body is never linted (only `entries/*.md` files are).
