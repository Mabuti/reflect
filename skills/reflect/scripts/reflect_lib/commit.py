"""commit — auto-commit and optionally push the knowledge this run filed, and nothing else.

Two subcommands drive this, bracketing a `/reflect` run:

  `reflect.py begin [PATH]`              — snapshot what's ALREADY dirty before anything runs.
  `reflect.py commit --run <runid> [PATH]` — commit only what changed IN SCOPE since that snapshot.

Why a snapshot instead of just diffing the final `git status` against nothing: a workspace that
already has uncommitted edits sitting in it (another session's WIP, a human's half-finished note)
must never be swept into this run's commit, and a path that was ALREADY dirty and gets changed
AGAIN during the run (the baseline hash and the current hash disagree) can't be safely split into
"the old dirty part" and "this run's part" — so that whole commit is refused instead of guessed at.
The same reasoning extends to a path that WASN'T dirty before but whose content turns out to BE
pre-existing dirty content that this run itself relocated (migrate renaming `context/` to
`knowledge/`, or the handoff merge archiving a root `NEXT-SESSION.md` under `_archive/`) — see
"moved pre-existing content" below.

Scope (the only paths this module will ever stage or commit), relative to the TARGET workspace:
  - the shelf dir (`knowledge/` or `context/`), any depth, EXCEPT `<shelf>/_staging/**`
  - `HANDOFF.md`, `CLAUDE.md`, `.gitignore`
  - a newly added path under `scripts/` (untracked at BEGIN and present/added now), any depth;
    tracked script modifications are reported and left uncommitted
  - a DELETED root or known alternate handoff sibling (`HANDOFF-*.md`, `NEXT-SESSION.md`,
    `STATUS_LOG.md`, `SESSION-MEMORY.md`, `sessions/NEXT-SESSION.md`) — deletion only;
    migrate's handoff merge removes these, nothing else should ever touch them

Nothing outside that list is ever staged or committed, no matter how it shows up in `git status`.

Moved pre-existing content: BEGIN's snapshot is keyed by PATH, so it can't by itself catch
pre-existing, uncommitted content that this run's own migrate/filing steps MOVE to a different
path (a rename, or an archive copy) — the new path was never dirty at baseline, so a pure
path-keyed diff would misclassify it as "ours" and commit someone else's unfinished work. COMMIT
guards against this by also comparing CONTENT: every baseline entry's hash (except "deleted") is
checked against the SAME path's hash right now; if a baseline path's content changed since
baseline (edited away, or the file moved/got deleted), its OLD hash is remembered as "moved or
disturbed." A would-be "ours" path whose current content hashes to one of those remembered values
is reclassified MIXED (reason "moved") — same whole-commit refusal as any other MIXED path, with a
message that says pre-existing uncommitted work was moved by this run rather than that it was
edited in place.

Baseline files live at `<per-worktree-git-dir>/reflect/baseline-<runid>.json` — inside the git
dir, never inside the working tree, so they are never themselves a file this module could mistake
for something to commit, and a linked worktree gets its own private copy (`git rev-parse
--git-path` resolves per-worktree, not to the main checkout's `.git`).

Git failure vs. "not a git repo": `shutil.which("git") is None`, or `git rev-parse
--is-inside-work-tree` cleanly reporting "not a work tree" (its ordinary, expected failure mode
outside any repo), are the ONLY two cases this module treats as "nothing to do here" (BEGIN prints
its skip message and exits 0; COMMIT does the same). Any OTHER git failure — a timeout, a
permissions error, `git status` or `git rev-parse --git-path` failing while we ARE inside a work
tree — is a REAL problem, not a no-op: BEGIN prints a warning and exits 1 so the session notices
auto-commit won't work for this run, and COMMIT prints `FAIL: git status failed — nothing
committed` and exits 1 rather than silently skipping.

Pathspec magic: a literal filename can itself contain `*`, `?`, `[`, or a leading `:` — git's
default pathspec syntax would read those as glob/magic syntax instead of literal characters, so
EVERY git call in this module passes the global `--literal-pathspecs` option (even calls that
happen not to take a pathspec right now — one global rule is simpler than reasoning per call about
which future call might).

Stdlib only. Every git call is a `subprocess.run([...])` arg list — never a shell string — and every
path is built with `pathlib`, joined with forward-slash-separated strings exactly as `git status
--porcelain -z` prints them (pathlib accepts `/` as a separator on Windows too).
"""
from __future__ import annotations

import datetime
from difflib import SequenceMatcher
import fnmatch
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from . import common, gate

SKIP_MESSAGE = ("auto-commit unavailable: not a git repo — no baseline/run id; "
                "commit by hand if wanted")
_EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
GIT_ERROR_MESSAGE = "FAIL: git status failed — nothing committed"


# ---------------------------------------------------------------------------
# git plumbing — every call goes through here, never a raw subprocess.run elsewhere in this file
# ---------------------------------------------------------------------------

def _run_git(args: list, cwd: Path, timeout: int = 30, env: Optional[dict] = None,
             text: bool = True):
    """subprocess.run(["git", "--literal-pathspecs", *args], ...) -> CompletedProcess, or None if
    git itself couldn't be invoked (missing binary race, permissions, timeout). Never raises.
    `--literal-pathspecs` is a global option (must precede the subcommand) that turns off git's
    pathspec magic (`:(glob)`, a leading `:`, and treating `*`/`?`/`[` in a path as a glob) — every
    path this module ever passes to git is a LITERAL filename from `git status`'s own output or
    this module's own scope list, never a pattern, and a filename that happens to contain one of
    those characters must be matched exactly, not interpreted."""
    try:
        kwargs = {
            "cwd": str(cwd),
            "capture_output": True,
            "timeout": timeout,
            "env": env,
        }
        if text:
            kwargs.update({"text": True, "encoding": "utf-8", "errors": "replace"})
        return subprocess.run(["git", "--literal-pathspecs", *args], **kwargs)
    except (OSError, subprocess.SubprocessError):
        return None


def _locate_repo(path: Path):
    """(repo_root, status) for `path` — status is one of:
      "not_a_repo" — git is missing, or `path` is cleanly outside any work tree. The ONLY status
                     that means "there is nothing to do here"; repo_root is always None.
      "error"      — git exists and `path` IS (or might be) inside a work tree, but a git call
                     needed to confirm/resolve that failed to even run or returned something this
                     module doesn't understand (a timeout, a permissions error, a corrupt repo).
                     This is a REAL failure, never treated as "no repo"; repo_root is always None.
      "ok"         — repo_root is the work tree's toplevel for `path` (its OWN worktree's
                     toplevel if `path` is inside a linked worktree, never the main checkout's).
    """
    if shutil.which("git") is None:
        return None, "not_a_repo"
    r = _run_git(["rev-parse", "--is-inside-work-tree"], cwd=path)
    if r is None:
        return None, "error"
    if r.returncode != 0:
        # git's ordinary, expected signal that `path` is not inside a work tree at all.
        return None, "not_a_repo"
    if r.stdout.strip() != "true":
        # Ran, exited 0, but didn't say "true" — not a shape this module recognizes; treat as a
        # real problem rather than silently guessing either way.
        return None, "error"
    r2 = _run_git(["rev-parse", "--show-toplevel"], cwd=path)
    if r2 is None or r2.returncode != 0:
        return None, "error"
    return Path(r2.stdout.strip()).resolve(), "ok"


def _git_path_dir(repo_root: Path) -> Optional[Path]:
    """Resolve `<git-dir>/reflect` for the worktree `repo_root` belongs to — PER-WORKTREE,
    via `git rev-parse --git-path`, run with cwd=repo_root (the same worktree `repo_root` was
    derived from, so this can never cross into a different worktree's private git dir). git
    prints this path relative to cwd when it can be, absolute otherwise (e.g. a linked
    worktree's private dir, which lives under the main checkout's `.git/worktrees/<name>/` and
    can't be expressed relative to the worktree's own directory) — `repo_root / <output>`
    handles both: pathlib's `/` replaces the left side entirely when the right side is already
    absolute, the same way os.path.join does."""
    r = _run_git(["rev-parse", "--git-path", "reflect"], cwd=repo_root)
    if r is None or r.returncode != 0:
        return None
    return repo_root / r.stdout.strip()


def _generate_runid() -> str:
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{ts}-{secrets.token_hex(2)}"


def _remove_old_baselines(gdir: Path) -> None:
    """Remove baseline JSON files older than seven days, using a listed directory snapshot."""
    cutoff = datetime.datetime.now(datetime.timezone.utc).timestamp() - (7 * 24 * 60 * 60)
    try:
        candidates = list(gdir.iterdir())
    except OSError:
        return
    for path in candidates:
        if (path.is_symlink() or not path.is_file()
                or not path.name.startswith("baseline-")
                or not path.name.endswith(".json")):
            continue
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            continue


def _sha256_or_deleted(path: Path) -> str:
    """sha256 hex digest of `path`'s current bytes, or the literal string 'deleted' if it's not
    a regular file right now (gone, or never existed) — the ONE way this module records or
    compares a path's content state, at baseline time and at commit time alike."""
    try:
        if path.is_file():
            return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        pass
    return "deleted"


def _status_entries(repo_root: Path):
    """Raw (code, path, orig_or_None) tuples from `git status --porcelain=v1 -z
    --untracked-files=all`, run from the repo TOPLEVEL so every path is repo-root-relative.
    `-z` NUL-delimits records and — the one record shape with a second field — a rename/copy
    entry (either letter of `code` is 'R' or 'C') is TWO NUL-terminated tokens: the current path,
    then the original path, with no arrow and no third separator. Every other code is one token,
    `"XY PATH"` (two status letters, one space, the path). Returns None if the call itself failed
    to run or exited nonzero — the caller decides what that means (this function never has to,
    since by the time it's called `_locate_repo` has already confirmed we ARE inside a work
    tree, so a failure here is always a real error, never "no repo")."""
    r = _run_git(["status", "--porcelain=v1", "-z", "--untracked-files=all"], cwd=repo_root)
    if r is None or r.returncode != 0:
        return None
    tokens = r.stdout.split("\0")
    entries = []
    i, n = 0, len(tokens)
    while i < n:
        tok = tokens[i]
        if tok == "":
            i += 1
            continue
        code, path = tok[:2], tok[3:]
        orig = None
        if "R" in code or "C" in code:
            i += 1
            if i < n:
                orig = tokens[i]
        entries.append((code, path, orig))
        i += 1
    return entries


def _expand_status(entries):
    """Collapse the raw (code, path, orig) tuples into a flat list of (path, kind) pairs, kind in
    {"A", "M", "D"} — the only distinction this module's scope/commit-message logic needs. A
    rename/copy becomes two logical entries: the old path as a deletion, the new path as an add
    (matching what a plain filesystem move — e.g. migrate's shelf rename — looks like to git
    BEFORE anything is staged; staging it ourselves later is what might turn it back into a
    rename in the FINAL commit, which is fine — this module never has to say so)."""
    out = []
    for code, path, orig in entries:
        if orig:
            out.append((orig, "D"))
            out.append((path, "A"))
        elif code == "??" or "A" in code:
            out.append((path, "A"))
        elif "D" in code:
            out.append((path, "D"))
        else:
            out.append((path, "M"))
    return out


# ---------------------------------------------------------------------------
# scope
# ---------------------------------------------------------------------------

def _target_rel(target: Path, repo_root: Path) -> str:
    """`target`'s position relative to `repo_root`, as a posix string, "" if they're the same
    directory."""
    try:
        rel = target.resolve().relative_to(repo_root)
    except ValueError:
        return ""
    s = rel.as_posix()
    return "" if s == "." else s


def _rel_to_target(repo_rel: str, target_rel: str) -> Optional[str]:
    """`repo_rel` (a repo-root-relative posix path from git status) re-expressed relative to the
    target workspace, or None if it isn't under the target at all — a status line for some other
    part of the repo the target doesn't own, always out of scope."""
    if not target_rel:
        return repo_rel
    if repo_rel == target_rel:
        return ""
    prefix = target_rel + "/"
    if repo_rel.startswith(prefix):
        return repo_rel[len(prefix):]
    return None


def _in_scope(rel: str, kind: str) -> bool:
    """True iff `rel` (already target-relative) is one of the paths this module is ever allowed
    to stage or commit — see the module docstring's scope list. `kind` only matters for the root
    handoff siblings, which are in scope ONLY as a deletion (migrate's merge removing them), never
    as an addition or edit."""
    if not rel:
        return False
    parts = rel.split("/")
    if parts[0] in common.SHELF_NAMES:
        # Never knowledge/_staging/** (or context/_staging/**) — the digest staging area, not
        # filed knowledge, even though it isn't gitignored everywhere.
        if len(parts) >= 2 and parts[1] == "_staging":
            return False
        return True
    if rel in ("HANDOFF.md", "CLAUDE.md", ".gitignore"):
        return True
    if parts[0] == "scripts":
        return True
    if kind == "D" and rel in common.HANDOFF_ALTERNATE_PATHS:
        return True
    if len(parts) == 1 and kind == "D":
        for pat in common.HANDOFF_SIBLING_GLOBS:
            if fnmatch.fnmatch(rel, pat):
                return True
    return False


# ---------------------------------------------------------------------------
# begin
# ---------------------------------------------------------------------------

def begin(target: Path) -> int:
    repo_root, status = _locate_repo(target)
    if status == "not_a_repo":
        print(SKIP_MESSAGE)
        return 0
    if status == "error" or repo_root is None:
        print("WARNING: auto-commit unavailable for this run — no baseline/run id; commit by hand "
              "if wanted; could not read this workspace's git state (see any git error above).")
        return 1

    entries = _status_entries(repo_root)
    if entries is None:
        print("WARNING: auto-commit unavailable for this run — no baseline/run id; commit by hand "
              "if wanted; `git status` failed against an otherwise-real git work tree.")
        return 1

    baseline = {}
    for _code, path, orig in entries:
        for p in (path, orig):
            if p is not None and p not in baseline:
                baseline[p] = _sha256_or_deleted(repo_root / p)

    head_r = _run_git(["rev-parse", "HEAD"], cwd=repo_root)
    head = head_r.stdout.strip() if head_r is not None and head_r.returncode == 0 else ""

    gdir = _git_path_dir(repo_root)
    if gdir is None:
        print("WARNING: auto-commit unavailable for this run — no baseline/run id; commit by hand "
              "if wanted; could not resolve this repo's reflect git-path.")
        return 1

    runid = _generate_runid()
    gdir.mkdir(parents=True, exist_ok=True)
    _remove_old_baselines(gdir)
    payload = {
        "runid": runid,
        "repo_root": str(repo_root),
        "head": head,
        "target": str(target.resolve()),
        "baseline": baseline,
    }
    (gdir / f"baseline-{runid}.json").write_text(
        json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    print(f"run: {runid}")
    return 0


# ---------------------------------------------------------------------------
# commit
# ---------------------------------------------------------------------------

def _has_head(repo_root: Path) -> bool:
    r = _run_git(["rev-parse", "-q", "--verify", "HEAD"], cwd=repo_root)
    return r is not None and r.returncode == 0


def _unstage(repo_root: Path, paths: list) -> None:
    """Undo staging `paths` ONLY — used after `git add` partially fails or `git commit` itself
    fails (a rejecting hook, a missing identity), so a retry starts clean and another session's
    own staged work (never touched by the `add` above either) stays exactly as it was. `git reset
    -- <paths>` is what unstages on a repo that HAS a commit; on a brand-new repo with no commits
    yet, `reset` has no HEAD to reset TO, so `git rm --cached` is used instead (every path reaching
    here can only be an ADDITION in that case — nothing could have been tracked-and-deleted before
    the very first commit exists). Best-effort: a failure here is reported by the caller, never
    raised."""
    if _has_head(repo_root):
        _run_git(["reset", "-q", "--", *paths], cwd=repo_root)
    else:
        _run_git(["rm", "--cached", "-q", "--", *paths], cwd=repo_root)


def _scan_commit_paths(repo_root: Path, paths: list) -> bool:
    """Scan every non-deleted path about to be staged without following symlinks."""
    found = False
    for path, kind in paths:
        if kind == "D":
            continue
        full = repo_root / path
        try:
            if full.is_symlink():
                data = os.fsencode(os.readlink(full))
            else:
                size = full.stat().st_size
                if size > common.CREDENTIAL_SCAN_CAP_BYTES:
                    print(common.credential_scan_cap_message(path, size))
                    found = True
                    continue
                data = full.read_bytes()
                if len(data) > common.CREDENTIAL_SCAN_CAP_BYTES:
                    print(common.credential_scan_cap_message(path, len(data)))
                    found = True
                    continue
        except OSError as exc:
            print(f"FAIL: could not read {path} for credential scan ({exc}) — nothing committed")
            found = True
            continue
        for view_name, text in common.scan_views(data):
            seen = set()
            for lineno, label in common.scan_text_for_credentials(text):
                if (lineno, label) in seen:
                    continue
                seen.add((lineno, label))
                view_label = label if view_name == "utf-8" else f"{label}, {view_name} view"
                print(
                    f"FAIL: credential-shaped string in {path}:{lineno} ({view_label}) "
                    "— nothing committed"
                )
                found = True
    return found


def _working_blob_id(repo_root: Path, path: str) -> Optional[str]:
    """Return the repo-native Git blob id of a working-tree path."""
    full = repo_root / path
    try:
        if not (full.is_symlink() or full.is_file()):
            return None
    except OSError:
        return None
    result = _run_git(["hash-object", "--", path], cwd=repo_root)
    if result is None or result.returncode != 0:
        return None
    blob = result.stdout.strip()
    return blob or None


def _working_path_bytes(path: Path) -> Optional[bytes]:
    """Read a working-tree path without following a symlink."""
    try:
        if path.is_symlink():
            return os.fsencode(os.readlink(path))
        if path.is_file():
            return path.read_bytes()
    except OSError:
        pass
    return None


def _head_blob_id(repo_root: Path, path: str) -> Optional[str]:
    result = _run_git(["rev-parse", "--verify", f"HEAD:{path}"], cwd=repo_root)
    if result is None or result.returncode != 0:
        return None
    blob = result.stdout.strip()
    return blob or None


def _head_blob_bytes(repo_root: Path, path: str) -> Optional[bytes]:
    result = _run_git(["cat-file", "blob", f"HEAD:{path}"], cwd=repo_root, text=False)
    if result is None or result.returncode != 0:
        return None
    return result.stdout


def _script_compare_text(data: Optional[bytes]) -> Optional[str]:
    if data is None:
        return None
    return common.scan_views(data[:512 * 1024])[0][1]


def _script_move_pairs(repo_root: Path, target_rel: str, expanded: list, baseline: dict):
    """Find clean HEAD-tracked script deletions that resemble new script paths.

    Exact blob equality catches a real rename. A text similarity check also catches an edited
    rename; low-similarity additions remain eligible as new files.
    """
    deleted_blobs = {}
    added_blobs = {}
    for path, kind in expanded:
        rel = _rel_to_target(path, target_rel)
        if rel is None or not (rel == "scripts" or rel.startswith("scripts/")):
            continue
        if kind == "D":
            blob = _head_blob_id(repo_root, path)
            if blob is not None:
                deleted_blobs[path] = blob
        elif kind == "A":
            blob = _working_blob_id(repo_root, path)
            if blob is not None:
                added_blobs[path] = blob

    pairs = []
    moved_old = set()
    moved_new = set()
    deleted_bytes = {
        path: _head_blob_bytes(repo_root, path)
        for path in deleted_blobs
    }
    added_bytes = {
        path: _working_path_bytes(repo_root / path)
        for path in added_blobs
    }
    deleted_text = {
        path: _script_compare_text(deleted_bytes[path])
        for path in deleted_blobs
    }
    added_text = {
        path: _script_compare_text(added_bytes[path])
        for path in added_blobs
    }
    for old_path, old_blob in sorted(deleted_blobs.items()):
        for new_path, new_blob in sorted(added_blobs.items()):
            # An A path already present in BEGIN is pre-existing WIP; the baseline rule below
            # must report its change as modified, even if its bytes happen to match a deleted
            # clean script.
            if baseline.get(new_path) is not None:
                continue
            if deleted_bytes[old_path] == b"" or (
                deleted_text[old_path] == "" and added_text[new_path] == ""
            ):
                continue
            if old_blob == new_blob:
                ratio = 1.0
            elif deleted_text[old_path] is None or added_text[new_path] is None:
                ratio = 0.0
            else:
                ratio = SequenceMatcher(
                    None, deleted_text[old_path], added_text[new_path]
                ).ratio()
            if ratio >= 0.5:
                pairs.append((old_path, new_path, ratio))
                moved_old.add(old_path)
                moved_new.add(new_path)
    return pairs, moved_old, moved_new


def _would_be_ours_paths(repo_root: Path, target_rel: str, baseline: dict) -> list:
    """List current in-scope paths a HEAD-moved run could have tried to commit."""
    entries = _status_entries(repo_root)
    if entries is None:
        return []
    paths = []
    for path, kind in _expand_status(entries):
        rel = _rel_to_target(path, target_rel)
        if rel is None or not _in_scope(rel, kind):
            continue
        base_val = baseline.get(path)
        if base_val is not None and _sha256_or_deleted(repo_root / path) == base_val:
            continue
        if rel == "scripts" or rel.startswith("scripts/"):
            if base_val is not None or kind != "A":
                continue
        paths.append(path)
    return sorted(set(paths))


def _delete_baseline(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _push_failure(sha: str, detail: str, dry_run: bool) -> int:
    """Report a push-inspection/push failure without ever hiding a committed SHA."""
    if dry_run:
        print(f"would skip push: {detail}")
        return 0
    print(f"WARNING: committed {sha} but push failed:")
    if detail:
        print(detail, end="" if detail.endswith("\n") else "\n")
    return 2


def _push(repo_root: Path, sha: str, dry_run: bool = False, no_push: bool = False) -> int:
    """Push only this run's commit, or report the safe reason it will not be pushed.

    The safety gate deliberately inspects the history before this run's commit. In a dry run no
    commit exists yet, so HEAD is the would-be commit's parent; after a real commit HEAD~1 is that
    same parent. No push command is attempted until branch, upstream/remote, and history checks
    have all completed.
    """
    skip_prefix = "would skip push" if dry_run else "push skipped"

    if no_push:
        print(f"{skip_prefix}: --no-push")
        return 0

    branch_r = _run_git(["symbolic-ref", "--short", "-q", "HEAD"], cwd=repo_root)
    if branch_r is None:
        return _push_failure(sha, "git symbolic-ref could not run", dry_run)
    branch = branch_r.stdout.strip()
    if branch_r.returncode != 0:
        if branch_r.returncode == 1 and not branch:
            print(f"{skip_prefix}: detached HEAD")
            return 0
        detail = branch_r.stderr.strip() or f"git symbolic-ref returned exit {branch_r.returncode}"
        return _push_failure(sha, detail, dry_run)
    if not branch:
        return _push_failure(sha, "git symbolic-ref returned no branch", dry_run)

    # Read the two branch.* values separately. Parsing `@{u}` at the first slash loses remote
    # names such as foo/bar; the config values preserve the remote name and merge branch exactly.
    remote_cfg = _run_git(["config", "--get", f"branch.{branch}.remote"], cwd=repo_root)
    merge_cfg = _run_git(["config", "--get", f"branch.{branch}.merge"], cwd=repo_root)
    if remote_cfg is None or merge_cfg is None:
        return _push_failure(sha, "git config could not read branch upstream", dry_run)
    if remote_cfg.returncode not in (0, 1):
        detail = remote_cfg.stderr.strip() or "git config branch remote returned non-zero"
        return _push_failure(sha, detail, dry_run)
    if merge_cfg.returncode not in (0, 1):
        detail = merge_cfg.stderr.strip() or "git config branch merge returned non-zero"
        return _push_failure(sha, detail, dry_run)

    configured_remote = remote_cfg.stdout.strip() if remote_cfg.returncode == 0 else ""
    configured_merge = merge_cfg.stdout.strip() if merge_cfg.returncode == 0 else ""

    remote = None
    push_branch = branch
    upstream_ref = None
    display_upstream = None
    if configured_remote or configured_merge:
        if not configured_remote or not configured_merge:
            return _push_failure(sha, f"invalid upstream config for branch '{branch}'", dry_run)
        if configured_remote == ".":
            print(f"{skip_prefix}: upstream is a local branch")
            return 0
        if not configured_merge.startswith("refs/heads/"):
            return _push_failure(
                sha,
                f"invalid upstream '{configured_remote}/{configured_merge}'",
                dry_run,
            )
        remote = configured_remote
        push_branch = configured_merge[len("refs/heads/"):]
        if not push_branch:
            return _push_failure(sha, f"invalid upstream '{configured_remote}/{configured_merge}'", dry_run)
        # Use the fully-qualified tracking ref for the safety gate; display the conventional
        # remote/branch spelling in user-facing output.
        upstream_ref = f"refs/remotes/{remote}/{push_branch}"
        display_upstream = f"{remote}/{push_branch}"
    else:
        remotes_r = _run_git(["remote"], cwd=repo_root)
        if remotes_r is None or remotes_r.returncode != 0:
            detail = (remotes_r.stderr.strip() if remotes_r is not None and remotes_r.stderr
                      else "git remote could not run")
            return _push_failure(sha, detail, dry_run)
        remotes = [line.strip() for line in remotes_r.stdout.splitlines() if line.strip()]
        if not remotes:
            print(f"{skip_prefix}: no remote configured")
            return 0
        if "origin" not in remotes:
            print(f"{skip_prefix}: no origin remote configured")
            return 0
        remote = "origin"

    # A dry run has no new commit yet, so the current HEAD is the parent that the hypothetical
    # commit would exclude. A real run has already made the commit, so HEAD~1 is that parent.
    prior_ref = "HEAD" if dry_run else "HEAD~1"
    count_args = ["rev-list", "--count"]
    if upstream_ref:
        count_args.append(f"{upstream_ref}..{prior_ref}")
    else:
        count_args.append(prior_ref)
    count_r = _run_git(count_args, cwd=repo_root)
    if count_r is None:
        return _push_failure(sha, "git rev-list could not run", dry_run)
    if count_r.returncode != 0:
        # A root repository has no HEAD~1 (or, in a dry run, no HEAD at all). That is the one
        # expected zero-history case that may use `git push --no-follow-tags -u origin
        # <sha>:refs/heads/<branch>`.
        verify_r = _run_git(["rev-parse", "--verify", prior_ref], cwd=repo_root)
        if verify_r is not None and verify_r.returncode != 0:
            prior_count = 0
        else:
            detail = count_r.stderr.strip() or "git rev-list returned non-zero"
            return _push_failure(sha, detail, dry_run)
    else:
        try:
            prior_count = int(count_r.stdout.strip() or "0")
        except ValueError:
            return _push_failure(sha, "git rev-list returned an invalid commit count", dry_run)

    if prior_count > 0:
        if upstream_ref:
            reason = (f"branch is {prior_count} commit(s) ahead of {display_upstream} besides this run's "
                      "commit — push by hand after review")
        else:
            reason = "no upstream and branch has prior unpushed history — push by hand"
        print(f"{skip_prefix}: {reason}")
        return 0

    if not dry_run and not sha:
        return _push_failure(sha, "new commit sha is empty", dry_run)

    source = "HEAD" if dry_run else sha
    refspec = f"{source}:refs/heads/{push_branch}"
    push_args = ["push", "--no-follow-tags"]
    if not upstream_ref:
        push_args.append("-u")
    push_args.extend([remote, refspec])
    push_env = os.environ.copy()
    push_env["GIT_TERMINAL_PROMPT"] = "0"

    if dry_run:
        print(f"would push {remote} {refspec}")
        return 0

    push_r = _run_git(push_args, cwd=repo_root, timeout=120, env=push_env)
    if push_r is None:
        return _push_failure(sha, "git push could not run", dry_run)
    if push_r.returncode != 0:
        detail = push_r.stderr or "git push returned non-zero with no stderr"
        return _push_failure(sha, detail, dry_run)

    upstream_note = None
    if not upstream_ref:
        expected_upstream = f"{remote}/{push_branch}"
        upstream_check = _run_git(
            ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], cwd=repo_root)
        if (upstream_check is None or upstream_check.returncode != 0
                or upstream_check.stdout.strip() != expected_upstream):
            # Some Git versions accept a SHA-source refspec with -u but do not record the local
            # upstream. The push already happened; repair only that metadata with a branch-safe
            # separator (the separator is not valid for push refspecs, which is why the refspec
            # itself always uses the full refs/heads/ form above).
            set_upstream_r = _run_git(
                ["branch", f"--set-upstream-to={expected_upstream}", "--", branch],
                cwd=repo_root,
            )
            if set_upstream_r is None or set_upstream_r.returncode != 0:
                detail = (set_upstream_r.stderr.strip()
                          if set_upstream_r is not None and set_upstream_r.stderr
                          else "git branch --set-upstream-to could not run")
                upstream_note = f"note: could not record upstream ({' '.join(detail.split())})"

    # A zero exit only means git accepted the push operation. Confirm the exact destination ref
    # now points at this run's immutable SHA; a stale/missing remote-tracking ref gets an
    # authoritative ls-remote check against the remote itself.
    tracking_ref = f"refs/remotes/{remote}/{push_branch}"
    tracking_r = _run_git(["rev-parse", "--verify", tracking_ref], cwd=repo_root)
    if tracking_r is not None and tracking_r.returncode == 0 and tracking_r.stdout.strip() == sha:
        print(f"pushed to {remote} {push_branch}")
        if upstream_note:
            print(upstream_note)
        return 0

    push_url_r = _run_git(["remote", "get-url", "--push", remote], cwd=repo_root)
    if push_url_r is None or push_url_r.returncode != 0:
        if push_url_r is None:
            detail = "git remote get-url --push could not run"
        else:
            detail = (push_url_r.stderr.strip()
                      or f"git remote get-url --push returned exit {push_url_r.returncode}")
        return _push_failure(sha, f"remote verification could not run: {detail}", dry_run)
    push_url = push_url_r.stdout.strip()
    if not push_url:
        return _push_failure(
            sha,
            "remote verification could not run: git remote get-url --push returned no URL",
            dry_run,
        )

    remote_ref = f"refs/heads/{push_branch}"
    remote_r = _run_git(
        ["ls-remote", push_url, remote_ref], cwd=repo_root, timeout=120, env=push_env)
    if remote_r is None or remote_r.returncode != 0:
        if remote_r is None:
            detail = "git ls-remote could not run"
        else:
            detail = (remote_r.stderr.strip()
                      or f"git ls-remote returned exit {remote_r.returncode}")
        return _push_failure(sha, f"remote verification could not run: {detail}", dry_run)
    if remote_r.returncode == 0:
        for line in remote_r.stdout.splitlines():
            fields = line.split()
            if len(fields) >= 2 and fields[0] == sha and fields[1] == remote_ref:
                update_ref_r = _run_git(
                    ["update-ref", "--no-deref", tracking_ref, sha], cwd=repo_root)
                if update_ref_r is None or update_ref_r.returncode != 0:
                    if update_ref_r is None:
                        detail = "git update-ref could not run"
                    else:
                        detail = (update_ref_r.stderr.strip()
                                  or f"git update-ref returned exit {update_ref_r.returncode}")
                    return _push_failure(
                        sha,
                        f"remote verified but tracking ref repair failed: {detail}",
                        dry_run,
                    )
                print(f"pushed to {remote} {push_branch}")
                if upstream_note:
                    print(upstream_note)
                return 0

    return _push_failure(
        sha,
        f"remote verification failed: {remote} refs/heads/{push_branch} is not {sha}",
        dry_run,
    )

def commit(target: Path, runid: str, dry_run: bool = False, no_push: bool = False) -> int:
    repo_root, status = _locate_repo(target)
    if status == "not_a_repo":
        print(SKIP_MESSAGE)
        return 0
    if status == "error" or repo_root is None:
        print(GIT_ERROR_MESSAGE)
        return 1

    gdir = _git_path_dir(repo_root)
    if gdir is None:
        print("FAIL: could not resolve this repo's reflect git-path — commit by hand")
        return 1
    bpath = gdir / f"baseline-{runid}.json"
    if not bpath.is_file():
        print(f"FAIL: no baseline found for run '{runid}' ({bpath}) — `reflect.py begin` either "
              f"never ran or ran against a different repo; commit the knowledge-store changes by "
              f"hand")
        return 1
    try:
        payload = json.loads(bpath.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"FAIL: could not read baseline {bpath}: {exc} — commit by hand")
        return 1
    resolved_target = str(target.resolve())
    if (payload.get("repo_root") != str(repo_root)
            or payload.get("target") != resolved_target):
        print("FAIL: baseline was recorded for a different repo/target")
        return 1
    baseline_head = payload.get("head", "") or ""
    head_r = _run_git(["rev-parse", "HEAD"], cwd=repo_root)
    current_head = (head_r.stdout.strip()
                    if head_r is not None and head_r.returncode == 0 else "")
    if current_head != baseline_head:
        baseline = payload.get("baseline") or {}
        would_be_ours = _would_be_ours_paths(
            repo_root, _target_rel(target, repo_root), baseline)
        print(f"FAIL: HEAD moved since begin ({baseline_head} → {current_head}) — nothing "
              "committed; commit by hand: git add -- <the listed paths> && git commit")
        print("would-be-ours paths:")
        for path in would_be_ours:
            print(f"  {path}")
        if not would_be_ours:
            print("  (none detected; inspect git status --short)")
        return 1
    baseline = payload.get("baseline") or {}

    # Gate first, before anything else — a failing gate means the store itself isn't trustworthy
    # yet, independent of how clean the git state looks.
    if gate.run(target) != 0:
        print("FAIL: gate failed — nothing committed")
        return 1

    entries = _status_entries(repo_root)
    if entries is None:
        print(GIT_ERROR_MESSAGE)
        return 1
    expanded = _expand_status(entries)

    target_rel = _target_rel(target, repo_root)

    # Cache every hash this run computes against the CURRENT tree — begin's baseline snapshot and
    # this pass both need "what does path P hash to right now", and a path can be asked about more
    # than once (once for its own classification, once as someone else's "did this baseline path
    # move" check).
    now_cache: dict = {}

    def now_hash(p: str) -> str:
        if p not in now_cache:
            now_cache[p] = _sha256_or_deleted(repo_root / p)
        return now_cache[p]

    # Moved pre-existing content (see module docstring): a baseline path whose CURRENT hash no
    # longer matches its OWN baseline hash has been edited away, deleted, or moved elsewhere by
    # this run (or, rarely, by someone else mid-run) — remember its ORIGINAL hash so a brand-new
    # "ours" candidate that happens to hash to the same content gets caught below, instead of
    # committing someone else's unfinished work under a new name. Empty content is never a
    # fingerprint: every empty file hashes the same, so a pre-existing empty file going away
    # would otherwise flag any new empty file (an `__init__.py`) as "moved".
    moved_hashes = set()
    for p, val in baseline.items():
        if val not in ("deleted", _EMPTY_SHA256) and now_hash(p) != val:
            moved_hashes.add(val)

    moved_script_pairs, moved_script_old, moved_script_new = _script_move_pairs(
        repo_root, target_rel, expanded, baseline)
    ours, pre_existing, mixed = [], [], []
    left_moved, left_deleted, left_modified = [], [], []
    seen = set()
    for path, kind in expanded:
        if path in seen:
            continue
        seen.add(path)
        rel = _rel_to_target(path, target_rel)
        if rel is None or not _in_scope(rel, kind):
            continue
        if rel == "scripts" or rel.startswith("scripts/"):
            if path in moved_script_old or path in moved_script_new:
                continue
            base_val = baseline.get(path)
            if base_val is not None and now_hash(path) != base_val:
                left_modified.append((path, kind))
                continue
            if kind == "M":
                left_modified.append((path, kind))
                continue
            if kind == "D":
                left_deleted.append((path, kind))
                continue
            if kind != "A":
                continue
        base_val = baseline.get(path)
        if base_val is None:
            if kind != "D" and now_hash(path) in moved_hashes:
                mixed.append((path, kind, "moved"))
            else:
                ours.append((path, kind))
        else:
            if now_hash(path) == base_val:
                pre_existing.append((path, kind))
            else:
                mixed.append((path, kind, "changed"))

    for old_path, new_path, ratio in moved_script_pairs:
        left_moved.extend([(old_path, "D", ratio, new_path), (new_path, "A", ratio, old_path)])

    if mixed:
        changed = sorted((p, k) for p, k, r in mixed if r == "changed")
        moved = sorted((p, k) for p, k, r in mixed if r == "moved")
        print("FAIL: refusing the whole commit — nothing staged, nothing committed:")
        if changed:
            print("  already dirty before this run AND changed again during it (review and "
                  "commit by hand):")
            for p, k in changed:
                print(f"    {k} {p}")
        if moved:
            print("  pre-existing uncommitted work was MOVED by this run (review and commit by "
                  "hand — this run's migrate/filing steps relocated content that was already "
                  "sitting dirty before it started):")
            for p, k in moved:
                print(f"    {k} {p}")
        return 1

    if pre_existing:
        print("left uncommitted (was already dirty before /reflect):")
        for p, k in sorted(pre_existing):
            print(f"  {k} {p}")

    if left_modified:
        print("left uncommitted (modified during run, not created by it):")
        for p, k in sorted(left_modified):
            print(f"  {k} {p}")

    if left_moved:
        print("left uncommitted (moved during run, not created by it):")
        for p, k, ratio, counterpart in sorted(set(left_moved)):
            print(f"  {k} {p} (ratio={ratio:.3f} with {counterpart})")

    if left_deleted:
        print("left uncommitted (deleted during run):")
        for p, k in sorted(left_deleted):
            print(f"  {k} {p}")

    if not ours:
        print("auto-commit: nothing to commit")
        _delete_baseline(bpath)
        return 0

    ours_sorted = sorted(ours)

    if _scan_commit_paths(repo_root, ours_sorted):
        return 1

    if dry_run:
        print("auto-commit --dry-run: would commit:")
        for p, k in ours_sorted:
            print(f"  {k} {p}")
        return _push(repo_root, sha="", dry_run=True, no_push=no_push)

    subject = f"reflect: file knowledge ({len(ours_sorted)} files)"
    body = "\n".join(f"{k} {p}" for p, k in ours_sorted)
    message = f"{subject}\n\n{body}\n"

    paths_arg = [p for p, _k in ours_sorted]
    add_r = _run_git(["add", "-A", "--", *paths_arg], cwd=repo_root)
    if add_r is None or add_r.returncode != 0:
        out = (add_r.stdout + add_r.stderr) if add_r is not None else "(git add could not run)"
        _unstage(repo_root, paths_arg)
        print(f"FAIL: git add failed, staging rolled back, nothing committed:\n{out}")
        return 1

    msg_fd, msg_path = tempfile.mkstemp(prefix="reflect-commit-", suffix=".txt")
    try:
        with os.fdopen(msg_fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(message)
        # Never --no-verify — repo hooks run exactly as a hand commit would. --only commits
        # EXACTLY these paths' current (just-staged) content, regardless of anything else
        # sitting in the index for other paths, so another session's own staged work is never
        # swept in.
        commit_r = _run_git(["commit", "-F", msg_path, "--only", "--", *paths_arg], cwd=repo_root)
    finally:
        try:
            os.remove(msg_path)
        except OSError:
            pass

    if commit_r is None or commit_r.returncode != 0:
        out = ((commit_r.stdout + commit_r.stderr) if commit_r is not None
               else "(git commit could not run)")
        _unstage(repo_root, paths_arg)
        print(f"FAIL: git commit failed, staging rolled back (baseline kept for a retry):\n{out}")
        return 1

    sha_r = _run_git(["rev-parse", "HEAD"], cwd=repo_root)
    if sha_r is None or sha_r.returncode != 0 or not sha_r.stdout.strip():
        print("WARNING: committed but could not read the new sha; push skipped — push by hand")
        for p, k in ours_sorted:
            print(f"  {k} {p}")
        try:
            bpath.unlink()
        except OSError:
            pass
        return 2
    sha = sha_r.stdout.strip()
    print(f"committed {sha}")
    for p, k in ours_sorted:
        print(f"  {k} {p}")

    push_rc = _push(repo_root, sha=sha, no_push=no_push)

    try:
        bpath.unlink()
    except OSError:
        pass

    return push_rc
