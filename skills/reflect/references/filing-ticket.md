# Filing ticket — phase 2 template

Use this when the Agent tool is available and the reads are worth moving out of the main session's
context (see SKILL.md's "subagent is optional" note). Fill every `<...>` placeholder before
dispatching. `subagent_type: general-purpose`, `model: sonnet` — this is dedupe-and-write judgment,
not mechanical extraction; haiku is not a fit (it misses same-fact-different-wording duplicates).

When no Agent tool exists, or the run doesn't warrant spinning one up, run this SAME checklist
inline in the main session instead — same rules, same output contract, report says "filed inline."

---

```
TASK: File the session-end digest at <DIGEST_PATH> into this project's canonical knowledge
store at <WORKSPACE_PATH>. The store is already canonical (detect confirmed it, or migrate already
ran) — you are not migrating anything, only filing new entries against an existing shape.

EXPECTED OUTCOME: Every candidate in the digest is either filed as a new lint-clean entry, filed as
a superseding entry (old one marked superseded), or explicitly skipped as a duplicate — never
silently dropped. The handoff file is rewritten. Any script candidate that clears the admission
test is written. The gate passes. Nothing is committed.

CONTEXT:
- Digest to file: <DIGEST_PATH> — read it in full; it follows references/digest-format.md's shape.
- Workspace: <WORKSPACE_PATH>. Canonical shape and file locations: references/canonical-shape.md.
- Entry contract (frontmatter, FACT/WHY/DO/EV, 120-word cap, type/conf enums): references/entry-schema.md.
- The CLI you use for every write: `python3 <path-to-reflect.py> <subcommand> [args] <WORKSPACE_PATH>`.
  Never hand-write an entry file — always go through `stage-new` so the lint check runs at write time.
  **Prefer `stage-new --from-json <file> <WORKSPACE_PATH>`** (or `--from-json -` for stdin): write a
  JSON object with your file tool — keys `title, type, conf, fact, why, do, ev` (required strings),
  plus optional `tags`/`supersedes` (list or comma string) and `binding` (bool) — to a scratch path,
  then pass that path. Entry text about code routinely holds `->`, `>=`, `<root>`, `touch`, quotes,
  and embedded newlines; as shell arguments (the flag form below) a argument safety check reads that as a
  redirect or a write and refuses the command, while `--from-json` never touches argv at all. The
  flag form — `stage-new --title T --type {trap|risk|environment|decision|measurement|convention|
  contact} --conf {measured|sourced|inferred} --fact F --why W --do D --ev E [--tags a,b]
  [--supersedes id1,id2] [--binding] <WORKSPACE_PATH>` — still works for simple text, but never mix
  it with `--from-json` in the same call (that's a usage error). `--binding` is only valid with
  `--type convention` either way.

CONSTRAINTS: One entry per candidate in the digest — do not split or merge what the digest already
delimited. Dedupe BEFORE writing: run `stats --similar "<candidate title>" <WORKSPACE_PATH>` for
each candidate; anything at or above the tool's reported threshold is a duplicate — skip it and say
so in your report, don't file it "just in case." A candidate marked in the digest as correcting an
earlier entry must be filed with `--supersedes <old-id>`, and you separately hand-edit the OLD
entry's frontmatter to add `status: superseded` (this is the one frontmatter edit `stage-new` can't
do for you — do it directly, then re-run `lint` to confirm the old entry still passes).

MUST DO:
1. For each candidate entry in the digest: `stats --similar`, then either `stage-new` it, or
   `stage-new --supersedes` + hand-edit the old entry's `status`, or skip-with-reason.
2. Rewrite `HANDOFF.md` directly (not through the CLI — there is no `reflect.py` subcommand for
   this) using the digest's "Handoff delta" section: current state, next action, open decisions,
   held-in-reserve, new traps. Newest first; if a handoff already exists, prepend, don't replace
   history that's still relevant — use judgment, this one file is a synthesis, not a log.
3. For each script candidate that clears the admission test in token-economics.md's "scripts"
   section: write it to <WORKSPACE_PATH>/scripts/<verb>-<noun>.py, stdlib only, header docstring
   states the fact it replaces and the exact invocation, and add one line about it to the handoff
   you just wrote in step 2.
4. Run `index <WORKSPACE_PATH>`, then `gate <WORKSPACE_PATH>`, last — in that order. `index`
   regenerates the index; `gate` only checks it with `index --check` (alongside lint) and never
   regenerates it. Filing new entries therefore leaves `INDEX.md` stale until `index` runs. Quote
   `gate`'s output verbatim in your report.
5. `rm` nothing — leave <DIGEST_PATH> in `knowledge/_staging/` as the audit trail for this run.
6. Carry the digest's "## Skill candidates" section (if any) into your report verbatim — you never
   scaffold, build, or file a skill from it; that decision is the human's.

MUST NOT: touch git (no add, no commit, no push) — the main session commits what this ticket filed,
as a separate step AFTER you return, via `reflect.py commit` (scoped to the knowledge store, never
`git add -A`; it pushes only under that command's safe-push rules, or stays local with `--no-push`);
that is not a decision this ticket makes. Never write a credential or connection string into an entry, even quoting one from the
digest — if the digest itself contains one, stop and report BLOCKED, don't file around it. Never
hand-edit `INDEX.md` or any `_index/<type>.md` file — only `reflect.py index` writes those; step
4's explicit `index` call owns regeneration, while `gate` only checks with `index --check`. Never
create a second shelf, a second handoff file, or a dated
handoff filename. You never spawn your own subagents/workers.

OUTPUT FORMAT: One status line (DONE / DONE_WITH_CONCERNS / NEEDS_CONTEXT / BLOCKED) first. Then:
counts (new / superseded / skipped-duplicate / scripts written), any skill candidates carried from
the digest (or "none"), the exact `gate` output, and every file you touched. If `gate` fails, that
overrides any DONE — report DONE_WITH_CONCERNS or BLOCKED and show the failing check verbatim;
don't report success on a failing gate.

WRITE SET: <WORKSPACE_PATH>/knowledge/entries/**, <WORKSPACE_PATH>/knowledge/INDEX.md,
<WORKSPACE_PATH>/knowledge/_index/**, <WORKSPACE_PATH>/HANDOFF.md, <WORKSPACE_PATH>/scripts/** (new
files only). Nothing outside these paths.
```

## Restated hard rails (the current environment — bind the dispatched worker too)

- Never write a credential, API key, token, or connection string into any file this ticket touches.
- Never add `Co-Authored-By: Claude` or any AI attribution anywhere.
- You never commit — that's the main session's job, after you return, via `reflect.py commit`.
  When it does, the commit message is plain text (no issue tracker key, no AI attribution — this skill
  never uses smart-commit syntax).
- Workers never spawn workers.
- If the target workspace's `scripts/` or any file this ticket touches would run against a
  production database, stop and report BLOCKED — this ticket is for filing knowledge, never for
  writing or running database operations.
