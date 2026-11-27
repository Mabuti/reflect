---
id: KB-SCHEMA
title: canonical entry schema (fixture copy)
type: convention
ver: 2026-01-01
conf: sourced
canonical: reflect/1
---

# Entry schema (fixture)

Fixture stand-in for B's "refuses with empty entries" case: entries/ is empty while
pre-canonical content still holds a real .md file, so `migrate --archive --yes` must refuse
(conversion isn't done yet) rather than archive originals nothing has been converted from.
