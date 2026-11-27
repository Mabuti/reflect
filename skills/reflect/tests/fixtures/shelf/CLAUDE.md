# CLAUDE.md (fixture)

A project's own instructions file, with no knowledge-store pointer yet — used to exercise F
(migrate --yes actually adds the pointer line, idempotently, with a diff printed) on a store that
stays canonical-pending across repeated migrate --yes runs (A), so the pointer-add path itself
gets exercised more than once.
