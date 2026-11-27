# Digest format — the phase-1 staging file

> Written by the MAIN session (the one that had the conversation), never by the phase-2 filing
> worker. It is the only thing the main session writes to disk in phase 1, and the only thing the
> filing worker reads to know what happened this session — the worker never sees the transcript.

## Where it lives

```
<knowledge-shelf>/_staging/reflect-<YYYY-MM-DD>-<hhmm>.md
```

`<knowledge-shelf>` is `knowledge/` — the only canonical shelf name. A legacy `context/` shelf
is still recognized by `detect`/`migrate`, which renames it to `knowledge/`; it is never a second
current option, and this path is always `knowledge/_staging/...` once that rename has run.
`_staging/` is gitignored: this file is an
audit trail for this run, not a deliverable, and it is never committed. `<YYYY-MM-DD>-<hhmm>` is the
local date and time the digest was written, e.g. `reflect-2026-09-15-1742.md`. Never overwrite a
same-named file from an earlier run in the same minute — if a second digest is needed in the same
session, append a `b`, `c`, ... suffix to `<hhmm>`.

## Why this file is small on purpose

A digest is a distillation, not a dump. Two hard limits enforce that:

- **At most 25 items under `## Candidate entries`.** If a session surfaces more than 25 genuine
  candidates, that is a sign the session covered too much ground for one reflect pass, or that
  several "candidates" are really one fact stated five ways — collapse them before writing the
  digest, don't file all 25+. The cap is a hard limit for every digest; it is not a soft guideline.
- **Every candidate must pass the candidate test before it goes in the digest** (this is judgment
  work — it happens here, in the conversation, not in phase 2 which never sees the conversation):
  - A future session would act differently for knowing it.
  - It is not already written down elsewhere findable (`CLAUDE.md`, the knowledge index, or an
    issue tracker item) — point at that instead of re-filing it.
  - It states as ONE fact, with evidence. "And also" means two candidates, not one.

A digest that fails these is not a shorter conversation log — it is the same over-filing problem
one file later. Reflection means most of what was said this session does NOT appear below.

## Frontmatter

```yaml
---
date: 2026-09-15          # the date this session's reflect ran (matches the filename's date)
workspace: <project-root>/example-project   # absolute path to the workspace root
candidates: 4              # count of items under "## Candidate entries" — must match the actual count
---
```

The filing worker checks `candidates` against the actual list length as a cheap sanity gate before
doing anything else; a mismatch means the digest was hand-edited or truncated and the worker stops
and reports it rather than guessing which count is right.

## `## Candidate entries`

Each candidate is a ready-to-file entry, in the exact field set `reflect.py stage-new` consumes to
translate it mechanically into a canonical `entries/kb-<slug>.md` file (see `entry-schema.md` for
what each of these becomes in the filed entry: `title`→frontmatter `title` and the slug source,
`type`→frontmatter `type`, `conf`→frontmatter `conf`, `tags`→frontmatter `tags`, `ev`→both
frontmatter `src` and the body `EV:` line). The filing worker assigns `id` (slugified from `title`)
and `ver` (the date it files) — the digest does not guess those.

```yaml
## Candidate entries
- title: "one-line statement of the fact, not the topic"
  type: trap            # trap|risk|environment|decision|measurement|convention|contact
  conf: measured         # measured|sourced|inferred
  tags: [tag-one, tag-two]
  fact: "one or two flat sentences — what is true"
  why: "the consequence of not knowing this"
  do: "what the next session actually does differently"
  ev: "the command, query, file:line, or quote that backs it — exact, never paraphrased"
```

Repeat the block per candidate, up to 25. An empty list (`## Candidate entries` with nothing under
it) is a legitimate, common outcome — most sessions don't surface something durable enough to file.

## `## Handoff delta`

What changed since the last handoff rewrite — not the whole handoff, just this session's delta, in
the five buckets the canonical prompt asks for. The filing worker merges this into the ONE
`HANDOFF.md`, newest-first, and archives nothing here itself (the worker rewrites the handoff file;
this section is its raw material):

```markdown
## Handoff delta
### Current state
One or two lines — where the work actually stands right now.

### Next action
The next concrete thing to do, specific enough to start from cold.

### Open decisions
Anything still undecided that a future session needs to know is undecided (not silently assumed).

### Held in reserve
Anything deliberately not done/said yet, and why — so a later session doesn't do it by accident.

### New traps this session hit
Short list, or "none". Each of these should also appear as a `type: trap` candidate above if it
clears the candidate test — this bucket is the handoff-facing summary, not a substitute for filing it.
```

Any bucket with nothing to report gets "none" or "unchanged" rather than being dropped — the worker
needs to see that the bucket was considered, not omitted.

## `## Script candidates`

Zero or more. Each one names the re-derivation it would replace, the exact invocation, and why it
clears the admission test in `entry-schema.md`'s script-adjacent rule (a script earns its place only
by replacing something this session actually re-derived or re-looked-up — not a nice-to-have):

```yaml
## Script candidates
- replaces: "grepping todo.md by hand for open items at the start of every session"
  invocation: "python3 scripts/actionable.py"
  admission: "this session parsed todo.md manually twice before writing this script; it prints the
    same list in one call"
```

An empty list is normal and common — most sessions don't produce a genuine re-derivation-killer.

## `## Skill candidates`

Zero or more. A skill candidate is a repeatable PROCEDURE — a multi-step workflow this session ran
more than once by hand, or one the user explicitly asked to have packaged — not a script
(re-derivation of a single fact) and not a personal preference (that belongs to the assistant's own
memory, never this file):

```yaml
## Skill candidates
- name: "short-name-for-the-workflow"
  steps: "the repeated procedure, one line per step"
  evidence: "ran this sequence twice this session: <what, when>" # or: "user asked to make this a skill"
```

The filing worker never scaffolds or builds anything from this list — it only carries it through to
the REPORT step for a human to decide. An empty list is normal; most sessions don't surface one.

## Worked example (invented, for calibration — not a real session)

```markdown
---
date: 2026-09-15
workspace: <project-root>/acme-widgets
candidates: 3
---

## Candidate entries
- title: "acme API paginates with cursor, not offset, past page 1"
  type: trap
  conf: measured
  tags: [acme-api, pagination]
  fact: "Passing offset=20 to /v2/widgets silently ignores it past the first page; the API only
    honors cursor= from the previous response's next_cursor field."
  why: "An offset-based retry loop looks like it works (200 OK, a page of results) but returns
    page 1 forever, so a naive sync silently re-processes the same 20 rows and never advances."
  do: "Always read next_cursor from the response and pass it as cursor= on the next call; never
    construct offset manually."
  ev: "curl -s 'https://api.acme.example/v2/widgets?offset=20' returned the identical body as
    offset=0 on 2026-09-15; cursor= from a prior response's next_cursor advanced correctly."

- title: "widget sync retry count set to 3, not 5, per the user's call this session"
  type: decision
  conf: sourced
  tags: [acme-widgets, retry-policy]
  fact: "Retry count for the widget sync job is 3, not the 5 initially proposed."
  why: "Settles a question that would otherwise get re-argued the next time someone tunes the
    sync job's timeout budget."
  do: "Leave RETRY_COUNT=3 in sync_config.py; don't re-raise it without a new failure driving it."
  ev: "session decision, 2026-09-15 — chosen to keep worst-case sync latency under the 90s budget
    at 3 retries with the measured average API latency."

- title: "acme sandbox tenant has no rate limit, prod tenant caps at 60 req/min"
  type: environment
  conf: measured
  tags: [acme-api, rate-limit]
  fact: "The sandbox tenant used for local dev accepts unlimited request rate; the production
    tenant returns 429 above 60 requests/minute."
  why: "A sync script that passes every test against sandbox can still fail in prod purely on
    rate, with no code difference."
  do: "Throttle the sync job to 60 req/min against prod regardless of what sandbox allows."
  ev: "60 sequential requests against the prod tenant at 2026-09-15 14:02 UTC returned 429 on
    request 61; the same sequence against sandbox at 14:05 UTC returned 200 for all 80 tried."

## Handoff delta
### Current state
Widget sync job passes against sandbox; prod rate-limit throttling not yet added.

### Next action
Add a 60 req/min throttle to sync_config.py before the next prod run; see the environment
candidate above for the measured limit.

### Open decisions
Whether the throttle should be a fixed sleep or a token-bucket — not decided this session.

### Held in reserve
Not yet telling the client team the sandbox has no rate limit — could change their own test
assumptions before we've confirmed prod behavior is stable.

### New traps this session hit
The offset-pagination trap above. One other: none.

## Script candidates
- replaces: "manually diffing sandbox vs prod API responses field-by-field to find behavior gaps"
  invocation: "python3 scripts/diff_api_envs.py --endpoint /v2/widgets"
  admission: "this session did that diff by hand for two endpoints before writing the script; it
    would have caught the rate-limit difference above in one run instead of a 60-request probe"
```
