# Entry schema — the canonical shape

> Authoritative, project-agnostic. `reflect.py scaffold` and `reflect.py migrate` copy this file
> (or its rendered equivalent) into a target workspace as `knowledge/SCHEMA.md`. Read this whole
> file before filing or converting a single entry — it is the contract every entry in every
> canonical workspace follows, on any project, forever.

## One fact per file

One fact, one file: `knowledge/entries/kb-<slug>.md`. `<slug>` is kebab-case, stable, never reused
even after the entry is superseded. If a fact needs "and also" to state it, it is two facts — split
it into two entries before filing either one.

## Frontmatter — full field list

```yaml
---
id: kb-billing-service-migrations-unmanaged # == filename minus .md. kebab, stable, never reused
title: billing-service databases not migration-managed # states the FACT, not the topic. A good title alone
                                      # often answers the question without opening the file.
type: trap             # trap|risk|environment|decision|measurement|convention|contact — see below
ver: 2026-08-26         # date this claim was last checked/true. Bump on reconfirm, don't touch on typo fix.
conf: measured          # measured|sourced|inferred — see below. Load-bearing, not decoration.
tags: [migrations, billing-service] # free-form, lowercase, short. Grepped by dedupe, not a taxonomy to maintain.
src: ["query on billing_service_test 2026-01-15"] # what backs it — command run, person quoted, file:line
binding: true           # ONLY on a rule for future agents ("never do X" / "always do Y"). Omit otherwise.
status: superseded      # ONLY when this entry is no longer current. Omit when current — no
                         # status: current, no status: active. Absence IS the default state.
supersedes: [kb-old-id] # ONLY when non-empty — the id(s) this entry corrects or replaces.
---
```

Omit every optional field that doesn't apply. An entry with `status:` and `supersedes:` both absent
is the normal, current case — don't pad it with defaults that carry no information.

**The `canonical: reflect/1` stamp does NOT go on entries.** It lives once, in `SCHEMA.md`'s own
frontmatter, at the top of the file this schema renders into. That single stamp is what
`reflect.py detect` checks for to call a store canonical (see `shelf-rules.md`'s entries-dialect
section for the migration that adds it to a pre-existing store). Putting it on every entry would be
the same fact repeated hundreds of times — the exact waste this whole schema exists to avoid.

> **Implementation note:** this file is the spec `SCHEMA.md` should be rendered from. If the
> shipped `scaffold`/`migrate` output diverges from the field
> list, order, or stamp placement above — spot-check it against this file and fix whichever one
> is wrong, don't let them drift silently.

## The seven types

| type | holds |
|---|---|
| `trap` | cost time or gave a wrong answer once already. Highest value — it prevents a repeat. |
| `risk` | a known-bad condition that is still live, not yet resolved |
| `environment` | servers, DBs, branches, deploy topology, credential routing, tool versions |
| `decision` | a call that was made — who decided, when, what it settles, so it isn't re-litigated |
| `measurement` | a number someone actually counted or ran, with the date it was counted |
| `convention` | a house rule specific to this project. `binding: true` when it binds future agents |
| `contact` | a person or role and what they own — who to ask, not what to know |

## The three conf values

| conf | means | obligation |
|---|---|---|
| `measured` | someone ran the command/query/test and read the result | cite it in `EV:` |
| `sourced` | a human said it (the user, a client, a ticket, a doc) — not independently checked | quote or cite the person/doc in `EV:` |
| `inferred` | neither — worked out from other facts, not directly checked | `EV:` MUST say what would confirm it |

`conf` is the anti-rework field: without it, every future reader either re-verifies everything or
silently trusts a guess. An `inferred` entry that doesn't say what would confirm it is a lint
failure, not a stylistic gap — it leaves the next reader with no path to close the gap either.

## Body: FACT / WHY / DO / EV

Four inline lines, not four `##` headings — same structure, cheaper to read and to write:

```
FACT: one or two flat sentences. What is true.
WHY: the consequence of not knowing this. Why it's worth the entry.
DO: what the next session actually does differently because of it.
EV: the command, query, file:line, or quote that backs it. Never invented, never paraphrased away.
```

## The 120-word cap, and why

Prose in the body is capped at roughly 120 words, lint-enforced. **Fenced code blocks and tables are
exempt** — they're irreducible; trimming a command or a table row destroys the thing worth keeping,
and a working command beats three sentences describing one. The cap exists because this file is read
every session by every future agent working on this project — its size is a recurring cost paid
forever, not a one-time authoring cost. An entry that can't fit in 120 words of prose either needs a
code block/table to carry the weight, or is actually two entries.

## Caveman prose, literals stay exact

Drop articles, filler, and pleasantries in the FACT/WHY/DO prose — keep the technical substance
complete. **Never caveman a literal:** commands, SQL, file paths, error text, and quotes stay
character-exact, normal English (or whatever language they were in), untouched. A mangled command
in an entry costs a whole session the same way a mangled command in chat does.

## Supersede, never overwrite

A fact stops being true → do not edit the old entry's claim in place. Write a new entry with
`supersedes: [old-id]`; give the old entry `status: superseded`. Never delete either one. The point
of checking this in is being able to see what was once believed and why it changed — overwriting
erases exactly that, and invites the same wrong claim getting re-argued later by someone who never
saw it corrected.

## Never restate what's findable elsewhere

Never copy content from `CLAUDE.md`, a specification document, or an issue tracker item into an entry. Point
at it (`src: ["SPEC.md §4"]`) instead. A fact stated in two places drifts; the copy nobody
remembers to update is the one that gets trusted.

## The credential-string ban

**No entry, in any field, may contain a credential or connection string.** This is a hard lint
failure, not a judgment call: `password=`, `pwd=`, `token`, `Bearer `, `AKIA` (AWS access key
prefix), `-----BEGIN` (PEM/private-key header) — any of these appearing in an entry, most
dangerously in `EV:` where a real query or log line gets pasted verbatim, fails lint and the entry
is not written. If evidence for a fact would require pasting a secret to prove it, cite where the
secret lives (the secret manager entry name, the query that was run) instead of the value.

```
python3 scripts/reflect.py lint      # enforces the cap, required fields, valid type/conf, id==filename,
                                      # ver format, FACT/WHY/DO/EV presence, inferred-must-say-how-to-confirm,
                                      # and the credential-string scan above
```

Run it before reporting any filing or migration done. A lint failure means the entry is not written
— it does not mean "written with a warning."
