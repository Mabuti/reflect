---
id: KB-README
domain: how this knowledge base works
last_updated: 2026-01-01
style: caveman
---

# Knowledge base — contract

Everything durable about this project lives here, in files, checked in. This shelf is built in
the canonical shape the `reflect` skill's `/reflect` targets — `SCHEMA.md` carries the
`canonical: reflect/1` stamp, so a fresh `reflect.py detect` on this folder reads `canonical`
with nothing to migrate.

**Do not put this knowledge in global memory.** Global memory holds one pointer to this folder, so
it loads on demand instead of every session.

Door → `INDEX.md`. Full schema and entry contract → `SCHEMA.md`. Why the shelf is shaped this way
→ `TOKEN_ECONOMICS.md`.
