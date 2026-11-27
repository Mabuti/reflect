# Shelf dialects — detection and conversion

> For the MIGRATE step and the migrate worker only. This documents three non-canonical knowledge
> dialects found in the wild on the current environment purely so a migrate worker can (a) recognize which
> one it's looking at and (b) convert it to canonical (`entry-schema.md`). None of this is
> adopted as canonical shape — canonical is `entry-schema.md` + the layout in `SKILL.md`/
> `canonical-shape.md`. If you are filing new entries into an already-canonical store, you don't
> need this file.

A workspace has exactly one knowledge shelf, never both a `knowledge/` and a `context/` tree. If
migration finds both, that is the "two shelves" failure mode (`failure-modes.md`) — stop and ask,
never auto-merge. `knowledge/` is the only CANONICAL shelf name — `context/` is still detected (so
a legacy store isn't invisible), but a store whose only shelf is `context/` reads
`canonical-pending` until `migrate --yes` renames it, and `scaffold` never creates `context/`.

---

## Dialect: SHELF (older scaffold layout)

### Shape

An older scaffold layout under `<shelf>/` commonly looks like this:

```
<shelf>/
  INDEX.md        door: live state + open items + a task-to-file routing table. Hand-maintained.
  README.md       the shelf's own contract (style, frontmatter rules)
  index.json       machine manifest: kb id, namespaces, cases, open_items count
  learnings/       one file per topic/namespace, numbered lessons inside, cited "NS-3"
  policy/          binding handling rules — every file carries `binding: true`
  entities/        people/systems/named things this workspace tracks
  runbooks/        step-by-step procedures, reusable across episodes
  cases/<slug>/    one folder per episode — README.md (narrative + decision) + evidence files
```

Frontmatter on every shelf file:
```yaml
---
id: KB-L-<TOPIC>          # KB-{INDEX|README|L|P|E|R|C}-<slug> — letter encodes which folder
domain: one line — what this file is for
last_updated: 2026-09-08
style: caveman
---
```
`binding: true` added on policy files. `status:` added on case files. Confidence field, when used,
is **`verified|reported|inferred`** — a different three-way enum from canonical's
`measured|sourced|inferred` (map `verified`→`measured`, `reported`→`sourced`, `inferred`→`inferred`
unchanged during conversion).

Numbered-lesson namespacing ("NS-3" style): lessons inside one `learnings/<namespace>.md` file are
numbered and cited by number (`PAGINATION-3`), append-only, never renumbered — a lesson id may be
quoted elsewhere (a message, a commit) so it can't be reused even after the lesson is superseded. A
new namespace file starts once a topic reaches ≥3 lessons and no existing file fits.

Budget guidance for this older layout, using the same approximate `ceil(len/4)` estimate:
- `CLAUDE.md` (the root door): up to 800 tokens, lean under 300 while the workspace is new.
- `<shelf>/INDEX.md` and any subject `<name>-INDEX.md`: up to 500 tokens each.
- A single `learnings/`/`policy/`/`entities/`/`runbooks/` file, or one `cases/<slug>/` file: 500–2,000
  tokens, files kept to ≤~250 lines by convention (split rather than grow).

### Detection signal

`knowledge/README.md` (or `context/README.md`) containing `KB-INDEX`, OR a `knowledge/learnings/`
(or `context/learnings/`) directory present. First match in `reflect.py detect`'s signal order.

### Conversion to canonical

1. Each numbered lesson inside a `learnings/<namespace>.md` file → **one canonical entry**
   (`entries/kb-<slug>.md`). `type` inferred from the lesson's content (most become `trap` or
   `convention`); `conf` mapped per the enum table above; `ver` = the lesson's `last_updated` if
   present, else the migration date with `conf: inferred`.
2. Every `policy/*` file → **one entry per binding rule**, `type: convention`, `binding: true`. This
   replaces the shelf dialect's `policy/` folder — canonical has no separate policy directory;
   binding-ness is a frontmatter flag on a convention entry.
3. Each `cases/<slug>/README.md` → its decision record becomes **one `type: decision` entry**; any
   narrative/evidence beyond the decision itself moves to `cases/<slug>.md` (a flat file under the
   canonical shelf's `cases/`, not a subfolder) and the decision entry's `EV:` points at it.
4. `entities/` and `runbooks/` files: mine on the same lesson-by-lesson basis if they contain
   discrete, reusable facts; otherwise archive them like "other" material (below) with one pointer
   entry rather than force a low-value conversion.
5. Originals (the whole `learnings/`, `policy/`, `entities/`, `runbooks/`, `cases/<slug>/README.md`
   files) move to `knowledge/_archive/pre-canonical-<date>/` once converted — via `migrate
   --archive`, a separate, later step (not this conversion ticket's job): `entries/` must already
   hold the converted facts, or `--archive` refuses. Nothing is ever deleted.
6. **A shelf with more than 200 lessons total stops migration and asks** rather than convert
   automatically — that volume is a token bill, not a mechanical move, and needs a human call on
   whether to convert all of it or archive-and-mine-on-demand instead.
7. A hand-written `INDEX.md` is archived AUTOMATICALLY by `migrate --yes` itself (not this
   conversion step, and not `--archive`) before the generated one replaces it — any heading
   containing "live state" is also carried into `HANDOFF.md`. `index.json` and `README.md`
   themselves are ordinary pre-canonical content: they move to `_archive/pre-canonical-<date>/`
   only later, via `migrate --archive`, once the new canonical `INDEX.md`/`_index/` exist
   (`reflect.py index`).

---

## Dialect: MEMORY (memory dialect)

### Shape

```
knowledge/
  MEMORY.md          the index: one link line per fact, newest-relevant-first
  <short-slug>.md    one fact per file, flat under knowledge/ (NOT under entries/)
```

`MEMORY.md` itself is prose instruction plus a running list of markdown links:
`[short title](slug.md)` — one-line summary of what it says. Fact files carry no fixed frontmatter
convention — no `type`, no `conf`, no `id` field distinct from the filename.

### Detection signal

`knowledge/MEMORY.md` present (checked after the entries- and shelf-dialect signals, since this
dialect's marker file is a leaf, not a directory).

### Conversion to canonical

1. Each `<short-slug>.md` fact file → **one canonical entry**. Because the source has no `type` or
   `conf` field, the migrate worker infers `type` from content (default to `environment` or
   `convention` when genuinely ambiguous — never leave it blank) and sets `conf: inferred` with
   `EV:` naming what would confirm it, since nothing in the source distinguishes a measured fact
   from a sourced one.
2. `MEMORY.md` itself → `knowledge/_archive/pre-canonical-<date>/` via `migrate --archive` once
   every fact file it indexed has been converted (or archived directly, for anything too thin to
   make a real entry — see "other" handling below). Leave it in place during conversion; `--archive`
   is the later, separate step that moves it.
3. No `learnings/`/`policy/`/`cases/` structure exists in this dialect to worry about — it is the
   simplest of the three, and the closest to a flat dump, which is exactly why it has no lint and
   no cap today.

---

## Dialect: ENTRIES (entries dialect — nearly canonical already)

### Shape

This is the dialect canonical was generalized FROM (see `entry-schema.md`), so conversion is close
to a no-op:

```
knowledge/
  entries/kb-<slug>.md         one fact per file, frontmatter id/title/type/ver/conf/tags/src[/status/supersedes]
  SCHEMA.md                     entry schema doc (no canonical stamp yet — that's what migration adds)
  TOKEN_ECONOMICS.md            already project-agnostic-shaped rules doc
  scripts/check-entries.py      lint script (predecessor to `reflect.py lint`)
  scripts/build-index.py        index generator (predecessor to `reflect.py index`)
  _staging/                     already gitignored
  sessions/NEXT-SESSION.md      the handoff file, under a different name/location than canonical's
                                 root-level HANDOFF.md
```

The one structural gap versus canonical: no `binding` field convention (this dialect predates the
shelf-derived binding-rule idea), no `_index/<type>.md` per-type split (its `INDEX.md` is one flat
generated file, which can exceed the 500-token door budget as an illustrative store grows, and no
`canonical: reflect/1` stamp on `SCHEMA.md`.

### Detection signal

`knowledge/entries/` directory present, OR `knowledge/scripts/check-entries.py` present. Checked
before the shelf and memory signals, since an entries-dialect store scores as `canonical` on some
of the same evidence a true canonical store does (both have `entries/kb-<slug>.md` files) — the
the distinguishing check is the absence from `SCHEMA.md` of either recognized canonical stamp:
`canonical: reflect/1` or the legacy `canonical: exe-reflect/1` (both are accepted).

### Conversion to canonical

1. **Keep every entry file as-is.** No content rewrite — this is the "structural only" migration
   the canonical design calls out for entries dialects. Add any frontmatter field the entry is
   missing (most commonly `binding` where it should apply, per convention-type entries that read
   as rules) with a `conf: inferred` bump and a one-line note in the migration report, not a silent
   edit — a human should be able to see exactly which fields were added and why.
2. Stamp `SCHEMA.md`'s frontmatter with `canonical: reflect/1` (adding a frontmatter block if
   `SCHEMA.md` doesn't have one yet).
3. Regenerate the index as `INDEX.md` (≤500 tokens) + `_index/<type>.md` (no budget) instead of one
   flat generated file — this is the fix for the door-budget breach that motivated canonicalizing
   in the first place.
4. Merge whatever session-handoff file this project uses (`sessions/NEXT-SESSION.md`, or any
   `HANDOFF-<date>.md` / `STATUS_LOG.md` / `SESSION-MEMORY.md` siblings found) into the ONE root
   `HANDOFF.md`, newest-first, each source block dated; move the sources to `_archive/`. Only a
   sibling whose text carries a heading about current state, next action, open decisions, where
   work was left, left off, or held in reserve counts as handoff-shaped — an ordinary project
   document that merely matches one of those filenames (e.g. `HANDOFF-TO-DEVS.md`) is never merged.
   A
   `sessions/` directory that holds case-shaped material (long narrative write-ups, not a running
   handoff) is left in place and pointed to, rather than folded in — it isn't handoff-shaped.
5. `check-entries.py` / `build-index.py` themselves are left alone (read-only precedent) — the
   installed skill's `scripts/reflect.py` takes over `lint`/`index` going forward; the old scripts
   aren't deleted, just no longer the enforcement path.
