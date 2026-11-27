# Worked example — migrating a fictional store

This walkthrough uses an entirely fictional `sample-service` project. A synthetic entries-dialect
store was copied into a scratch directory, and every transcript below is real CLI output from that
store. The only normalization is replacing the scratch path with `/path/to/project`.

## 1. Starting state

The store starts with three synthetic entries under `knowledge/entries/`. Detection reports the
dialect and evidence:

```text
$ python3 skills/reflect/scripts/reflect.py detect /path/to/project
entries
  /path/to/project/knowledge/entries exists
```

## 2. Migration preflight

Running without `--yes` prints the plan and writes nothing:

```text
$ python3 skills/reflect/scripts/reflect.py migrate /path/to/project
detected dialect: entries
  evidence: /path/to/project/knowledge/entries exists

file fate (informational — step-2 content conversion is a separate worker, not this command):
  3 file(s) already under /path/to/project/knowledge/entries — become entries as-is (frontmatter gaps, if any, need step-2's worker)
  no extra root handoff-shaped files to merge

git state:
  not inside a git repo — reflect.py cannot verify a backup exists outside a git repo, so --yes will NOT refuse to migrate here (only a found-and-dirty repo blocks below). Recommended, not enforced: copy the shelf to /path/to/project/knowledge/_archive/pre-canonical-2026-11-27/ by hand first, as a safety net

EXIT WITHOUT WRITING — this is the one-confirm gate. Re-run with --yes after reviewing.
```

## 3. Structural migration

After reviewing the plan, `--yes` creates the canonical skeleton, regenerates the index, and runs
the gate:

```text
$ python3 skills/reflect/scripts/reflect.py migrate --yes /path/to/project
=== step 1: structure ===
created /path/to/project/knowledge/cases
created /path/to/project/knowledge/_archive
created /path/to/project/knowledge/_staging
created /path/to/project/knowledge/_index
created /path/to/project/knowledge/SCHEMA.md
created /path/to/project/knowledge/TOKEN_ECONOMICS.md
skipped (already exists) /path/to/project/knowledge/entries
updated /path/to/project/.gitignore (knowledge/_staging/ line)

=== step 2b: preserve hand-written INDEX.md (if any) ===
no hand-written INDEX.md to preserve (absent, or already generated)

=== step 3: index ===
wrote /path/to/project/knowledge/INDEX.md: 193 approx tokens
wrote 7 type file(s) under /path/to/project/knowledge/_index

=== step 4: handoff merge ===
no extra root handoff-shaped files found — nothing to merge

=== step 5: door pointer ===
no CLAUDE.md found — add this line by hand when one exists:
  Read knowledge/INDEX.md before planning. Reflect at session end: /reflect.
(step 6, host integration, is skipped — outside this portable script's scope)

=== step 7: gate ===
=== lint ===
OK — 3 entries, 0 warning(s), all within 120 prose words and schema-valid

=== index --check ===
OK — INDEX.md is 193 approx tokens (within 100-500) and up to date

GATE PASSED (lint=ok, index --check=ok)

MIGRATION DONE — structure, index, handoff merged, gate clean.
```

## 4. Filing one fictional entry

The filing phase checks for duplicates before using `stage-new`:

```text
$ python3 skills/reflect/scripts/reflect.py stats /path/to/project --similar "cache refresh uses a 90-second interval"
Measured 2026-11-27: `entries/` = 3 files, 1.3 KB, prose avg 51 words.

no candidate duplicates for 'cache refresh uses a 90-second interval' (Jaccard >= 0.4)

$ python3 skills/reflect/scripts/reflect.py stage-new /path/to/project --title "cache refresh uses a 90-second interval" --type environment --conf measured --fact "The sample-service development cache refreshes every 90 seconds." --why "A future session otherwise has to rediscover the refresh interval." --do "Use 90 seconds when reproducing development cache behavior." --ev "Fictional measurement recorded during the sample-service walkthrough."
PASS: /path/to/project/knowledge/entries/kb-cache-refresh-uses-a-90-second-interval.md
```

Passing lint reports the entry count and schema result:

```text
$ python3 skills/reflect/scripts/reflect.py lint /path/to/project
OK — 4 entries, 0 warning(s), all within 120 prose words and schema-valid
```

The worker regenerates the index before running the gate:

```text
$ python3 skills/reflect/scripts/reflect.py index /path/to/project
wrote /path/to/project/knowledge/INDEX.md: 221 approx tokens
wrote 7 type file(s) under /path/to/project/knowledge/_index
```

```text
$ python3 skills/reflect/scripts/reflect.py gate /path/to/project
=== lint ===
OK — 4 entries, 0 warning(s), all within 120 prose words and schema-valid

=== index --check ===
OK — INDEX.md is 221 approx tokens (within 100-500) and up to date

GATE PASSED (lint=ok, index --check=ok)
```
