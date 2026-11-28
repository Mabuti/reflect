# Migrate ticket — phase-2 step-2 template (content conversion)

`reflect.py migrate` does the deterministic parts of restructuring an existing store (structure,
index, handoff merge, gate) but deliberately does NOT convert content — turning a shelf lesson, a
memory fact, or an entries-dialect frontmatter gap into a canonical entry is a judgment call, not a
mechanical transform. That's this ticket. It runs AFTER `migrate <path>` (no `--yes`) has printed
its preflight and a human has confirmed, and AFTER `migrate <path> --yes` has built the empty
canonical structure — this ticket only WRITES ENTRIES into the `entries/` directory that already
exists; it never edits structure or handoff, and it touches the index only by running the tool's
own `index` command at the end (then `gate` checks it).

`subagent_type: general-purpose`, `model: sonnet`. Fill every `<...>` placeholder.

`migrate --yes` itself now prints an explicit "STRUCTURAL migration only" line (with a file/path
count) whenever it finishes on a shelf/memory/other-dialect source and this step is still pending —
that line is where the `<SOURCE_DESCRIPTION>` count below should come from.

---

```
TASK: Convert the content this migration left for step 2 — <SOURCE_DESCRIPTION, e.g. "43 files
under knowledge/entries/ that need frontmatter gaps filled" | "17 numbered lessons under
knowledge/learnings/ and 3 files under knowledge/policy/" | "1 knowledge/MEMORY.md with 12 facts">
— at <WORKSPACE_PATH> into canonical entries. `migrate --yes` already ran; the canonical skeleton
(entries/, cases/, _index/, INDEX.md, SCHEMA.md, TOKEN_ECONOMICS.md) exists. The ORIGINAL source
material is STILL IN PLACE in the shelf (`learnings/`, `policy/`, `MEMORY.md`, loose `.md` files,
...) for every dialect, including shelf/memory/other — `migrate --yes` is structural only and never
moves pre-canonical content on its own; `detect` reports such a store `canonical-pending` until it
is. Archiving the originals is a SEPARATE, LATER step (`migrate --archive`, after this ticket's
conversion is done and `entries/` holds the converted facts) — never assume they have already been
moved, and never run `--archive` yourself as part of this ticket.

EXPECTED OUTCOME: Every convertible source item becomes exactly one canonical entry (or is left
alone with a stated reason — a source item is allowed to produce ZERO entries if it doesn't clear
the candidate test below, but you must say which items those were and why). `gate` passes when
you're done.

CONTEXT:
- Per-dialect conversion mapping (read the section matching <SOURCE_DIALECT>): references/shelf-rules.md.
- Entry contract: references/entry-schema.md.
- Canonical shape / file locations: references/canonical-shape.md.
- Write every entry through `python3 <path-to-reflect.py> stage-new ... <WORKSPACE_PATH>` — never
  hand-write a file in `entries/` directly, so the lint check runs at write time. See
  filing-ticket.md's CONTEXT section for the exact flag list; same tool, same flags, here.

CANDIDATE TEST (a source item converts only if ALL hold — same bar as fresh filing, this is not a
bulk-import exemption):
  - It states one fact (or clearly wants to be split into more than one — split it, don't force it).
  - It's not already redundant with something else you've filed this run (`stats --similar` before
    each `stage-new`, same as the filing ticket).
  - You can assign FACT/WHY/DO/EV from what the source actually says — if EV would be fabricated
    (the source gives no evidence, no date, no citation), file it anyway but with `conf: inferred`
    and DO must name what would confirm it. Never invent an EV to satisfy the schema.

MUST DO:
1. Enumerate every source item (list them in your report before converting anything, so a human can
   sanity-check the count against migrate's preflight number).
2. Per dialect:
   - **entries** (source already IS `entries/*.md`, in place, not archived): these files are NOT
     re-created via `stage-new` — they're edited in place. Three kinds of gap, all in scope: (a)
     missing frontmatter fields the canonical schema requires (check against entry-schema.md's
     field list) — add with `conf: inferred` if you can't otherwise justify the value; (b) a `type`
     value outside the canonical seven (`trap|risk|environment|decision|measurement|convention|
     contact`) — a pre-canonical store may have grown its own ad-hoc types (e.g. `policy-pointer`,
     `defect`); retype to the closest canonical fit, note the remap in your report; (c) an entry
     over the 120-prose-word cap — trim to the load-bearing sentence(s), or split into two entries
     if it's genuinely two facts. Run `lint` after each batch of edits, not just at the end — a
     mid-run failure is cheaper to fix than a pile of them at step 3. Mark every inferred addition
     or remap in your report, not in the file (the file's own `conf` field already carries the
     inferred signal).
   - **shelf**: each numbered lesson still under `knowledge/learnings/` → one `stage-new` call,
     `type` picked from the lesson's own content (not defaulted to one type for all of them). Each
     file still under `knowledge/policy/` → `stage-new --type convention --binding`. Each
     `knowledge/cases/<slug>/README.md` decision → `stage-new --type decision`; if it also carries a
     narrative worth keeping, write that narrative to `knowledge/cases/<slug>.md` directly (not
     through stage-new — cases/ isn't lint-checked) and cite it in the entry's EV. **Do not move or
     delete the originals yourself** — leave `learnings/`, `policy/`, `cases/<slug>/` in place;
     `migrate --archive` (a later, separate step, not this ticket) is what moves them, and it
     refuses to run at all while `entries/` is still empty.
   - **memory**: each fact still in `knowledge/MEMORY.md` → one `stage-new` call, `type` picked
     from content, `conf: measured` unless the original gives you reason to doubt it. Leave
     `MEMORY.md` itself in place — same reason as above.
   - **other**: do NOT touch loose `.md` content from this dialect unless the ticket explicitly
     names specific files to mine (a full "other" mine is opt-in `--mine`, scoped separately — if
     this ticket doesn't name specific files, skip this step entirely and say so).
3. Prefer `stage-new --from-json <file>` over the flag form for every entry: write the JSON object
   with your file tool to a scratch path first, then call `stage-new --from-json <path>
   <WORKSPACE_PATH>`. Source text about code routinely holds `->`, `>=`, `<root>`, `touch`, quotes,
   and embedded newlines — passed as shell arguments, a argument safety check reads that as a redirect or a
   write and refuses the command; `--from-json` never touches a shell argv at all.
4. Run `index <WORKSPACE_PATH>` to regenerate the index, then run `gate <WORKSPACE_PATH>` last;
   `gate` only checks with `index --check` (and lint) and does not regenerate. Quote `gate`'s output
   verbatim.

MUST NOT: edit `knowledge/INDEX.md`, `knowledge/_index/**`, or `HANDOFF.md` by hand — only the
`index` command in step 4 writes the index, and `gate` only checks it with `index --check`. Never move,
archive, or delete the pre-canonical originals yourself — they are still in place (not archived),
and moving them is `migrate --archive`'s job, a separate later step outside this ticket's write set.
Never fabricate an
EV. Never write a credential into an entry even when quoting one from the source material — if a
source file itself contains one, stop, report BLOCKED, name the file, don't convert around it.
Never create entries for source items that don't clear the candidate test just to "use up" the
count. You never spawn your own subagents/workers.

OUTPUT FORMAT: One status line first. Then: source-item count vs. entries-created count (they will
usually NOT match — explain every gap), the `gate` output verbatim, and a short list of anything you
declined to convert and why. A failing gate overrides DONE.

WRITE SET: <WORKSPACE_PATH>/knowledge/entries/** (new files, plus in-place edits for the entries
dialect only), <WORKSPACE_PATH>/knowledge/cases/** (new files only), and
<WORKSPACE_PATH>/knowledge/INDEX.md + <WORKSPACE_PATH>/knowledge/_index/** as written by the
`index` command in step 4 only. Nothing else.
```

## Restated hard rails (the current environment — bind the dispatched worker too)

- Never write a credential, API key, token, or connection string into any file this ticket touches.
- Never add `Co-Authored-By: Claude` or any AI attribution anywhere.
- You never commit — if auto-commit is in effect for the overall `/reflect` run, the main session
  commits what was filed afterward, via `reflect.py commit` (plain messages, no issue tracker key, no AI
  attribution). Not this ticket's job either way.
- Workers never spawn workers.
- If any source material or resulting entry would touch a production database, stop and report
  BLOCKED — this ticket converts knowledge text, never database operations.
