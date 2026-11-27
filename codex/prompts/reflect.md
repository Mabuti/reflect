> Invoked via the **/reflect** Codex prompt.
> Source of truth: the reflect skill's `skills/reflect/SKILL.md`.

End this session by filing what future sessions need into this project's knowledge store —
facts, decisions, rules, handoff, re-derivation-killing scripts — deduped, capped, linted, index
regenerated, gate run. Never read the raw transcript. Auto-commits what this run filed,
scoped to the knowledge store and safely pushes that commit by default, unless `--no-auto-commit`
(alias `--no-commit`) or `--no-push` is given in the arguments.

Read `skills/reflect/SKILL.md` from the plugin root (the Codex installation options are in the
`INSTALL.md` **Codex CLI** section) and follow it exactly:

0. **Begin** — always, including when `--no-auto-commit`/`--no-commit` was given, snapshot the git
   state (`reflect.py begin`) before anything else, so a later commit can tell this run's changes
   apart from pre-existing uncommitted edits. Capture its run id.
1. **Detect** the knowledge store's dialect. If it isn't already canonical, migrate first, behind
   that step's one confirm — never write anything before it.
2. **Distil** a bounded digest of this conversation: what's newly true, where work was left, which
   re-derivations a script could replace. Not what was said.
3. **File** the digest into the store — dedupe against the existing index and entry titles, supersede
   rather than overwrite, rewrite the one handoff file, write scripts only where they replace a real
   re-derivation, then lint/re-index/run the store's gate.
4. **Commit** — unless `--no-auto-commit`/`--no-commit` was given (and BEGIN produced a run id), run
   `reflect.py commit --run <runid>` to commit exactly what this run filed into
   the knowledge store (never `git add -A`, never force-push, never a path that was already dirty
   before this run started). A successful commit pushes safely by default; pass `--no-push` to
   suppress it. A gate failure or a path that's dirty both before and during the run blocks the
   commit; the report says so. The permitted push uses
   `git push --no-follow-tags <remote> <sha>:refs/heads/<target-branch>` (or
   `git push --no-follow-tags -u origin <sha>:refs/heads/<branch>` with no upstream) and verifies
   the destination ref. A push failure leaves the commit and reports exit 2.
5. **Report** counts and every file touched, plus the commit's sha and file list when one happened,
   the push result verbatim; when `--no-auto-commit` was given, end with
   `commit? (run id <runid>)` and run that command only after a yes. If BEGIN warned or found no
   usable git repo, there is no baseline and no run id, so auto-commit is unavailable for this run;
   show `git status --short` of the store and say `commit by hand if wanted`, without asking for a
   run id.

Arguments (optional, a focus for the distil phase, e.g. "only the migration stuff"; also accepts
`--no-auto-commit` / `--no-commit` to suppress COMMIT after BEGIN, or `--no-push` to skip its push):
$ARGUMENTS
