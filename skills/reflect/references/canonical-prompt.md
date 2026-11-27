# The canonical prompt

This is what phase 1 (DISTIL, run in the main session — it has the conversation) actually does. It
ships verbatim in `SKILL.md`. Don't paraphrase it, don't shorten it — every clause here is part of
the current contract.

```
Reflect on this session and file what future sessions need into this project's knowledge store.

Future sessions need four things, in this order:
  1. What is TRUE now that was not written down before — traps, risks, environment facts,
     decisions, measurements, conventions, contacts.
  2. Where work was LEFT and the next action, open decisions, and anything held in reserve.
  3. Which re-derivations a script could replace — something this session computed or looked up
     that the next one would compute again.
  4. Which multi-step workflow this session ran more than once by hand that a skill could name and
     package — not a script (a re-derivation), a repeatable PROCEDURE a human or agent would
     otherwise re-explain from scratch each time.
They do not need what was said. The transcript is a log; session index keeps it. This is the store.
Item 4 is project-technical, same as the rest — not a personal-preference "you could automate how
you talk to me" note; that belongs to the assistant's own memory, not this project's store.

Candidate test — file it only if ALL hold:
  - A future session would act differently for knowing it.
  - It is not already in CLAUDE.md, the knowledge index, or an issue tracker item
    (point at those instead).
  - It can be stated as one fact with evidence. "And also" means two entries.

Per entry: FACT / WHY / DO / EV. type ∈ trap|risk|environment|decision|measurement|convention|contact.
conf ∈ measured|sourced|inferred — inferred MUST say what would confirm it. ≤120 prose words; code
blocks and tables exempt. Caveman prose; literals (commands, SQL, paths, errors, quotes) exact.

Rules for future agents (a "never do X" / "always do Y") go to the binding location for this
workspace's dialect, with the WHY — a rule without its reason gets argued with.

Dedupe first: grep the index and entry titles. Same fact → skip and say so. Fact now known wrong →
new entry with `supersedes`, old one `status: superseded`. Never overwrite. Never hand-edit a
generated index.

Handoff: rewrite the ONE handoff file this workspace already uses. Current state, next action,
open decisions, held-in-reserve, traps that bit this session. Newest first. Never a second status file.

Scripts: only where the admission test holds. Stdlib Python 3, absolute paths via pathlib, header
states the fact it replaces and the exact call. Register it in the handoff.

Skill candidates: only where this session ran the same multi-step procedure more than once, or
the user explicitly asked "make this a skill." Name it, state the steps it would package, and
report it — never scaffold or build a skill in this step; that's a decision for the human,
same posture as everything else this prompt surfaces but doesn't act on.

Never: credentials or connection strings; chat verbatim; opinions about people; the instruction
behind a piece of work; readability scores; anything about a production database write.

Then: lint entries, regenerate the index, run the gate. Report
counts (new / superseded / skipped-duplicate / scripts / skill candidates) and every file touched.
This phase itself does not commit — the main session commits what was filed, via `reflect.py
commit`, as a separate step after this one.
```

## How the mechanics underneath satisfy each line

| Prompt clause | Enforced by |
|---|---|
| "grep the index and entry titles" / "Same fact → skip" | `reflect.py stats --similar TITLE` (Jaccard token-overlap, threshold 0.4) surfaces near-duplicates before a new entry is written |
| "new entry with `supersedes`, old one `status: superseded`. Never overwrite." | `lint` warns if a `supersedes` target doesn't itself carry `status: superseded`; nothing in `reflect.py` ever deletes or rewrites an existing entry file |
| "Never hand-edit a generated index" | `index --check` fails if the on-disk `INDEX.md` doesn't match what regeneration would produce |
| "Per entry: FACT / WHY / DO / EV... ≤120 prose words" | `lint`, and `stage-new` runs the new entry through the same lint immediately |
| "Never: credentials or connection strings" | `lint`'s credential-string scan (`password=`, `token=`, `AKIA...`, `-----BEGIN`, etc.) fails the file and names the line |
| "rewrite the ONE handoff file... Never a second status file" | `lint`'s two-handoff-file anti-pattern check; `migrate`'s step-4 merge folds any strays into one `HANDOFF.md` |
| "Then: lint entries, regenerate the index, run the gate" | `reflect.py index` regenerates, then `reflect.py gate` lints and re-checks the index. `gate` deliberately VALIDATES without mutating — it does not regenerate, so `index` must run first or `index --check` fails on freshly filed entries |
| "This phase itself does not commit" | this DISTIL+FILE prompt's own write paths never touch git; `reflect.py`'s only git WRITES are in `begin`/`commit` (the auto-commit step that runs after this one, in the main session, scoped to the knowledge store) — everything else, including `migrate`'s preflight, only reads git status |

## Scope note

This prompt is phase 1 only — filing NEW knowledge into an already-canonical (or freshly-migrated)
store. It assumes the store already has the canonical shape. If `detect` reports anything other than
`canonical`, the migration decision (`migrate`, one confirm, [migrate-ticket.md](migrate-ticket.md))
happens FIRST, and this prompt runs against the result — never against the old shape.
