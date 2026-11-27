---
description: End a session by filing what future sessions need into this project's knowledge store
---

Invoke the `reflect` skill and follow its `SKILL.md` exactly.

Treat this as if the user typed `/reflect` — run the skill's route in order: always snapshot the git
state (`begin`, including with `--no-auto-commit`), detect the knowledge store's dialect (and migrate
to canonical first if it's not already canonical, behind that step's one confirm), distil a bounded
digest of this conversation, file it (worker if the Agent tool is available, inline otherwise),
auto-commit what this run filed (`commit`, scoped to the knowledge store) unless suppressed, safely
push that commit by default, then print the report.
The push pins the new commit's SHA with
`git push --no-follow-tags <remote> <sha>:refs/heads/<target-branch>`; a branch without an upstream
uses `git push --no-follow-tags -u origin <sha>:refs/heads/<branch>`.
Never read the raw transcript. Pass `--no-auto-commit` (alias `--no-commit`) in `$ARGUMENTS` to
suppress only COMMIT; REPORT ends `commit? (run id <runid>)`, and a yes runs `commit --run <runid>`.
Pass `--no-push` to commit but skip the push. If BEGIN warns or finds no usable git repo, there is
no baseline and no run id, so auto-commit is unavailable for this run; REPORT shows `git status
--short` of the store and says `commit by hand if wanted`, without asking for a run id.

Arguments (optional, a focus for the distil phase, e.g. "only the migration stuff"; also accepts
`--no-auto-commit` / `--no-commit` to suppress COMMIT after BEGIN, or `--no-push` to skip its push):
$ARGUMENTS
