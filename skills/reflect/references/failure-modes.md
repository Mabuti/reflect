# Failure modes

> Not required reading for a normal run — read this when a phase actually fails, refuses, or
> behaves unexpectedly. Each entry: what triggers it, what the skill does instead of proceeding,
> what the report says. Each risk below has a concrete refusal or bounded fallback.

- **Dedupe misses — same fact, different words.** The filing worker greps the index and entry
  titles/tags for an exact-ish match; a fact restated in new wording (e.g. "billing-service databases
  are not migration-managed" vs "migration tooling does not cover billing-service") won't always match a plain grep. The worker
  also runs `reflect.py stats --similar "<candidate title>"` — a stdlib token-overlap heuristic,
  not semantic search — as a second pass before filing. This catches more than grep alone but is
  not exhaustive: **the skill does not claim zero duplicates.** What it does instead: report
  says a de-dupe pass ran and what `--similar` returned, so a human curation pass (the same kind
  `LEARNINGS.md`-style append-only files already assume) can catch the rest later. Never trust a
  clean report as "verified no duplicate exists" — read it as "the heuristic found none."

- **Store bloat even with the cap.** The ~25-candidate-per-run cap and ~120-word-per-entry cap
  slow growth but don't stop it — a store that runs `/reflect` every day for a year still grows.
  The skill's answer is visibility, not prevention: `reflect.py stats` prints entry count, store
  size in KB, and average prose-word count every run, so growth is seen, not assumed. What the skill
  does instead of silently ballooning: nothing automatic — there is no v1 curation/pruning step
  (curation is outside current scope; `/reflect curate` could be a future feature). Report says the current
  size and count; a human decides when a curation pass is due.

- **Wrong dialect detected.** `detect`'s signal table matches on file/directory presence in a
  fixed order (entries-dialect markers, then shelf, then memory, then "other"), and a workspace
  with unusual naming could trip the wrong branch — e.g. a `knowledge/learnings/` directory left
  over from an abandoned scaffold, in an otherwise-canonical store. What the skill does instead of
  filing into the wrong location silently: `detect` always prints its evidence lines (which file
  matched, why) before anything writes, and `SKILL.md` requires the main session show that
  evidence to the person running `/reflect` before phase 1 proceeds. Report says the detected
  dialect and the exact evidence line that produced it — if that's wrong, say so before filing.

- **Door-budget breach on the generated `INDEX.md`.** `index --check` asserts `INDEX.md` stays
  at or under ~500 approx tokens using the skill's `ceil(len/4)` estimate — the
  two-level design (`INDEX.md` for counts + newest few, `_index/<type>.md` for the full per-type
  list with no budget) is supposed to make this impossible at any store size, but a check exists
  because "supposed to" isn't "proven for every store." What the skill does instead of writing an
  over-budget door: `index --check` FAILS rather than writing `INDEX.md` when the render exceeds
  budget, and the phase-2 report shows the failure verbatim rather than a partial success. This is
  the exact defect the index split is designed to prevent (a flat, ungenerated-split
  index can exceed the budget at moderate entry counts — the
  two-level split is the fix, and `--check` is what proves the fix holds as the store grows).

- **A would-be secret in an `EV` field.** A pasted query or log line that happens to carry
  `password=`, `pwd=`, `token`, `Bearer `, `AKIA`, or `-----BEGIN`. What the skill does instead of
  filing it: `lint` scans every field (most dangerously `EV:`, where real command output gets
  pasted) for those patterns and fails the entry — it is not written, staged, or partially saved.
  Report says which candidate failed the scan and that it was not written; it does not print the
  offending string back (that would just relocate the leak into the report).

- **A credential-shaped string is in a commit-scope document or script.** `lint` scans
  `HANDOFF.md` and `CLAUDE.md` as well as entries, and `commit` scans every non-deleted,
  path it is about to stage — including newly added `scripts/` files and non-text files — before
  `git add`. Non-text files are scanned because the credential patterns require
  password/token-shaped text. Binary files are scanned in every view; they usually produce no hit,
  but short credential-shaped byte runs (for example, `pwd=` followed by four ordinary bytes) can
  appear by chance and cause the commit to be refused, with the path and line named; the human then
  commits by hand after review.
  What the skill does instead of staging a possible leak: FAIL, exit 1, stage nothing, print one
  `FAIL: credential-shaped string in <path>:<line> (<label>) — nothing committed` line per hit,
  and keep the baseline so the human can fix the file and retry the same run. Values are never
  echoed. Files outside commit scope are not scanned by this step and do not block an otherwise
  eligible commit. Every file gets a UTF-8 replacement view; NUL-containing files also get both
  UTF-16 views and a NUL-stripped UTF-8 view. Every view is scanned whole up to 64 MiB. A larger
  file refuses fail-closed with
  `FAIL: <path> is <N> MiB, above the 64 MiB credential-scan cap — nothing committed; commit by hand after review`.
  A 63 MiB NUL-heavy file with `password=hunter2` in the middle takes about 6 seconds to scan
  before refusal; the regression test keeps this case under a 10-second bar.

  Known limits: the scan does not decode base64, rot13, or shifted-UTF-7 encodings; an invalid byte
  inserted between letters of a secret (for example `p\x80assword=`) is not reconstructed; and a
  `password=` split by a backslash line-continuation outside the CLI patterns is not reconstructed.
  A secret whose key name uses non-ASCII look-alikes (for example, fullwidth `ｐａｓｓｗｏｒｄ=` or
  Cyrillic/Greek homoglyphs) or zero-width characters (for example, `pass​word=`) is not detected;
  the scanner folds case (`ſ`, Kelvin sign) but does not normalize NFKC or strip format characters.
  Binary files in commit scope can false-positive on short credential-shaped byte runs; the refusal
  names the path and line, and the human commits by hand.

- **Two handoff files found.** A workspace that already has `HANDOFF.md` AND a dated sibling
  (`HANDOFF-2026-09-08.md`), or a `NEXT-SESSION.md`/`STATUS_LOG.md`/`SESSION-MEMORY.md` alongside
  it — a common drift pattern in a live sample workspace. What the skill does instead of
  picking one arbitrarily: `lint` fails on any `HANDOFF-*.md` / `NEXT-SESSION-*.md` sibling to the
  canonical `HANDOFF.md`. On a fresh migration, step 4 (`shelf-rules.md`) merges every such file
  into the one `HANDOFF.md`, newest-first, each source block dated, and archives the originals —
  that merge is a migration-time fix, not something a normal filing run does on its own. Report
  says which sibling files were found and, if migrating, which ones were merged and archived.

- **Migration hitting a dirty git shelf.** `migrate`'s step 0 preflight checks `git status` on the
  shelf directory (inside a git repo) before writing anything. What the skill does instead of
  migrating on top of uncommitted edits: refuses outright — a migration layered on unsaved changes
  is not cleanly recoverable if either the edits or the migration need to be undone independently.
  Outside a git repo entirely, this check has nothing to test — `migrate` prints that it can't
  verify a backup exists and RECOMMENDS copying the shelf to
  `knowledge/_archive/pre-canonical-<date>/` by hand first, but `--yes` proceeds either way; it
  does not do that copy for you. Report says the shelf is dirty (inside a repo) and names the
  uncommitted paths; nothing else runs until the person commits or stashes and re-runs `/reflect`.

- **Migration finding two shelves.** Both a `knowledge/` and a `context/` directory present in the
  same workspace, each looking shelf-shaped. What the skill does instead of merging them (which
  `entry-schema.md`/`shelf-rules.md` both forbid — `ALLOWED_SHELVES` means exactly one): STOP and
  ask which one is the real shelf, or whether this workspace is actually two workspaces that
  happen to share a root. Report names both candidate directories and their evidence (file counts,
  what dialect each looks like) and does not guess.

- **A shelf with more than 200 lessons.** A shelf-dialect `learnings/` tree big enough that
  converting every numbered lesson to a canonical entry would be a real token bill, not a
  mechanical move. What the skill does instead of grinding through all of it automatically:
  migration step 2 stops and asks, showing the lesson count, before spending anything on
  conversion — the person chooses full conversion, a partial/prioritized conversion, or
  archive-and-mine-on-demand (the `/reflect --mine <path>` path, itself a separate costed,
  confirmed step outside current scope). Report says the lesson count and that migration
  paused for a decision, not that it failed.

- **A store reads canonical right after structural migration, with real content still unconverted
  (canonical-pending).** `detect` used to call this `canonical` the moment `SCHEMA.md` carried the
  stamp and `lint` passed, even though every lesson from a shelf/memory/other-dialect source was
  still sitting in the shelf untouched. What the skill does instead: `detect` returns
  `canonical-pending`, not `canonical`, whenever pre-canonical content (`learnings/`, `policy/`,
  `MEMORY.md`, loose `.md` files, a nested `context/`, ...) remains, or the shelf is still named
  `context/`. `lint` WARNs on the same content (never FAILs, so `gate` still passes mid-migration).
  Report says which items are pending, their file counts, and the next command
  (`migrate --archive` once conversion is done, or `migrate --yes` to rename a `context/` shelf) —
  never file new entries against a `canonical-pending` store without saying so first.

- **`migrate --archive` refuses when content conversion isn't done.** Archiving is a MOVE, not a
  conversion — if `entries/` is still empty while the shelf holds `.md` files, running `--archive`
  would just relocate un-mined material instead of exposing that the real work (turning it into
  entries, `references/migrate-ticket.md`) was skipped. What the skill does instead: refuses
  outright (exit 1, writes nothing), naming `migrate-ticket.md` as the step to run first. Report
  says entries/ is empty and how many pre-canonical `.md` files are waiting.

- **`migrate --archive --yes` finds a reference to a path it's about to move.** A `CLAUDE.md` line,
  a runbook, or code that still names `knowledge/learnings/...` would silently break the moment that
  path moves to `_archive/`. What the skill does instead: scans the project outside the shelf for
  each such reference BEFORE moving anything, lists every hit (`path:line: text`, capped at 200 per
  item then a count), and refuses to write unless `--accept-refs` is passed after those references
  are reviewed and either rewritten or knowingly accepted. Report shows the reference scan verbatim
  and does not guess which references are safe to leave.

- **`migrate --archive --yes` finds the archive destination already occupied.** A second archive
  pass on the same day, or a hand-restored copy, could otherwise silently overwrite whatever is
  already there. What the skill does instead: never overwrites — it refuses the WHOLE archive run,
  reports the colliding item, and writes nothing at all. Report names the collision and why the run
  was refused.

- **`migrate --yes` reading as "fully done" when content conversion is still pending.** Structural
  migration (structure, index, handoff merge, gate) is real work and `gate` really does pass on it
  alone — but on a shelf/memory/other-dialect source the actual lessons/facts/notes are left
  completely unconverted, and a bare "gate clean" is easy to misread as nothing more to do. What
  the skill does instead: `migrate --yes` prints an explicit, hard-to-miss "STRUCTURAL migration
  only" block naming the remaining file/path count when there is one (see
  `references/migrate-ticket.md`), without changing the exit code — structural success is still
  success, the output is just honest about what step 2 still owes.

- **A live workspace drifting back to a non-canonical shape between runs.** Something else writes
  the old dialect after a workspace has been migrated — a human adding a dated
  `HANDOFF-<date>.md` by habit, or (before that tool's own canonical-scaffold update lands) a
  scaffolding tool still generating the shelf dialect into a workspace `/reflect` had already
  converted. What the skill does instead of treating "already migrated once" as permanent: every
  `/reflect` run starts at step 0, `detect`, fresh — it does not trust a memory of a past
  migration. `migrate` is required to be idempotent (canonical in → no-op out, per its contract),
  so re-running it against a store that's drifted only converts the new drift, not the whole
  store again, and running it against a store that hasn't drifted at all does nothing and says so.
  Report on a drift-triggered re-migration says what specifically had reverted and what was
  re-converted; report on a true no-op says exactly that — no files touched.

- **Auto-commit finds a path dirty both before AND during the run.** `reflect.py begin`'s baseline
  snapshot records a hash for every path already dirty/untracked at the start of the run; if
  `commit` later finds one of those same in-scope paths now hashes differently again, splitting
  "the pre-existing part" from "this run's part" isn't something it can do safely — a diff can't
  tell which edit was whose. What the skill does instead: refuses the WHOLE commit (nothing staged,
  nothing committed, exit 1), names every such path, and tells the human to review and commit by
  hand. Report shows that refusal verbatim — a MIXED path is never silently dropped or silently
  swept in.

- **The repository identity changed after BEGIN.** BEGIN records `HEAD`, the resolved repository
  root, and the resolved target alongside its path/hash baseline. What the skill does instead of
  guessing which history or workspace the run belongs to: COMMIT refuses before gate/staging when
  `HEAD` moved or the baseline repo/target differs, prints the exact old/new identity failure, and
  keeps the baseline. For a moved `HEAD`, it lists the would-be-ours paths and says `commit by hand:
  git add -- <the listed paths> && git commit`; do not re-run BEGIN once this run's files exist. An
  unborn repository records an empty `HEAD`; COMMIT accepts it only while it remains unborn.

- **A tracked script is modified during the run.** `scripts/` scope is intentionally narrower than
  the shelf: only newly added paths created by this run can be committed. A tracked script with a
  working-tree modification is listed under `left uncommitted (modified during run, not created by
  it)` and remains for review; it is never swept into the reflect commit.

- **A tracked script is moved and edited during the run.** A new `scripts/` path is compared with
  each tracked `scripts/` deletion. Their capped (512 KiB per side) UTF-8-replacement
  `SequenceMatcher` ratio is used; if it is at least 0.5, both paths remain under `left
  uncommitted (moved during run, not created by it)` with the ratio. Empty sides are never paired.

- **`--no-auto-commit` is followed by a late BEGIN.** BEGIN is not skipped by that flag. It always
  runs first and reports a run id, while the flag suppresses only COMMIT for the current route. The
  REPORT ends `commit? (run id <runid>)`; after a yes, the session runs `commit --run <runid>` (and
  may add `--no-push`). Skipping BEGIN and later starting it would classify this run's files as
  pre-existing, so that route is no longer valid. If BEGIN found no usable git repo or returned its
  git-state WARNING, no baseline/run id exists and a later auto-commit is unavailable.

- **Auto-commit's gate re-check fails.** `commit` always re-runs `gate` itself before staging
  anything, even though FILE's own step already ran it — a store that passed gate a minute ago but
  fails it now (a hand-edit mid-run, a race with another session) must not get committed on the
  strength of the earlier pass. What the skill does instead: FAIL, exit 1, nothing staged, nothing
  committed. Report shows the failing `gate` output, same as any other gate failure.

- **The branch has someone else's commits ahead of its upstream.** After this run's commit is made,
  the push gate counts `upstream..HEAD~1`, deliberately excluding this run's new commit. If that
  count is greater than zero, pushing could ship another session's unreviewed work from a shared
  checkout. What the skill does instead: keeps this run's commit, prints `push skipped: branch is
  <N> commit(s) ahead of <upstream> besides this run's commit — push by hand after review`, exits
  0, and leaves the remote unchanged. Review the branch and push by hand if appropriate. A no-
  upstream branch gets the analogous `push skipped: no upstream and branch has prior unpushed
  history — push by hand` result when `HEAD~1` has history.

- **The push fails after the auto-commit succeeds.** A rejected, authentication, network, or
  timed-out `git push` is not rolled back: the commit is already valid local work. What the skill
  does instead: prints `WARNING: committed <sha> but push failed:` followed verbatim by git's
  stderr, exits 2, and leaves the commit in the local branch. The commit stands; push by hand
  (`git push`) after fixing the cause. Push uses `GIT_TERMINAL_PROMPT=0` and a 120-second timeout;
  that stops git's own terminal prompt, but an SSH passphrase or askpass helper can still block
  until the timeout, after which the call fails with exit 2.

- **The worktree is on a detached HEAD.** There is no branch name to push safely. What the skill
  does instead: keeps the commit, prints `push skipped: detached HEAD`, and exits 0. Attach or
  create the intended branch, review the commit, and push by hand.

- **The branch's upstream is a local branch.** Git records this as
  `branch.<name>.remote = .` (for example, after `git branch --set-upstream-to=<local-branch>`),
  so there is no remote destination that this skill can safely push to. What the skill does
  instead: keeps the commit, prints `push skipped: upstream is a local branch`, and exits 0. Set
  a remote upstream, review the commit, and push by hand.

- **No usable remote is configured.** With an upstream, the configured remote is used. Without an
  upstream, the safe fallback is `origin`; when no remotes exist, the skill prints `push skipped:
  no remote configured` and exits 0. If remotes exist but none is named `origin`, it prints `push
  skipped: no origin remote configured` and exits 0. The commit remains local; configure a remote
  and push by hand after review.

- **Auto-commit can't find the baseline it needs.** `commit --run <runid>` reads
  `<git-dir>/reflect/baseline-<runid>.json`; if that file is missing (wrong runid, BEGIN failed,
  or COMMIT is pointed at a different repo) there is nothing to diff against, so `commit` can't
  tell "ours" from "pre-existing" at all. What the skill does instead: FAIL, exit 1, writes
  nothing, names the runid and the path it looked for, and tells the human to commit the
  knowledge-store changes by hand. `--no-auto-commit` itself does not cause this: BEGIN always runs
  under that flag and supplies the run id for a later yes.

- **A git call fails while we're genuinely inside a work tree.** `shutil.which("git") is None`, or
  `git rev-parse --is-inside-work-tree` cleanly reporting "not a work tree," are the ONLY two
  cases this module treats as "nothing to do here." Any OTHER git failure — a timeout, a
  permissions error, `git status` or `git rev-parse --git-path` failing — is a real problem that
  happens to occur inside what IS a work tree, and conflating the two would make BEGIN silently
  skip recording a baseline for a run that will later actually try to commit. What the skill does
  instead: BEGIN prints a `WARNING:` line and exits 1. A BEGIN warning or no-repo means no baseline
  and no run id, so auto-commit is unavailable for this run; REPORT shows `git status --short` of
  the store and says `commit by hand if wanted`, without asking `commit? (run id <runid>)`. COMMIT
  prints `FAIL: git status failed — nothing committed` and exits 1 rather than silently skipping.

- **A repo hook rejects the auto-commit (or `git add` itself partially fails).** `commit` never
  passes `--no-verify` — a repository's own pre-commit/commit-msg hooks run exactly as they would
  for a hand commit, and are allowed to refuse. What the skill does instead: FAIL, exit 1, print
  git's own hook output verbatim, and UNSTAGE exactly the paths this call just staged (`git reset
  -- <paths>`, or `git rm --cached -- <paths>` on a repo with no commits yet, where `reset` has no
  HEAD to reset to) — so a retry starts clean and another session's own staged work, never touched
  by this call either, is left exactly as it was. The baseline snapshot is kept (not deleted) so a
  retry after the hook's objection is fixed can still use the same runid; a human resolves the
  hook's objection and either re-runs `commit --run <runid>` or commits by hand.

- **Pre-existing uncommitted content gets RELOCATED by this run.** BEGIN's snapshot is keyed by
  path, so it can't by itself tell "this run created a new file here" apart from "this run's own
  migrate/filing steps MOVED pre-existing, uncommitted content to a new path" — a rename of the
  shelf itself (`context/` → `knowledge/`), or the handoff merge archiving a root `NEXT-SESSION.md`
  under `_archive/`, are the two real triggers. A pure path-keyed diff would commit the new path as
  "ours" and silently ship someone else's unfinished work under a different name. What the skill
  does instead: `commit` also compares CONTENT — a baseline (non-deleted) path whose current hash
  no longer matches its own baseline hash has been disturbed, and any would-be "ours" path whose
  CURRENT hash matches that disturbed baseline hash is reclassified MIXED (reason "moved") — same
  whole-commit refusal as any other MIXED path, with a message naming it a relocation rather than
  an in-place edit. Report shows both the vanished original path and the new path it apparently
  became.

- **A filename contains `*`, `?`, `[`, or a leading `:`.** Git's default pathspec syntax reads
  those characters as glob/magic syntax rather than literal characters — a file named
  `scripts/a[0-9].py`, passed as a bare pathspec, would ALSO match a `scripts/a1.py` sitting right
  next to it, sweeping in content this run never touched. What the skill does instead: every git
  call this module makes passes the global `--literal-pathspecs` option, so every path is matched
  byte-for-byte, never as a pattern — a filename containing one of those characters commits (or
  stays excluded) based on its own identity alone.

- **Plain `reflect.py index` fails partway through.** Unlike `migrate --yes`/`migrate
  --archive`, the standalone `index` command (outside any migration) writes `INDEX.md` and
  `_index/*.md` directly, with no snapshot/rollback transaction around it — a guard refusal or
  any other failure partway through can leave some of those files regenerated and others not.
  This is accepted, not a defect: every file `index` writes is fully regenerable from the
  entries themselves, so the fix is simply to re-run `python3 reflect.py index`, never to hand-
  edit anything it produced. `gate`'s `index --check` step catches a stale or incomplete result
  before anyone trusts it.
