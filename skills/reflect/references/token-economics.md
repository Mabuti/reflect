# Token economics — how this knowledge store earns its keep

Context is the scarce resource, not time and not money. A fact re-derived every session is paid
for every session. Everything below exists to make each fact cost once. `reflect.py scaffold`
copies this file into a new canonical workspace as `knowledge/TOKEN_ECONOMICS.md`; it is
project-agnostic on purpose — run `python3 scripts/reflect.py stats` to see THIS workspace's own
numbers (entry count, KB, average prose words) rather than reading someone else's measurements here.

---

## 1. Log and store are different things

| | shape | grows | read |
|---|---|---|---|
| a session log (a session index, a transcript) | append-only, chronological, "what happened" | forever | rarely, by grep |
| this knowledge store (`knowledge/` — the only canonical name; a legacy `context/` shelf is renamed by `migrate`, never a second current option) | deduplicated, current, "what is true" | slowly | every session |

The log's value is that it is complete. The store's value is that it is small. **Never merge
them.** A `/reflect` run that dumps conversation content into the store instead of distilling it
turns the store into a second log — at which point it costs like a log but is read like a store,
which is the worst of both.

---

## 2. Progressive disclosure

Read order is `INDEX.md` → the one `_index/<type>.md` list you need → the one entry file you need
→ nothing else. `INDEX.md` carries counts and the newest few entries by fact-title; a type index
carries id, fact-title, `conf`, `ver`. **Title states the FACT, not the topic** — "billing-service
databases not migration-managed", not "notes on migrations." A fact-titled entry often ends the question from the index
alone; a topic-titled one forces the file open every time.

This applies past the knowledge store, to any large file in the workspace: read by section
(`grep -n` for the anchor, `sed -n 'A,Bp'` for the region), never a whole large file just to find
one line.

---

## 3. Entry format rules

- **Caveman prose.** Drop articles, filler, pleasantries. Substance unchanged.
- **~120 prose words per entry, lint-enforced.** Over that: split into two entries, or move the
  bulk into a code block/table (both exempt from the cap — irreducible content shouldn't be cut
  just to hit a word count).
- **Compressed frontmatter field names** (`ver`, `conf`, `src`), not verbose ones (`verified`,
  `confidence`, `sources`) — see `entry-schema.md` for the exact field list.
- **Omit defaults.** No `status:` unless superseded. No `supersedes:` unless non-empty. A field
  present only to say "nothing special here" is a read cost with no information in it.
- **Inline `FACT:/WHY:/DO:/EV:`** instead of four `##` headings — same structure, four lines
  cheaper, every time this entry is opened.
- **Literals never cavemanned.** Commands, SQL, paths, error text, quotes stay exact. A mangled
  command in an entry costs a whole session the same way a mangled command in chat does.
- **Never restate.** No repeating `CLAUDE.md`, a specification document, or an issue tracker item's
  content in an entry — point at it (`src: [...]`) instead.

---

## 4. `conf` is the anti-rework field

`measured` = someone ran the query/command and read the result. `sourced` = a human is quoted.
`inferred` = neither, and the entry must say what would confirm it.

Without this field, every future reader either re-verifies the claim from scratch, or worse,
trusts a guess as if it were checked. A fact asserted twice with no confidence marker, once wrong
and once right, costs a whole extra investigation to work out which telling to believe — `conf:
measured` plus the query in `EV:` is what stops that from happening a second time.

Corollary: **measure once, cite forever.** The command or query behind any number lives in
`scripts/`, not retyped into the entry's prose. The next session re-runs it; it does not reinvent
it.

---

## 5. Supersede, never overwrite

A fact stops being true → the old entry gets `status: superseded`; a new entry points back at it
via `supersedes`. Overwriting looks tidier and costs more: it invites re-litigating a settled
question, because nothing on disk records that the question was ever settled, or what was
believed before it was.

---

## 6. Delegation is a context strategy, not just a speed one

A subagent's context is not yours. Use that:

- **A filing/migration worker returns conclusions and counts, not file dumps.** Its ticket says
  what to write; the entries and index files it read to get there never enter the calling
  session's context.
- **Workers write to files, not into the conversation.** Digest output goes to `_staging/`
  (gitignored) and gets picked up from disk, not pasted through chat.
- **Never read a worker's raw transcript file** to check its work — it is the full session log
  and will overflow the very context this delegation was meant to protect. Trust the report; spot
  check the files it touched instead.
- **Parallel only on disjoint write sets.** Overlap means serialize, or lose work.

---

## 7. Anti-patterns

| Don't | Do |
|---|---|
| `cat` a large file to find one line | `grep -n`, then `sed -n 'A,Bp'` |
| Re-derive a number a script already computed | Run the script; register it in the handoff if it isn't yet |
| Paste a worker's raw output through unfiltered | Synthesize; the report is not the answer |
| Describe a command in prose | Paste the command |
| Batch every fact to end-of-session | File the entry when the fact is learned (or stage it in the digest immediately) |
| Prose where a table or code block fits | Use the table/code block — and it's cap-exempt |
| File every candidate that occurs to you | Run the candidate test first (see the canonical prompt) — most don't survive it |

---

## 8. Enforcement

```
python3 scripts/reflect.py detect        # which dialect is this store in right now, and is it canonical
python3 scripts/reflect.py lint          # cap, required fields, valid type/conf, id==filename, ver
                                          #   format, FACT/WHY/DO/EV present, inferred says how to
                                          #   confirm, credential-string scan — fails, doesn't warn
python3 scripts/reflect.py index --check # compares INDEX.md + _index/<type>.md with regenerated
                                          #   output; --check never writes and fails if INDEX.md
                                          #   exceeds ~500 approx tokens
python3 scripts/reflect.py gate          # runs lint + index --check together, for a single
                                          #   pass/fail readout
python3 scripts/reflect.py stats         # entry count, store size, average prose words, and
                                          #   --similar <title> for a token-overlap dedupe heuristic
```

Run `gate` before reporting any filing or migration done. A store that grows without anything
checking the cap will drift the same way any unenforced rule does — the cap only holds because
`lint` and `index --check` run every time, not because the rule is well-intentioned.

> **Spot-check:** the five subcommand names/flags above (`detect`, `lint`,
> `index --check`, `gate`, `stats --similar`) describe the public command contract
> because they are the commands the skill exposes. Confirm the shipped flag spellings match before
> treating this block as ground truth.
