---
name: reflect
description: End a session by filing what future sessions need into this project's knowledge store. Invoked explicitly on /reflect only — this skill writes files and never self-triggers on a natural-language ask.
disable-model-invocation: true
argument-hint: "[focus] [--no-auto-commit] [--no-push]"
---

# reflect

Ends a session by filing what the *next* session needs — facts, decisions, rules, handoff, a
re-derivation-killing script — into this project's own knowledge store. One canonical shape
(`references/canonical-shape.md`); a non-canonical store gets migrated to it first, once, behind
one confirm. Never a dump: dedupe first, cap per entry, supersede instead of overwrite, lint before
it's called done. Auto-commits what this run filed, scoped to the knowledge store, and pushes that
commit when the safe-push checks pass. `--no-auto-commit` turns off the commit and therefore the
push; `--no-push` keeps the commit and skips only the push.

## Hard rails — read before doing anything

- **Never read the raw session transcript.** It's undocumented format, huge, and not what this
  skill files. The main session already has the conversation in context — that's what phase 1
  distils from. A subagent invoked for phase 2 was never meant to see the conversation either
  (see "subagent is optional" below).
- **Commit ONLY what this run changed, inside the knowledge store, by explicit path, via
  `reflect.py commit` only.** Never `git add -A`, never `git commit -a`, never force-push, never
  `--force`, `--force-with-lease`, `--all`, or `--tags`, and never pull, rebase, or merge
  automatically. A successful auto-commit pushes by default with the new commit's immutable SHA:
  `git push --no-follow-tags <remote> <sha>:refs/heads/<target-branch>` (or
  `git push --no-follow-tags -u origin <sha>:refs/heads/<branch>` for a branch with no upstream);
  `--no-push` disables that push. Detached HEAD, no usable remote, or prior local commits besides this run's commit
  produce a safe push skip. A rejected/auth/network push leaves the commit in place and reports
  the failure. Never commit a path that was already dirty before the run started (`reflect.py
  begin`'s snapshot is what tells `commit` apart "ours" from "pre-existing"). In scope: the shelf
  (`knowledge/` or `context/`, any depth, never `_staging/`), `HANDOFF.md`, `CLAUDE.md`,
  `.gitignore`, and newly added scripts under the workspace's `scripts/` dir — tracked script
  modifications are reported and left uncommitted — plus the deletion side of a migrate merge (a
  removed `HANDOFF-*.md` / `NEXT-SESSION.md` / `STATUS_LOG.md` / `SESSION-MEMORY.md`, including
  `sessions/NEXT-SESSION.md`). Nothing else, ever. A path that was already dirty before this run
  AND got relocated BY this run (migrate
  renaming `context/` to `knowledge/`, or the handoff merge archiving a root handoff file under
  `_archive/`) is caught by content hash, not just path, and also refuses the whole commit — a
  pure path-keyed diff would otherwise miss it, since the new path was never dirty at baseline.
`--no-auto-commit` (alias `--no-commit`) suppresses only COMMIT for this invocation; BEGIN still
records the baseline/run id for a later yes — see "Auto-commit" below. The filing worker itself still never touches git; the main
  session runs `commit` after the worker returns. If the target is the shared primary checkout,
  the commit lands on whatever branch is checked out there — that's intended, knowledge files are
  documents, not code.
- **Never write a credential, API key, token, or connection string** into any entry, digest, or
  script — `lint`'s credential scan catches most of this, but don't rely on it as the only check.
- **Never hand-edit `knowledge/INDEX.md` or any `knowledge/_index/<type>.md` file** — only
  `reflect.py index` writes those.
- **Never create a second shelf** (`knowledge/` AND `context/` both existing) **or a second handoff
  file** (`HANDOFF.md` plus a `HANDOFF-<date>.md`, `NEXT-SESSION.md`, `STATUS_LOG.md`, or
  `SESSION-MEMORY.md`) — `migrate` refuses hard on the first, `lint` fails on the second.
- **Chat is not the deliverable.** File what is TRUE and where work was LEFT — not what was said,
  not an instruction about tone or a person, not a readability score. session index already keeps the
  log; this is the store, and the two are not the same thing.
- **This store is project-technical, not personal.** User preferences, tone corrections, and "what
  to remember about me" belong in the assistant's own cross-project memory system, not here —
  `knowledge/` is what's true about THIS project (traps, risks, decisions, environment), scoped to
  whoever works in it next, not to who's asking. Don't file a user-preference fact into
  `knowledge/entries/` even if it feels durable; it's durable in the wrong store.

## Subagent is optional, not required

Phase 2 (FILE, below) runs in a worker when the Agent tool is available, because the reads
(existing entries, the index) are cheaper in a context that gets thrown away. When no Agent tool
exists (claude.ai, desktop, a Codex-only session), do phase 2 inline in the main session instead —
same rules, same output contract, label the report "filed inline." Either way phase 1 always runs
in the main session, because a forked subagent never sees the conversation it would be reflecting on.

## Route

Every step below runs `python3 <SKILL_ROOT>/scripts/reflect.py <subcommand> [TARGET_PATH]`, where
`SKILL_ROOT` is the directory containing this `SKILL.md`. Run commands from the target project root
when `TARGET_PATH` is omitted; the script path belongs to the installed skill, not to the target
project's `scripts/` directory. The command blocks use `scripts/reflect.py` as shorthand for that
skill path. Pass `TARGET_PATH` explicitly when the user named a different project folder.

**First, check `$ARGUMENTS` for `--no-auto-commit` (alias `--no-commit`) and `--no-push`.** Strip
those tokens before using whatever remains as the distil focus. BEGIN always runs, including with
`--no-auto-commit`, so the later session can safely commit this run by its captured run id. The
flag suppresses only COMMIT for this invocation; REPORT ends with `commit? (run id <runid>)`, and
on a yes the session runs `commit --run <runid> [--no-push]`. If BEGIN reports no git repo or a
git-state WARNING, there is no baseline and no run id, so auto-commit is unavailable for this run;
REPORT shows `git status --short` of the store and says `commit by hand if wanted` — it does not
ask `commit? (run id <runid>)`. With
auto-commit enabled, `--no-push` is passed to COMMIT and suppresses only the push. If neither
opt-out is present, auto-commit runs by default: BEGIN before anything else, COMMIT after FILE's
gate passes, then a safe push attempt. Whatever is left of `$ARGUMENTS` after stripping the flags
narrows what phase 1 looks for, e.g. "only the migration stuff" — it never loosens the rules in
phase 2 or 3.

### BEGIN (always, including with `--no-auto-commit`)

```
# From the target project root; `scripts/reflect.py` means `$SKILL_ROOT/scripts/reflect.py`.
python3 scripts/reflect.py begin [TARGET_PATH]
```

Run this FIRST, before DETECT — it snapshots every path that's ALREADY dirty or untracked in
`TARGET_PATH`'s git repo (if it's in one at all) so COMMIT, later, can tell "this run's changes"
apart from a session's own pre-existing uncommitted edits. It also records the current `HEAD`,
resolved repo root, and target, and removes only listed baseline JSON files older than seven days.
Outside a git repo, or if git isn't
available, it prints that auto-commit is unavailable because there is no baseline/run id and exits
0 — the rest of the route continues without COMMIT. If git IS available and `TARGET_PATH` genuinely
looks like a work tree but a
git call still fails (a timeout, a permissions error, a corrupt repo) — a real problem, not "no
repo" — it exits 1 with a `WARNING:` line instead. There is no baseline and no run id, so
auto-commit is unavailable for this run; skip COMMIT, and REPORT shows `git status --short` of the
store and says `commit by hand if wanted` — it does not ask `commit? (run id <runid>)`. Otherwise it
prints `run: <runid>` on its own
line — **capture that runid**, COMMIT needs it verbatim.

### 0. DETECT

```
python3 scripts/reflect.py detect [TARGET_PATH]
```

Prints one of `canonical | canonical-pending | entries | shelf | memory | other | bare`, plus the
evidence lines that led to it. **Show these evidence lines to the user before doing anything else**
— a wrong detection files knowledge in the wrong place and other tools that read the store never see it.

- **canonical** → skip to step 1.
- **canonical-pending** → the store is structurally canonical but either (a) pre-canonical content
  from a prior migration's dialect is still sitting in the shelf (`learnings/`, `policy/`,
  `MEMORY.md`, loose `.md` files, ...) with content conversion not finished, or (b) the shelf is
  still named `context/` (the canonical name is `knowledge/` only). `lint`/`gate` still pass — this
  is a WARN, not a FAIL — but don't file yet: finish content conversion per the evidence lines'
  "next" hint, then run `python3 scripts/reflect.py migrate --yes [TARGET_PATH]` again if the shelf
  is named `context/` (renames it), and `python3 scripts/reflect.py migrate --archive --yes
  [TARGET_PATH]` once entries/ holds the converted content, to move the old originals out of the
  way. Re-run `detect` after either step; only proceed to step 1 once it reports `canonical`.
- **bare** → run `python3 scripts/reflect.py scaffold [TARGET_PATH]` (idempotent, no confirm needed
  beyond "this folder?" since there's nothing to lose), then go to step 1.
- **entries / shelf / memory / other** → go to MIGRATE below. Do not file anything into a
  non-canonical store — migrate first.

`python3 scripts/reflect.py detect --sweep <DIR>` reports every immediate child project of `DIR` in
one pass (one row: result, entry count, pending-pre-canonical-file count), plus any store nested a
few directories below a child that isn't that child's own top-level shelf — the sweep a lead runs
before triaging a whole machine's worth of projects. `--json` for a machine-readable list. `DIR`
itself is a container and is never reported as a row.

### MIGRATE (only when detect ≠ canonical and ≠ bare)

```
python3 scripts/reflect.py migrate [TARGET_PATH]
```

Without `--yes` this only prints — the detected dialect, file-fate counts, root handoff files that
will merge, and git state for the shelf specifically. **Show this preflight to the user and get an
explicit yes before re-running with `--yes`.** Refuses outright (prints why, writes nothing) if it
finds two shelves, a dirty git shelf, or more than 200 shelf-dialect lesson files — those need a
human decision, not this skill guessing. If it says "already canonical," the migrate step is a
no-op; proceed.

```
python3 scripts/reflect.py migrate --yes [TARGET_PATH]
```

Builds the canonical skeleton, merges any stray handoff files into one `HANDOFF.md`, regenerates the
index, ADDS the one `CLAUDE.md` pointer line when `CLAUDE.md` exists and doesn't already carry it
(prints a diff; on a host that refuses the write, prints the line for a human instead), renames a
legacy `context/` shelf to `knowledge/`, preserves a hand-written `INDEX.md` (archives it, carries
any "live state" section into `HANDOFF.md`) before replacing it with the generated one, and runs
`gate`. This does the STRUCTURAL work only — it does not convert shelf lessons, memory facts, or
fill entries-dialect frontmatter gaps into entries. For that, dispatch (or run inline)
[references/migrate-ticket.md](references/migrate-ticket.md) against whatever `migrate`'s preflight
counted. Re-run `python3 scripts/reflect.py gate [TARGET_PATH]` after and confirm it passes before
moving on.

Once content conversion is done (entries/ holds the converted facts) and `detect` reports
`canonical` or `canonical-pending`, run

```
python3 scripts/reflect.py migrate --archive [TARGET_PATH]
python3 scripts/reflect.py migrate --archive --yes [TARGET_PATH]
```

to move the converted originals (`learnings/`, `policy/`, `MEMORY.md`, loose `.md` files, ...) into
`<shelf>/_archive/pre-canonical-<date>/`, preserving their relative paths — nothing is ever deleted.
The first form (no `--yes`) prints the move plan and a reference scan of the rest of the project for
each path about to move; **show that scan to the user**. If it finds any reference (the project's
own `CLAUDE.md`, `HANDOFF.md`, a runbook, code), `--yes` refuses until those are rewritten or the
person passes `--accept-refs` after reviewing. It also refuses outright if `entries/` is still empty
while pre-canonical content holds a `.md` file — that means content conversion (above) isn't done
yet. `entries/*.md` files whose `EV:` line cited a moved path are repointed automatically.

### 1. DISTIL (main session — this is the only step that needs the conversation)

Run [references/canonical-prompt.md](references/canonical-prompt.md) verbatim against this session,
scoped by `$ARGUMENTS` if given. Write the result to
`[TARGET_PATH]/knowledge/_staging/reflect-<YYYY-MM-DD>-<hhmm>.md` in the shape
[references/digest-format.md](references/digest-format.md) specifies: ≤25 candidate entries, a
handoff delta, and any script candidates that clear the admission test in
[references/token-economics.md](references/token-economics.md). This file is gitignored — it's the
audit trail for this run, not a deliverable.

### 2. FILE

With the Agent tool: dispatch [references/filing-ticket.md](references/filing-ticket.md), filled in
with the digest path and target path, `subagent_type: general-purpose`, `model: sonnet`. Without it:
run the same ticket's checklist inline.

Either way the worker/you: dedupes each candidate against the store (`stats --similar`) before
writing, files via `stage-new` (never hand-writing an entry file — that's how the lint check runs at
write time), marks superseded entries, rewrites `HANDOFF.md`, writes any qualifying script, then
runs `index` (new entries leave `INDEX.md` stale; `gate` checks it but never regenerates it) followed
by `gate`, and reports the gate output verbatim.

**Prefer `stage-new --from-json <file>` over the flag form.** Entry text about code routinely holds
`->`, `>=`, `<root>`, `touch`, quotes, and embedded newlines — passed as shell arguments, the host
argument safety check reads that as a redirect or a write and refuses the command. Write the
JSON object (`title, type, conf, fact, why, do, ev`, plus optional `tags`, `supersedes`, `binding`)
with the file tool to a scratch path, then run `stage-new --from-json <path> [TARGET_PATH]` (or
`--from-json -` to pipe it via stdin). Same validation, same lint-at-write, as the flag form —
never both at once (that's a usage error).

### COMMIT (skip only when `--no-auto-commit`, or if BEGIN printed the not-a-git-repo message or the git-error WARNING)

```
python3 scripts/reflect.py commit --run <runid> [TARGET_PATH] [--no-push]
```

Run this ONLY after step 2's `gate` has already passed — `commit` re-runs `gate` itself and
refuses to commit anything if it fails, but FILE's own report should already show a clean gate
before this is even attempted. `commit` stages and commits, in one call, exactly the paths this
run actually changed that fall inside the knowledge store's scope (the shelf except `_staging/`,
`HANDOFF.md`, `CLAUDE.md`, `.gitignore`, newly added `scripts/` paths, plus any root or known
alternate handoff sibling a migrate merge deleted) — never anything else, never by `git add -A`,
never `-a`, and every path is matched to git LITERALLY (`--literal-pathspecs`), never as a glob,
so a filename that happens to contain `*`/`?`/`[` is never misread as a pattern that could also
match something unrelated. Before `git add`, every non-deleted path in that list — including
non-text files — is scanned for credential-shaped strings. The scanner always checks a UTF-8
replacement view, and when NULs are present it also checks both UTF-16 views and a NUL-stripped
UTF-8 view; the views are all checked because choosing one decode can hide a secret in another.
Binary files are scanned in every view; they usually produce no hit, but short credential-shaped
byte runs (for example, `pwd=` followed by four ordinary bytes) can appear by chance and cause the
commit to be refused, with the path and line named; the human then commits by hand after review.
The whole file is scanned up to a hard 64 MiB cap;
larger files refuse with nothing committed; commit by hand after review. A hit prints the path,
line, and non-UTF-8 view name without printing the value, stages nothing, exits 1, and keeps the
baseline for retry.
`HANDOFF.md` and `CLAUDE.md` are also scanned by `lint`/`gate`. BEGIN/COMMIT refuse a moved `HEAD` or a baseline recorded for another
repo/target. A path that was already dirty *before* this run (per BEGIN's snapshot) is left out and
listed under "left uncommitted"; tracked script modifications made during the run are listed as
"modified during run, not created by it". A path that was dirty before AND changed again during
this run — OR pre-existing dirty content that this run itself MOVED to a new path (migrate's shelf
rename, a handoff archive) — refuses the WHOLE commit (nothing staged, nothing committed) so a
human reviews it instead. If `git commit` itself fails (a rejecting hook, a missing identity),
whatever this call staged is unstaged again before it reports FAIL, and the baseline snapshot is
kept so a retry can still work. A successful commit or a no-op commit consumes its baseline.
On success it prints the new commit's sha and file list, then attempts a safe push unless `--no-push`
was given. With an upstream it reads that branch's configured remote and merge branch. When
`branch.<name>.remote` is `.` (the upstream is a local branch), it skips the push with `push
skipped: upstream is a local branch`, exits 0, and pushes nothing. Otherwise, it runs
`git push --no-follow-tags <remote> <sha>:refs/heads/<target-branch>`; without one it uses
`git push --no-follow-tags -u origin <sha>:refs/heads/<branch>` only when `origin` exists and the
branch has no prior local commits besides this run's commit. After git reports success, it verifies
that the destination ref contains exactly `<sha>` before printing `pushed to <remote> <target-branch>`.
It never force-pushes, pushes all branches or tags, or pulls/rebases/merges. Detached HEAD, no
remote, and the prior-history safety gate print `push skipped: <reason>` and exit 0. `--dry-run`
prints `would push <remote> HEAD:refs/heads/<target-branch>` or `would skip push: <reason>` without
writing or pushing. A push failure keeps the commit, prints git's error after `WARNING: committed
<sha> but push failed:`, and exits 2. The filing worker itself never touches git — this call always
runs in the main session, after the worker (or the inline run) returns.

### 3. REPORT (main session)

One screen: counts (new / superseded / skipped-duplicate / scripts written), any skill candidates
surfaced this session (name + the repeated workflow, or "none"), the `gate` output verbatim, and the
file list. Then, depending on whether auto-commit ran:

- **Auto-commit ran:** show COMMIT's own output verbatim — the new commit sha and file list, any
  "left uncommitted (was already dirty before /reflect)" list, and the push result (`pushed to X`,
  `push skipped: <reason>`, or `WARNING: committed <sha> but push failed:` followed by git's
  stderr) — and `git status --short` of the store for whatever's left. No question to ask; the
  commit is already done even when a push failed.
- **`--no-auto-commit` was given:** `git status --short` of the knowledge store, and close with
  `commit? (run id <runid>)`. On a yes, run `commit --run <runid>` (and add `--no-push` if the
  person wants the commit kept local); never commit on this skill's own initiative when the flag
  was given.
- **There was no git repo, or BEGIN returned its git-error WARNING:** there is no baseline and no run
  id, so auto-commit is unavailable for this run; show `git status --short` of the store and say
  `commit by hand if wanted`. Do not ask `commit? (run id <runid>)`.

## References

- [canonical-shape.md](references/canonical-shape.md) — the target tree and why it's shaped this way.
- [canonical-prompt.md](references/canonical-prompt.md) — the phase-1 prompt, verbatim, with a
  clause-by-clause map to what enforces it.
- [entry-schema.md](references/entry-schema.md) — the frontmatter/body contract every entry follows.
- [digest-format.md](references/digest-format.md) — the phase-1 staging file's exact shape.
- [shelf-rules.md](references/shelf-rules.md) — how to recognize and convert each non-canonical
  dialect (entries / shelf / memory).
- [token-economics.md](references/token-economics.md) — the rules behind the caps and the
  script-admission test.
- [filing-ticket.md](references/filing-ticket.md) — phase-2 worker ticket template.
- [migrate-ticket.md](references/migrate-ticket.md) — the content-conversion ticket for migrate's
  step 2 (shelf lessons, memory facts, entries frontmatter gaps).
- [failure-modes.md](references/failure-modes.md) — what goes wrong and what this skill does instead
  of proceeding anyway.

`scripts/reflect.py --help` and `<subcommand> --help` are the authority on flags if anything above
looks stale against the actual CLI.
