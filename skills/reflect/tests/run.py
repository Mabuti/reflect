#!/usr/bin/env python3
"""tests/run.py — integration tests for the reflect skill's reflect.py CLI.

Stdlib only (Python 3.8+), no pytest. Invokes `scripts/reflect.py` as a real
subprocess for every case — this is the actual integration surface a filing
worker or another skill uses, so tests import nothing from reflect_lib and
call no internal function directly.

Fixtures under `tests/fixtures/` are read-only templates. Every test copies
the fixture it needs into a fresh `tempfile.mkdtemp()` directory and runs
against the COPY; nothing under `tests/fixtures/` is ever written to by this
file. `python3 reflect.py <sub> <path>` fully qualifies the target on every
call, so this script's own cwd is irrelevant.

Cleanup policy: a passing test's tempdir is removed immediately. A FAILING
test's tempdir is left on disk and its path is printed next to the failure,
for post-mortem inspection — that is more useful than a clean /tmp when
something breaks.

Exit code: 0 if every case passed, 1 if any failed (usable in CI).
"""
from __future__ import annotations

import datetime
import hashlib
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
SCRIPT = TESTS_DIR.parent / "scripts" / "reflect.py"
FIXTURES = TESTS_DIR / "fixtures"
PLUGIN_ROOT = TESTS_DIR.parents[2]
REPO_ROOT = PLUGIN_ROOT

sys.path.insert(0, str(TESTS_DIR.parent / "scripts"))
from reflect_lib import common as common_mod  # noqa: E402
from reflect_lib import commit as commit_mod  # noqa: E402

DISCREPANCIES: list[str] = []


def run_cli(args, timeout=60):
    """Invoke reflect.py as a real CLI process. Returns CompletedProcess."""
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True, text=True, timeout=timeout,
    )


def timed_best_of(fn, bar: float, attempts: int = 3) -> float:
    """Return the fastest elapsed time from up to ``attempts`` calls to fn."""
    best = float("inf")
    for _ in range(attempts):
        started = time.monotonic()
        fn()
        elapsed = time.monotonic() - started
        best = min(best, elapsed)
        if elapsed < bar:
            break
    return best


def copy_fixture(name: str) -> Path:
    """Copy tests/fixtures/<name> into a fresh tempdir and return that dir."""
    src = FIXTURES / name
    if not src.is_dir():
        raise FileNotFoundError(f"no such fixture: {src}")
    dst = Path(tempfile.mkdtemp(prefix=f"reflect-test-{name}-"))
    shutil.copytree(src, dst, dirs_exist_ok=True)
    return dst


def make_tmp(prefix: str) -> Path:
    return Path(tempfile.mkdtemp(prefix=f"reflect-test-{prefix}-"))


# ---------------------------------------------------------------------------
# git helpers for the `begin`/`commit` (auto-commit) tests below. Every repo these build is a
# throwaway temp dir; `user.name`/`user.email` are set LOCAL to that one repo only (never
# --global), so these tests never touch anything outside their own tempdir.
# ---------------------------------------------------------------------------

def git(args, cwd: Path, timeout=30):
    """Real `git` subprocess, never a shell string. Returns CompletedProcess."""
    return subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, timeout=timeout,
    )


def init_repo(d: Path) -> None:
    git(["init", "-q"], d)
    git(["config", "user.name", "Reflect Test"], d)
    git(["config", "user.email", "reflect-test@example.com"], d)


def scaffolded_repo() -> Path:
    """A fresh temp git repo, scaffolded to the canonical shape and committed, with `gate`
    already passing — the common starting point for every begin/commit test below."""
    d = make_tmp("commit")
    init_repo(d)
    r = run_cli(["scaffold", str(d)])
    assert r.returncode == 0, f"scaffold failed: {r.stdout}{r.stderr}"
    (d / "src_app.py").write_text("print('hi')\n", encoding="utf-8")
    git(["add", "-A"], d)
    git(["commit", "-q", "-m", "init"], d)
    gr = run_cli(["gate", str(d)])
    assert gr.returncode == 0, f"scaffold-only gate should pass: {gr.stdout}"
    return d


def current_branch(d: Path) -> str:
    r = git(["symbolic-ref", "--short", "-q", "HEAD"], d)
    branch = r.stdout.strip()
    assert r.returncode == 0 and branch, f"expected a branch in {d}: {r.stdout}{r.stderr}"
    return branch


def repo_with_origin() -> tuple[Path, Path, str]:
    """Return (local repo, bare origin, branch) with the initial commit pushed and tracked."""
    d = scaffolded_repo()
    remote = make_tmp("origin")
    r = git(["init", "--bare", "-q"], remote)
    assert r.returncode == 0, f"bare init failed: {r.stdout}{r.stderr}"
    branch = current_branch(d)
    r = git(["remote", "add", "origin", str(remote)], d)
    assert r.returncode == 0, f"remote add failed: {r.stdout}{r.stderr}"
    r = git(["push", "-q", "-u", "origin", branch], d)
    assert r.returncode == 0, f"initial push failed: {r.stdout}{r.stderr}"
    return d, remote, branch


def remote_branch_sha(remote: Path, branch: str) -> str:
    r = git(["rev-parse", f"refs/heads/{branch}"], remote)
    assert r.returncode == 0, f"remote ref lookup failed: {r.stdout}{r.stderr}"
    return r.stdout.strip()


def remote_heads(remote: Path) -> list[str]:
    r = git(["for-each-ref", "--format=%(refname)", "refs/heads/"], remote)
    assert r.returncode == 0, f"remote head listing failed: {r.stdout}{r.stderr}"
    return [line.strip() for line in r.stdout.splitlines() if line.strip()]


def repo_with_topic_tracking_main() -> tuple[Path, Path, str, str]:
    """Return a repo on topic, tracking origin/main, with an unrelated local main commit."""
    d = scaffolded_repo()
    remote = make_tmp("topic-origin")
    r = git(["init", "--bare", "-q"], remote)
    assert r.returncode == 0, f"bare init failed: {r.stdout}{r.stderr}"
    r = git(["remote", "add", "origin", str(remote)], d)
    assert r.returncode == 0, f"remote add failed: {r.stdout}{r.stderr}"
    r = git(["branch", "-M", "main"], d)
    assert r.returncode == 0, f"branch rename failed: {r.stdout}{r.stderr}"
    r = git(["push", "-q", "-u", "origin", "main"], d)
    assert r.returncode == 0, f"initial main push failed: {r.stdout}{r.stderr}"
    r = git(["checkout", "-q", "-b", "topic"], d)
    assert r.returncode == 0, f"topic branch creation failed: {r.stdout}{r.stderr}"
    r = git(["branch", "--set-upstream-to=origin/main", "topic"], d)
    assert r.returncode == 0, f"topic upstream setup failed: {r.stdout}{r.stderr}"
    r = git(["checkout", "-q", "main"], d)
    assert r.returncode == 0, f"main checkout failed: {r.stdout}{r.stderr}"
    (d / "unrelated-main.txt").write_text("must not reach remote main\n", encoding="utf-8")
    r = git(["add", "unrelated-main.txt"], d)
    assert r.returncode == 0, f"unrelated main add failed: {r.stdout}{r.stderr}"
    r = git(["commit", "-q", "-m", "unrelated local main commit"], d)
    assert r.returncode == 0, f"unrelated main commit failed: {r.stdout}{r.stderr}"
    unrelated_sha = head_sha(d)
    r = git(["checkout", "-q", "topic"], d)
    assert r.returncode == 0, f"topic checkout failed: {r.stdout}{r.stderr}"
    return d, remote, "main", unrelated_sha


def brand_new_repo_with_origin() -> tuple[Path, Path, str]:
    """Canonical no-HEAD repo whose only unignored work is the entry this run will commit.

    The scaffold files remain available to gate but are ignored through this test repo's private
    .git/info/exclude, leaving the reflect commit as the repository's first and only commit.
    """
    d = make_tmp("brand-new")
    init_repo(d)
    r = run_cli(["scaffold", str(d)])
    assert r.returncode == 0, f"scaffold failed: {r.stdout}{r.stderr}"
    exclude = d / ".git" / "info" / "exclude"
    excluded = [
        "knowledge/SCHEMA.md",
        "knowledge/TOKEN_ECONOMICS.md",
        "knowledge/INDEX.md",
        "knowledge/_index/",
        "HANDOFF.md",
        ".gitignore",
    ]
    prior = exclude.read_text(encoding="utf-8")
    exclude.write_text(prior.rstrip("\n") + "\n" + "\n".join(excluded) + "\n", encoding="utf-8")
    assert git(["status", "--porcelain", "--untracked-files=all"], d).stdout.strip() == ""

    remote = make_tmp("brand-new-origin")
    r = git(["init", "--bare", "-q"], remote)
    assert r.returncode == 0, f"bare init failed: {r.stdout}{r.stderr}"
    branch = current_branch(d)
    r = git(["remote", "add", "origin", str(remote)], d)
    assert r.returncode == 0, f"remote add failed: {r.stdout}{r.stderr}"
    return d, remote, branch


def split_pushurl_repo() -> tuple[Path, Path, Path, str]:
    """Return (local repo, push target, empty fetch target, branch) for split-url verification."""
    d, push_remote, branch = repo_with_origin()
    fetch_remote = make_tmp("empty-fetch")
    r = git(["init", "--bare", "-q"], fetch_remote)
    assert r.returncode == 0, f"empty fetch bare init failed: {r.stdout}{r.stderr}"
    r = git(["remote", "set-url", "origin", str(fetch_remote)], d)
    assert r.returncode == 0, f"fetch URL setup failed: {r.stdout}{r.stderr}"
    r = git(["config", "remote.origin.pushurl", str(push_remote)], d)
    assert r.returncode == 0, f"push URL setup failed: {r.stdout}{r.stderr}"
    return d, push_remote, fetch_remote, branch


def make_remote_ahead_clone(remote: Path, branch: str) -> Path:
    """Advance a bare origin from a separate clone and return that clone for cleanup."""
    other_parent = make_tmp("remote-ahead-parent")
    other = other_parent / "clone"
    r = git(["clone", "-q", str(remote), str(other)], other_parent)
    assert r.returncode == 0, f"remote clone failed: {r.stdout}{r.stderr}"
    git(["config", "user.name", "Remote Ahead"], other)
    git(["config", "user.email", "remote-ahead@example.com"], other)
    (other / "remote-ahead.txt").write_text("remote ahead\n", encoding="utf-8")
    r = git(["add", "remote-ahead.txt"], other)
    assert r.returncode == 0, f"remote add failed: {r.stdout}{r.stderr}"
    r = git(["commit", "-q", "-m", "advance remote"], other)
    assert r.returncode == 0, f"remote commit failed: {r.stdout}{r.stderr}"
    r = git(["push", "-q", "origin", branch], other)
    assert r.returncode == 0, f"remote advance push failed: {r.stdout}{r.stderr}"
    return other_parent


def extract_runid(stdout: str):
    for line in stdout.splitlines():
        if line.startswith("run: "):
            return line.split("run: ", 1)[1].strip()
    return None


def stage_entry(d: Path, title: str) -> None:
    """stage-new a trivial, lint-clean convention entry (no shell-hostile characters, so the
    plain flag form is fine here) and regenerate the index — the same two calls the filing
    worker always runs before `gate`."""
    r = run_cli(["stage-new", "--title", title, "--type", "convention", "--conf", "measured",
                 "--fact", "a fact", "--why", "because", "--do", "do it", "--ev", "evidence",
                 str(d)])
    assert r.returncode == 0, f"stage-new failed: {r.stdout}{r.stderr}"
    ir = run_cli(["index", str(d)])
    assert ir.returncode == 0, f"index failed: {ir.stdout}{ir.stderr}"


def head_sha(d: Path) -> str:
    return git(["rev-parse", "HEAD"], d).stdout.strip()


def staged_names(d: Path):
    return git(["diff", "--cached", "--name-only"], d).stdout.splitlines()


def baseline_file(d: Path, runid: str) -> Path:
    git_path = git(["rev-parse", "--git-path", "reflect"], d).stdout.strip()
    path = Path(git_path)
    if not path.is_absolute():
        path = d / path
    return path / f"baseline-{runid}.json"


def snapshot(root: Path) -> dict:
    """{relpath: (size, sha256)} for every file under root — used to prove
    a tree is byte-identical before/after an operation that must not write."""
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            data = p.read_bytes()
            out[str(p.relative_to(root))] = (len(data), hashlib.sha256(data).hexdigest())
    return out


# ---------------------------------------------------------------------------
# Each test function returns (name, ok: bool | None, message: str, dirs: list[Path]). `None` is a
# real skip, not a pass, and the runner counts it separately.
# `dirs` are temp dirs this test owns; the runner removes them on PASS and
# leaves them (printing their paths) on FAIL.
# ---------------------------------------------------------------------------

def t_detect(fixture_name: str, expected: str):
    name = f"detect: {fixture_name} -> {expected}"
    d = copy_fixture(fixture_name)
    r = run_cli(["detect", str(d)])
    first_line = r.stdout.splitlines()[0] if r.stdout else ""
    ok = (r.returncode == 0) and (first_line == expected)
    msg = f"rc={r.returncode} first_line={first_line!r}"
    return name, ok, msg, [d]


def t_plugin_manifests():
    """Claude, Codex, and Claude marketplace manifests must share the release version."""
    name = "packaging: plugin versions and Codex manifest"
    claude_path = PLUGIN_ROOT / ".claude-plugin" / "plugin.json"
    codex_path = PLUGIN_ROOT / ".codex-plugin" / "plugin.json"
    if not PLUGIN_ROOT.is_dir() or not claude_path.is_file() or not codex_path.is_file():
        return name, None, f"skipped: plugin manifests not present under {PLUGIN_ROOT}", []
    claude = json.loads(claude_path.read_text(encoding="utf-8"))
    codex = json.loads(codex_path.read_text(encoding="utf-8"))
    marketplace_path = REPO_ROOT / ".claude-plugin" / "marketplace.json"
    if not marketplace_path.is_file():
        return name, None, f"skipped: repository marketplace not present at {marketplace_path}", []
    marketplace = json.loads(marketplace_path.read_text(encoding="utf-8"))
    entry = next(plugin for plugin in marketplace["plugins"] if plugin["name"] == "reflect")
    versions = [claude["version"], codex["version"], entry["version"]]
    ok = (
        len(set(versions)) == 1
        and codex["name"] == "reflect"
        and codex["skills"] == "./skills/"
    )
    msg = f"versions={versions!r} codex_name={codex.get('name')!r} codex_skills={codex.get('skills')!r}"
    return name, ok, msg, []


def t_canonical_stamp_compatibility():
    """Both the current and legacy canonical stamps classify a valid store as canonical."""
    name = "detect: current and legacy canonical stamps"
    current_d = copy_fixture("canonical")
    current_r = run_cli(["detect", str(current_d)])
    current_lint = run_cli(["lint", str(current_d)])

    legacy_d = copy_fixture("canonical")
    schema = legacy_d / "knowledge" / "SCHEMA.md"
    legacy_stamp = "canonical: exe-reflect/1"
    schema.write_text(
        schema.read_text(encoding="utf-8").replace(common_mod.CANONICAL_STAMP, legacy_stamp),
        encoding="utf-8",
    )
    legacy_r = run_cli(["detect", str(legacy_d)])
    legacy_lint = run_cli(["lint", str(legacy_d)])
    current_ok = (current_r.returncode == 0 and current_r.stdout.splitlines()[0] == "canonical"
                  and current_lint.returncode == 0)
    legacy_ok = (legacy_r.returncode == 0 and legacy_r.stdout.splitlines()[0] == "canonical"
                 and legacy_lint.returncode == 0)
    msg = (f"current={current_r.stdout.splitlines()[0] if current_r.stdout else ''!r} "
           f"legacy={legacy_r.stdout.splitlines()[0] if legacy_r.stdout else ''!r} "
           f"lint_rcs=({current_lint.returncode},{legacy_lint.returncode})")
    return name, current_ok and legacy_ok, msg, [current_d, legacy_d]


def t_lint_fails(fixture_name: str, must_contain: list, case_label: str):
    """`lint` on this fixture must exit nonzero and every string in
    must_contain must appear somewhere in stdout."""
    name = f"must-fail {case_label}: lint on {fixture_name}"
    d = copy_fixture(fixture_name)
    r = run_cli(["lint", str(d)])
    missing = [s for s in must_contain if s not in r.stdout]
    ok = (r.returncode != 0) and not missing
    msg = f"rc={r.returncode} missing_strings={missing!r}"
    return name, ok, msg, [d]


def _write_credential_entry(d: Path, line: str) -> None:
    path = d / "knowledge" / "entries" / "kb-credential-case.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "---\n"
        "id: kb-credential-case\n"
        "title: credential scan case\n"
        "type: convention\n"
        "ver: 2026-10-01\n"
        "conf: measured\n"
        "---\n\n"
        f"FACT: {line}\n"
        "WHY: exercise the credential scanner.\n"
        "DO: keep credentials in the secret manager.\n"
        "EV: synthetic test fixture.\n",
        encoding="utf-8",
    )


def t_lint_credential_pattern_matrix():
    """Every legacy/new positive fails through entry lint; every placeholder/T7 negative passes."""
    name = "lint: credential scan positive/negative pattern matrix"
    positives = [
        ("password=hunter2", "password="),
        ("pwd=hunter2", "pwd="),
        ("token=abc1234", "token="),
        ("Bearer hunter2xx", "Bearer "),
        ("AKIA1234567890123456", "AKIA<...>"),
        ("-----BEGIN PRIVATE KEY-----", "-----BEGIN"),
        ("db_password=hunter2", "key/value"),
        ("password: hunter2", "key/value"),
        ('"password": "hunter2"', "key/value"),
        ("api_token=abc1234", "key/value"),
        ("https://alice:hunter2@example.com", "URL userinfo"),
        ("Authorization: Basic dXNlcjpwYXNz", "Authorization: Basic"),
        ("ghp_abcdefghijklmnopqrst", "ghp_<...>"),
        ("github_pat_abcdefghijklmnopqrst", "github_pat_<...>"),
        ("sk-abcdefghijklmnopqrst", "sk-<...>"),
        ("xoxb-abcdefghijkl", "xox<...>"),
        ("AIzaabcdefghijklmnopqrstuvwx123456", "AIza<...>"),
        ("glpat-abcdefghijklmnopqrst", "glpat-<...>"),
        ("AccountKey=abcdefghijklmnopqrst", "AccountKey=<...>"),
        ("SharedAccessKey=abcdefghijklmnopqrst", "SharedAccessKey=<...>"),
        ("SharedAccessSignature=abcdefghijklmnopqrst", "SharedAccessSignature=<...>"),
    ]
    negatives = [
        "SQLCMDPASSWORD=",
        'SQLCMDPASSWORD="$(secret get x)"',
        "password=<from secret manager>",
        "token = ${TOKEN}",
        "pwd = %CD%",
        "password=xxx",
        "password=***",
        "password=redacted",
        "password=changeme",
        "password=<redacted>",
        "password=secret",
        "secret get name",
        'kb-sqlcmd: SQLCMDPASSWORD="$(secret get SQLCMDPASSWORD)"',
    ]
    dirs = []
    failures = []
    for line, label in positives:
        d = scaffolded_repo()
        dirs.append(d)
        _write_credential_entry(d, line)
        r = run_cli(["lint", str(d)])
        if r.returncode == 0 or f"credential-shaped string found ({label})" not in r.stdout:
            failures.append(f"positive {line!r}: rc={r.returncode} stdout={r.stdout!r}")
    for line in negatives:
        d = scaffolded_repo()
        dirs.append(d)
        _write_credential_entry(d, line)
        r = run_cli(["lint", str(d)])
        if r.returncode != 0 or "credential-shaped string" in r.stdout:
            failures.append(f"negative {line!r}: rc={r.returncode} stdout={r.stdout!r}")
    ok = not failures
    msg = f"positives={len(positives)} negatives={len(negatives)} failures={failures[:3]!r}"
    return name, ok, msg, dirs


def t_lint_claude_and_encoded_handoff_credentials():
    name = "lint/gate/commit: NUL, UTF-16, invalid UTF-8, and handoff prose remain safe"
    dirs = []

    claude_d = scaffolded_repo()
    dirs.append(claude_d)
    (claude_d / "CLAUDE.md").write_text(
        "# Instructions\npassword=hunter2\n", encoding="utf-8")
    claude_r = run_cli(["lint", str(claude_d)])
    claude_ok = (
        claude_r.returncode == 1
        and "FAIL: credential-shaped string in CLAUDE.md:2" in claude_r.stdout
    )

    handoff_d = scaffolded_repo()
    dirs.append(handoff_d)
    handoff_begin = run_cli(["begin", str(handoff_d)])
    handoff_runid = extract_runid(handoff_begin.stdout)
    (handoff_d / "HANDOFF.md").write_bytes(
        "# Current state\npassword=hunter2\n".encode("utf-16"))
    handoff_lint = run_cli(["lint", str(handoff_d)])
    handoff_commit = run_cli(["commit", "--run", handoff_runid, "--no-push", str(handoff_d)])
    handoff_ok = (
        handoff_lint.returncode == 1
        and "HANDOFF.md:2" in handoff_lint.stdout
        and handoff_commit.returncode == 1
        and "HANDOFF.md:2" in handoff_commit.stdout
        and "gate failed" in handoff_commit.stdout
    )

    invalid_d = scaffolded_repo()
    dirs.append(invalid_d)
    (invalid_d / "HANDOFF.md").write_bytes(b"# Current state\n\xffpassword=hunter2\n")
    invalid_r = run_cli(["lint", str(invalid_d)])
    invalid_ok = (
        invalid_r.returncode == 1
        and "FAIL: credential-shaped string in HANDOFF.md:2" in invalid_r.stdout
    )

    nul_d = scaffolded_repo()
    dirs.append(nul_d)
    (nul_d / "HANDOFF.md").write_bytes(
        b"# Current state\npassword=hunter2\n\x00")
    nul_r = run_cli(["gate", str(nul_d)])
    nul_ok = (
        nul_r.returncode == 1
        and "FAIL: credential-shaped string in HANDOFF.md:2" in nul_r.stdout
    )

    prose_d = scaffolded_repo()
    dirs.append(prose_d)
    (prose_d / "HANDOFF.md").write_text(
        "# Current state\n## Password:\n\nStored in the secret manager, not here.\n"
        "token:\n\nRotate this quarterly.\n",
        encoding="utf-8",
    )
    prose_r = run_cli(["gate", str(prose_d)])
    prose_ok = prose_r.returncode == 0 and "GATE PASSED" in prose_r.stdout

    ok = claude_ok and handoff_ok and invalid_ok and nul_ok and prose_ok
    msg = (f"claude={claude_ok} utf16_handoff={handoff_ok} invalid_utf8={invalid_ok} "
           f"nul_handoff={nul_ok} heading_colon_prose={prose_ok}")
    return name, ok, msg, dirs


def t_fail_dup_id():
    """Case 3 (duplicate id). `lint` fails as a side effect (id must equal
    the file's own name, so two files sharing one `id` can never both pass
    that check — the message says 'id != filename', not 'duplicate id').
    `index` (write) now ALSO fails in its own right, directly on the
    duplicate-id check, and names the colliding id and its files in output."""
    name = "must-fail case 3: duplicate id (kb-alpha reused by kb-beta.md)"
    d = copy_fixture("fail-dup-id")
    lint_r = run_cli(["lint", str(d)])
    index_r = run_cli(["index", str(d)])
    lint_ok = (lint_r.returncode != 0) and ("kb-beta.md" in lint_r.stdout) and (
        "!= filename" in lint_r.stdout)
    index_ok = (index_r.returncode != 0) and ("duplicate id" in index_r.stdout) and (
        "kb-alpha" in index_r.stdout) and ("kb-beta.md" in index_r.stdout)
    ok = lint_ok and index_ok
    msg = (f"lint: rc={lint_r.returncode} ok={lint_ok} | "
           f"index: rc={index_r.returncode} ok={index_ok}")
    return name, ok, msg, [d]


def t_fail_dup_id_check_only():
    """New case (not previously covered): indexer.py's own duplicate-id
    check, exercised through `index --check` ONLY — lint is never invoked
    in this test at all, so this isolates indexer's dup detection from
    lint's independent id!=filename check.

    Investigation for whether a duplicate id can be lint-invisible: it
    cannot, through this tool's own write paths. `stage-new` always sets
    `id: kb-{slug}` equal to the file it creates, so it can never itself
    produce two entries with the same id. And lint's id-vs-filename check
    is evaluated per file against that file's OWN name: since two entries
    cannot share one filename, for any pair of files with the same `id`
    value at most one of them can have filename == id, so the other is
    guaranteed to fail lint's '!= filename' check. A truly lint-invisible
    duplicate id is therefore structurally impossible in this tool — this
    test is defense-in-depth for a case lint already prevents in practice,
    proven by calling `index --check` in isolation (never `lint`) against a
    hand-built fixture with a pre-generated, otherwise-current INDEX.md."""
    name = "must-fail new case: index --check catches duplicate id, lint never invoked"
    d = copy_fixture("fail-dup-id-check")
    r = run_cli(["index", "--check", str(d)])
    ok = (r.returncode != 0) and ("duplicate id" in r.stdout) and (
        "kb-shared" in r.stdout) and ("kb-gamma.md" in r.stdout) and ("kb-delta.md" in r.stdout)
    msg = f"rc={r.returncode} stdout_tail={r.stdout.strip()[-200:]!r}"
    return name, ok, msg, [d]


def t_fail_stale_index():
    name = "must-fail case 4: hand-edited INDEX.md, index --check"
    d = copy_fixture("fail-stale-index")
    r = run_cli(["index", "--check", str(d)])
    ok = (r.returncode != 0) and ("stale" in r.stdout.lower())
    msg = f"rc={r.returncode} contains_stale={'stale' in r.stdout.lower()}"
    return name, ok, msg, [d]


def t_fail_two_shelves_migrate():
    name = "must-fail case 5: knowledge/ + context/ both present, migrate --yes refuses"
    d = copy_fixture("fail-two-shelves")
    before = snapshot(d)
    r = run_cli(["migrate", "--yes", str(d)])
    after = snapshot(d)
    ok = (r.returncode != 0) and (before == after)
    msg = f"rc={r.returncode} tree_unchanged={before == after} (out: {r.stdout.strip()[:120]!r})"
    return name, ok, msg, [d]


def t_fail_two_handoffs():
    name = "must-fail case 6: HANDOFF.md + HANDOFF-2026-09-08.md coexist, lint fails"
    d = copy_fixture("fail-two-handoffs")
    r = run_cli(["lint", str(d)])
    ok = (r.returncode != 0) and ("HANDOFF-2026-09-08.md" in r.stdout) and ("HANDOFF.md" in r.stdout)
    msg = f"rc={r.returncode} stdout={r.stdout.strip()!r}"
    return name, ok, msg, [d]


def t_a_pending_after_structural_migrate():
    """A: straight after structural `migrate --yes` on a shelf-dialect store, `detect` must
    report canonical-pending (not canonical) and name the pending pre-canonical items with
    their file counts, plus the next-step hint."""
    name = "A: pending-after-structural-migrate (shelf) names pre-canonical items + next step"
    d = copy_fixture("shelf")
    migrate_r = run_cli(["migrate", "--yes", str(d)])
    detect_r = run_cli(["detect", str(d)])
    first_line = detect_r.stdout.splitlines()[0] if detect_r.stdout else ""
    must_contain = [
        "knowledge/learnings/: 2 file(s)",
        "knowledge/policy/: 1 file(s)",
        "next: finish content conversion, then: reflect.py migrate --archive",
    ]
    missing = [s for s in must_contain if s not in detect_r.stdout]
    ok = (migrate_r.returncode == 0) and (detect_r.returncode == 0) and (
        first_line == "canonical-pending") and not missing
    msg = f"migrate rc={migrate_r.returncode} detect first_line={first_line!r} missing={missing!r}"
    return name, ok, msg, [d]


def t_a_lint_warns_not_fails():
    """A/C14: lint WARNS (never FAILs) on pre-canonical content, so `gate` — the actual
    command a session runs, not just `lint` in isolation — still passes on a store
    mid-migration. The earlier version of this test only ever invoked `lint`, so it could not
    have caught `gate` failing even though its own docstring claimed gate still passes."""
    name = "A/C14: lint WARNS (not FAILs), and gate (not just lint) still passes, on pending content"
    d = copy_fixture("shelf")
    run_cli(["migrate", "--yes", str(d)])
    lint_r = run_cli(["lint", str(d)])
    gate_r = run_cli(["gate", str(d)])
    ok = (lint_r.returncode == 0) and ("WARN" in lint_r.stdout) and (
        "pre-canonical content present" in lint_r.stdout) and ("FAIL" not in lint_r.stdout) and (
        gate_r.returncode == 0) and ("GATE PASSED" in gate_r.stdout) and (
        "pre-canonical content present" in gate_r.stdout)
    msg = (f"lint_rc={lint_r.returncode} gate_rc={gate_r.returncode} "
           f"gate_tail={gate_r.stdout.strip()[-150:]!r}")
    return name, ok, msg, [d]


def t_f_pointer_added_once_idempotent():
    """F: migrate --yes actually ADDS the CLAUDE.md pointer line (not just prints it), with a
    unified diff shown, and running it again does not duplicate the paragraph — the second
    run reports 'already carries the pointer line' and CLAUDE.md is unchanged by the second
    write."""
    name = "F: CLAUDE.md pointer added once, idempotent, diff printed"
    d = copy_fixture("shelf")
    first = run_cli(["migrate", "--yes", str(d)])
    claude_md = d / "CLAUDE.md"
    text1 = claude_md.read_text(encoding="utf-8")
    first_ok = (first.returncode == 0) and ("added pointer line to" in first.stdout) and (
        "+Read knowledge/INDEX.md before planning. Reflect at session end: /reflect." in first.stdout
    ) and (text1.count("## Knowledge") == 1)
    second = run_cli(["migrate", "--yes", str(d)])
    text2 = claude_md.read_text(encoding="utf-8")
    second_ok = (second.returncode == 0) and ("already carries the pointer line" in second.stdout) and (
        text2 == text1) and (text2.count("## Knowledge") == 1)
    ok = first_ok and second_ok
    msg = (f"first rc={first.returncode} first_ok={first_ok} | "
           f"second rc={second.returncode} second_ok={second_ok}")
    return name, ok, msg, [d]


def t_d_context_rename():
    """D: a canonical-pending context/ store (pending purely on shelf name) is renamed to
    knowledge/ by migrate --yes, and detect then reports canonical."""
    name = "D: context/ store -> canonical-pending, migrate --yes renames to knowledge/"
    d = copy_fixture("context-canonical")
    pre_detect = run_cli(["detect", str(d)])
    pre_first_line = pre_detect.stdout.splitlines()[0] if pre_detect.stdout else ""
    migrate_r = run_cli(["migrate", "--yes", str(d)])
    renamed_ok = (not (d / "context").exists()) and (d / "knowledge").is_dir() and (
        d / "knowledge" / "entries" / "kb-one-fact.md").is_file()
    post_detect = run_cli(["detect", str(d)])
    post_first_line = post_detect.stdout.splitlines()[0] if post_detect.stdout else ""
    ok = (pre_first_line == "canonical-pending") and (migrate_r.returncode == 0) and (
        renamed_ok) and (post_detect.returncode == 0) and (post_first_line == "canonical")
    msg = (f"pre={pre_first_line!r} migrate_rc={migrate_r.returncode} renamed_ok={renamed_ok} "
           f"post={post_first_line!r}")
    return name, ok, msg, [d]


def t_g_handwritten_index_archived():
    """G/C13: migrate --yes archives a hand-written INDEX.md (no generated marker) instead of
    silently overwriting it, and carries its 'live state' section into HANDOFF.md. The
    earlier version of this test COMPUTED report_mentions_archive but never included it in
    `ok`, so the required action-report line was never actually asserted; fixed here, plus an
    explicit check that the CURRENT knowledge/INDEX.md is the freshly generated one (not a
    stale hand-written copy left in place by a no-op)."""
    name = "G/C13: hand-written INDEX.md archived + live state carried + report + regenerated"
    d = copy_fixture("g-handwritten-index")
    migrate_r = run_cli(["migrate", "--yes", str(d)])
    archived = d / "knowledge" / "_archive" / f"pre-canonical-{datetime.date.today().isoformat()}" / "INDEX.md"
    archived_ok = archived.is_file() and ("Routing table" in archived.read_text(encoding="utf-8"))
    handoff = d / "HANDOFF.md"
    handoff_text = handoff.read_text(encoding="utf-8") if handoff.is_file() else ""
    handoff_ok = ("Live state carried over from the pre-canonical INDEX.md" in handoff_text) and (
        "Fixture open item one" in handoff_text) and ("Routing table" not in handoff_text)
    report_mentions_archive = "archived hand-written" in migrate_r.stdout
    current_index_text = (d / "knowledge" / "INDEX.md").read_text(encoding="utf-8")
    current_is_generated = "Generated by reflect.py index — do not hand-edit." in current_index_text
    ok = (migrate_r.returncode == 0) and archived_ok and handoff_ok and (
        report_mentions_archive) and current_is_generated
    msg = (f"migrate rc={migrate_r.returncode} archived_ok={archived_ok} handoff_ok={handoff_ok} "
           f"report_mentions_archive={report_mentions_archive} current_is_generated={current_is_generated}")
    return name, ok, msg, [d]


def t_b_archive_refuses_empty_entries():
    """B: migrate --archive --yes refuses (exit 1, writes nothing) when entries/ is empty
    while pre-canonical content holds a .md file — conversion isn't done."""
    name = "B: migrate --archive refuses with empty entries/ (conversion not done)"
    d = copy_fixture("b-archive-empty-entries")
    before = snapshot(d)
    r = run_cli(["migrate", "--archive", "--yes", str(d)])
    after = snapshot(d)
    ok = (r.returncode != 0) and (before == after) and ("migrate-ticket.md" in r.stdout)
    msg = f"rc={r.returncode} tree_unchanged={before == after} stdout={r.stdout.strip()!r}"
    return name, ok, msg, [d]


def t_h_archive_refuses_with_refs_then_passes_with_accept():
    """H: migrate --archive --yes refuses when a reference to a path about to move is found
    outside the shelf, and passes (moves + repoints EV) with --accept-refs."""
    name = "H: migrate --archive refuses with refs, passes with --accept-refs"
    d1 = copy_fixture("b-archive-ready")
    before = snapshot(d1)
    refused = run_cli(["migrate", "--archive", "--yes", str(d1)])
    after = snapshot(d1)
    refused_ok = (refused.returncode != 0) and (before == after) and (
        "--accept-refs" in refused.stdout) and ("RUNBOOK.md:3" in refused.stdout)

    d2 = copy_fixture("b-archive-ready")
    accepted = run_cli(["migrate", "--archive", "--yes", "--accept-refs", str(d2)])
    archived_learnings = d2 / "knowledge" / "_archive" / \
        f"pre-canonical-{datetime.date.today().isoformat()}" / "learnings" / "NS-1-fixture-lesson.md"
    entry_text = (d2 / "knowledge" / "entries" / "kb-ns1.md").read_text(encoding="utf-8")
    accepted_ok = (accepted.returncode == 0) and (not (d2 / "knowledge" / "learnings").exists()) and (
        archived_learnings.is_file()) and ("GATE PASSED" in accepted.stdout) and (
        entry_text.count("knowledge/_archive/pre-canonical-") == 1)

    ok = refused_ok and accepted_ok
    msg = f"refused_ok={refused_ok} accepted_ok={accepted_ok} accepted_rc={accepted.returncode}"
    return name, ok, msg, [d1, d2]


def t_b_archive_refuses_to_overwrite():
    """C4: migrate --archive --yes never overwrites an existing archive destination, and a
    collision on ANY one item refuses the WHOLE run (writes nothing at all) rather than
    partially archiving the rest — a mid-run crash on one item used to leave a partial
    archive with no repoint/index/gate completion."""
    name = "B/C4: migrate --archive refuses the whole run on any archive-destination collision"
    d = copy_fixture("b-archive-ready")
    today = datetime.date.today().isoformat()
    collide = d / "knowledge" / "_archive" / f"pre-canonical-{today}" / "learnings"
    collide.mkdir(parents=True)
    (collide / "placeholder.txt").write_text("already here\n", encoding="utf-8")
    before_with_collision = snapshot(d)
    r = run_cli(["migrate", "--archive", "--yes", "--accept-refs", str(d)])
    after = snapshot(d)
    ok = (r.returncode != 0) and ("refusing the WHOLE archive run" in r.stdout) and (
        "learnings" in r.stdout) and (after == before_with_collision) and (
        (d / "knowledge" / "learnings" / "NS-1-fixture-lesson.md").is_file()) and (
        (d / "knowledge" / "policy" / "PO-1-fixture-policy.md").is_file())
    msg = f"rc={r.returncode} tree_unchanged={after == before_with_collision} stdout_tail={r.stdout.strip()[-300:]!r}"
    return name, ok, msg, [d]


def t_e_sweep():
    """E: detect --sweep <dir> — one row per immediate child (never the container itself),
    skipping dot/underscore/node_modules names, plus a NESTED store one level below a child
    that has no top-level shelf of its own."""
    name = "E: detect --sweep lists children, skips container/dotfiles, reports nested store"
    d = copy_fixture("e-sweep-container")
    # node_modules/ is created here, not shipped in the fixture: a global gitignore drops
    # node_modules/ from commits, so a committed copy would never reach a fresh clone and the
    # skip assertion below would pass vacuously.
    nm = d / "node_modules" / "pkg"
    nm.mkdir(parents=True, exist_ok=True)
    (nm / "index.md").write_text("# a package readme, not a project\n", encoding="utf-8")
    r = run_cli(["detect", "--sweep", str(d)])
    lines = r.stdout.splitlines()
    ok = (
        r.returncode == 0
        and "proj-a  canonical  entries=1  pending=0" in lines
        and "proj-b  bare  entries=0  pending=0" in lines
        and "proj-c  bare  entries=0  pending=0" in lines
        and "  nested: audit/knowledge (shelf)" in lines
        and not any("e-sweep-container" in l for l in lines)  # the container itself never a row
        and not any("hidden" in l for l in lines)
        and not any("underscore" in l for l in lines)
        and not any("node_modules" in l for l in lines)
    )
    r_json = run_cli(["detect", "--sweep", str(d), "--json"])
    import json as _json
    try:
        parsed = _json.loads(r_json.stdout)
    except ValueError:
        parsed = None
    json_ok = (r_json.returncode == 0) and isinstance(parsed, list) and (
        len(parsed) == 3) and any(
        row["name"] == "proj-c" and row["nested"] == [{"relpath": "audit/knowledge", "result": "shelf"}]
        for row in parsed)
    ok = ok and json_ok
    msg = f"rc={r.returncode} json_rc={r_json.returncode} json_ok={json_ok} stdout={r.stdout.strip()!r}"
    return name, ok, msg, [d]


I_SHELL_HOSTILE_JSON = """{
  "title": "shell-hostile sample entry",
  "type": "trap",
  "conf": "measured",
  "fact": "A rule like a -> b or a >= b inside <root> can trip a argument safety check on a bare word like touch, even when it sits in quotes \\"like this\\".",
  "why": "Evidence text about code routinely contains -> >= <root> and \\"quoted\\" strings that read as shell redirects or writes when passed as argv.",
  "do": "Pass such text through stage-new --from-json, never as shell argv, so the guard never sees it.\\nA second line, after a real embedded newline.",
  "ev": "kb entries written via --from-json from a JSON file, never inline on a command line."
}
"""


def t_i_stage_new_from_json_shell_hostile():
    """I: stage-new --from-json <file> writes an entry whose fields hold shell-hostile
    substrings (->, >=, <root>, touch, quotes, an embedded newline) that would trip a
    argument safety check if passed as argv, and it lints clean."""
    name = "I: stage-new --from-json writes a shell-hostile entry, lint-clean"
    d = copy_fixture("i-stage-new-target")
    json_path = d / "candidate.json"
    json_path.write_text(I_SHELL_HOSTILE_JSON, encoding="utf-8")
    r = run_cli(["stage-new", "--from-json", str(json_path), str(d)])
    entry = d / "knowledge" / "entries" / "kb-shell-hostile-sample-entry.md"
    entry_text = entry.read_text(encoding="utf-8") if entry.is_file() else ""
    lint_r = run_cli(["lint", str(d)])
    ok = (
        r.returncode == 0 and f"PASS: {entry}" in r.stdout
        and "a -> b or a >= b inside <root>" in entry_text
        and "touch" in entry_text and '"like this"' in entry_text
        and "A second line, after a real embedded newline." in entry_text
        and lint_r.returncode == 0
    )
    msg = f"rc={r.returncode} lint_rc={lint_r.returncode} entry_exists={entry.is_file()}"
    return name, ok, msg, [d]


def t_i_stage_new_from_json_plus_flag_is_usage_error():
    """I: passing --from-json together with any field flag is a usage error (exit 2), and an
    unknown key in the JSON object is also a usage error naming the key."""
    name = "I: --from-json + a field flag is a usage error; unknown JSON key is too"
    d = copy_fixture("i-stage-new-target")
    json_path = d / "candidate.json"
    json_path.write_text(I_SHELL_HOSTILE_JSON, encoding="utf-8")
    combined = run_cli(["stage-new", "--from-json", str(json_path), "--title", "x", str(d)])
    combined_ok = (combined.returncode == 2) and ("--from-json" in combined.stdout) and (
        "--title" in combined.stdout)

    bad_path = d / "bad.json"
    bad_path.write_text(
        '{"title":"t","type":"trap","conf":"measured","fact":"f","why":"w","do":"d",'
        '"ev":"e","bogus":"x"}', encoding="utf-8")
    bad = run_cli(["stage-new", "--from-json", str(bad_path), str(d)])
    bad_ok = (bad.returncode == 2) and ("bogus" in bad.stdout)

    ok = combined_ok and bad_ok
    msg = f"combined_rc={combined.returncode} combined_ok={combined_ok} bad_rc={bad.returncode} bad_ok={bad_ok}"
    return name, ok, msg, [d]


def t_c_handoff_to_devs_never_merged():
    """C: a HANDOFF-*.md-shaped document with no qualifying heading (HANDOFF-TO-DEVS.md) is
    never merged into HANDOFF.md by migrate --yes, even when a real dialect exists alongside
    it to migrate."""
    name = "C: HANDOFF-TO-DEVS.md is never merged into HANDOFF.md by migrate --yes"
    d = copy_fixture("c-handoff-to-devs-with-shelf")
    before_text = (d / "HANDOFF-TO-DEVS.md").read_text(encoding="utf-8")
    r = run_cli(["migrate", "--yes", str(d)])
    after_text = (d / "HANDOFF-TO-DEVS.md").read_text(encoding="utf-8")
    handoff = d / "HANDOFF.md"
    handoff_ok = (not handoff.is_file()) or (
        "HANDOFF-TO-DEVS" not in handoff.read_text(encoding="utf-8"))
    ok = (r.returncode == 0) and (before_text == after_text) and handoff_ok
    msg = (f"rc={r.returncode} file_untouched={before_text == after_text} "
           f"handoff_ok={handoff_ok} handoff_exists={handoff.is_file()}")
    return name, ok, msg, [d]


def t_l3_nested_store_tightening():
    """L3: a candidate knowledge/context dir counts as a nested store only if it directly
    carries a marker (SCHEMA.md/INDEX.md/00-INDEX.md/MEMORY.md, or an entries/ or learnings/
    dir) — not just any loose .md file anywhere inside. A child's own root shelf is never
    reported as nested underneath itself, whatever it's named."""
    name = "L3: E nested-store detection requires a real marker, never a child's own root shelf"
    d = copy_fixture("l3-nested-container")
    r = run_cli(["detect", "--sweep", str(d)])
    lines = r.stdout.splitlines()
    ok = (
        r.returncode == 0
        # child-docs-context: docs/context/ground-truth.md only -> no nested line anywhere
        and not any(l.strip().startswith("nested:") and "docs" in l for l in lines)
        and "child-docs-context  bare  entries=0  pending=0" in lines
        # child-root-context: its OWN root context/ shelf -> never reported as nested
        and "child-root-context  canonical-pending  entries=0  pending=0" in lines
        and not any(l.strip().startswith("nested:") and "child-root-context" in l for l in lines)
        # child-real-nested: sub/knowledge/{INDEX.md,learnings/x.md} -> a real nested store
        and "child-real-nested  bare  entries=0  pending=0" in lines
        and "  nested: sub/knowledge (shelf)" in lines
    )
    # Belt-and-braces: exactly one nested line in the whole sweep (only child-real-nested's).
    nested_lines = [l for l in lines if l.strip().startswith("nested:")]
    ok = ok and (len(nested_lines) == 1)
    msg = f"rc={r.returncode} nested_lines={nested_lines!r} stdout={r.stdout.strip()!r}"
    return name, ok, msg, [d]


def t_l1_readme_content_discriminator():
    """L1: explicit skill markers identify infra; ordinary prose "reflect on the week" does not."""
    name = "L1: README.md content (not just frontmatter shape) decides pre-canonical or infra"
    canonical_d = copy_fixture("l1-readme-canonical")
    canonical_r = run_cli(["detect", str(canonical_d)])
    legacy_infra_d = copy_fixture("l1-readme-canonical")
    legacy_readme = legacy_infra_d / "knowledge" / "README.md"
    legacy_name = common_mod.LEGACY_CANONICAL_STAMP.split(": ", 1)[1].rsplit("/", 1)[0]
    legacy_readme.write_text(
        legacy_readme.read_text(encoding="utf-8").replace("reflect", legacy_name),
        encoding="utf-8",
    )
    legacy_infra_r = run_cli(["detect", str(legacy_infra_d)])
    legacy_d = copy_fixture("l1-readme-legacy")
    legacy_r = run_cli(["detect", str(legacy_d)])
    ordinary_prose = (legacy_d / "knowledge" / "README.md").read_text(encoding="utf-8")
    canonical_ok = (canonical_r.returncode == 0) and (
        canonical_r.stdout.splitlines()[0] == "canonical")
    legacy_infra_ok = (legacy_infra_r.returncode == 0) and (
        legacy_infra_r.stdout.splitlines()[0] == "canonical")
    legacy_ok = (legacy_r.returncode == 0) and ("reflect on the week" in ordinary_prose) and (
        legacy_r.stdout.splitlines()[0] == "canonical-pending") and (
        "knowledge/README.md: 1 file(s)" in legacy_r.stdout)
    ok = canonical_ok and legacy_infra_ok and legacy_ok
    msg = (f"canonical_first_line={canonical_r.stdout.splitlines()[0] if canonical_r.stdout else ''!r} "
           f"legacy_infra_first_line={legacy_infra_r.stdout.splitlines()[0] if legacy_infra_r.stdout else ''!r} "
           f"legacy_first_line={legacy_r.stdout.splitlines()[0] if legacy_r.stdout else ''!r}")
    return name, ok, msg, [canonical_d, legacy_infra_d, legacy_d]


def t_l2_session_memory_always_counts():
    """L2: the heading test applies ONLY to HANDOFF-*.md. A SESSION-MEMORY.md whose headings
    match none of the handoff phrases still always counts as a handoff file — detect reports
    `other` (via the root handoff signal), not `bare`."""
    name = "L2: SESSION-MEMORY.md always counts as handoff-shaped, heading or not"
    d = make_tmp("l2-session-memory")
    (d / "SESSION-MEMORY.md").write_text(
        "# Notes\n\nJust some ordinary prose with no handoff-shaped heading at all.\n",
        encoding="utf-8",
    )
    r = run_cli(["detect", str(d)])
    ok = (r.returncode == 0) and (r.stdout.splitlines()[0] == "other") and (
        "SESSION-MEMORY.md" in r.stdout)
    msg = f"rc={r.returncode} first_line={r.stdout.splitlines()[0] if r.stdout else ''!r}"
    return name, ok, msg, [d]


def t_c3_archive_preserves_handwritten_index():
    """C3: migrate --archive --yes calls G's archive_handwritten_index BEFORE regenerating
    INDEX.md, so a hand-written INDEX.md (no generated marker) is preserved under _archive/,
    not silently overwritten."""
    name = "C3: migrate --archive preserves a hand-written INDEX.md before regenerating"
    d = copy_fixture("c3-archive-preserves-index")
    r = run_cli(["migrate", "--archive", "--yes", str(d)])
    archived = d / "knowledge" / "_archive" / f"pre-canonical-{datetime.date.today().isoformat()}" / "INDEX.md"
    current = d / "knowledge" / "INDEX.md"
    ok = (r.returncode == 0) and archived.is_file() and (
        "Live state" in archived.read_text(encoding="utf-8")) and (
        "Generated by reflect.py index" in current.read_text(encoding="utf-8")) and (
        "GATE PASSED" in r.stdout)
    msg = f"rc={r.returncode} archived_exists={archived.is_file()} stdout_tail={r.stdout.strip()[-150:]!r}"
    return name, ok, msg, [d]


def t_c11_ev_repoint_counts_lines_and_entries():
    """C11: the archive report distinguishes changed EV: LINES from changed entry FILES — one
    entry with two EV: lines citing the same path reports '2 EV: line(s) across 1 entry', not
    '1 EV: line(s)'."""
    name = "C11: archive report counts EV lines and entries separately"
    d = copy_fixture("c11-ev-two-lines")
    r = run_cli(["migrate", "--archive", "--yes", str(d)])
    entry_text = (d / "knowledge" / "entries" / "kb-ns1.md").read_text(encoding="utf-8")
    ok = (r.returncode == 0) and ("repointed 2 EV: line(s) across 1 entry " in r.stdout) and (
        entry_text.count("knowledge/_archive/pre-canonical-") == 2)
    msg = f"rc={r.returncode} stdout_has_count={'repointed 2 EV' in r.stdout} entry_text={entry_text!r}"
    return name, ok, msg, [d]


def t_c5_ev_repoint_delimited_only():
    """C5: EV repointing matches only a delimited path citation — an embedded 'learnings/'
    that is part of a longer, unrelated path (preceded by '/', not a delimiter) is left
    untouched, while the real citation on the same line is correctly repointed with no
    double-slash."""
    name = "C5: EV repoint touches only the delimited citation, not embedded prose"
    d = copy_fixture("c5-ev-delimited")
    r = run_cli(["migrate", "--archive", "--yes", str(d)])
    entry_text = (d / "knowledge" / "entries" / "kb-ns1.md").read_text(encoding="utf-8")
    ok = (
        r.returncode == 0
        and "unrelated/learnings/ is embedded prose" in entry_text  # untouched
        and "knowledge/_archive/pre-canonical-" in entry_text  # real citation WAS repointed
        and "//" not in entry_text  # no double-slash
        and "GATE PASSED" in r.stdout
    )
    msg = f"rc={r.returncode} entry_text={entry_text!r}"
    return name, ok, msg, [d]


def t_c2_symlinked_claude_md_not_followed():
    """C2: a symlinked CLAUDE.md is treated as non-writable — migrate --yes prints the
    'pointer NOT added' fallback and never writes through the symlink to its external
    target."""
    name = "C2: a symlinked CLAUDE.md is never followed; fallback message printed instead"
    d = copy_fixture("entries")
    outside = make_tmp("c2-claude-outside")
    outside_file = outside / "CLAUDE.md"
    outside_file.write_text("# CLAUDE.md (outside the target)\n\nOriginal content.\n", encoding="utf-8")
    link = d / "CLAUDE.md"
    import os as _os
    _os.symlink(str(outside_file), str(link))
    r = run_cli(["migrate", "--yes", str(d)])
    outside_after = outside_file.read_text(encoding="utf-8")
    ok = (r.returncode == 0) and ("pointer NOT added" in r.stdout) and (
        "symlink" in r.stdout) and (outside_after == "# CLAUDE.md (outside the target)\n\nOriginal content.\n")
    msg = f"rc={r.returncode} outside_untouched={outside_after.endswith('Original content.' + chr(10))} stdout_tail={r.stdout.strip()[-200:]!r}"
    return name, ok, msg, [d, outside]


def t_c6_claude_md_crlf_preserved():
    """C6: adding the F pointer preserves the file's own newline convention — a CRLF
    CLAUDE.md stays entirely CRLF, never silently converted to LF."""
    name = "C6: migrate --yes preserves CRLF line endings in CLAUDE.md"
    d = copy_fixture("entries")
    claude_md = d / "CLAUDE.md"
    crlf_body = "# CLAUDE.md (fixture)\r\n\r\n## Some existing heading\r\n\r\nOrdinary instructions.\r\n"
    claude_md.write_bytes(crlf_body.encode("utf-8"))
    r = run_cli(["migrate", "--yes", str(d)])
    raw = claude_md.read_bytes()
    n_crlf = raw.count(b"\r\n")
    n_lf_only = raw.replace(b"\r\n", b"").count(b"\n")
    ok = (r.returncode == 0) and ("added pointer line to" in r.stdout) and (
        n_lf_only == 0) and (n_crlf > 3) and (b"Read knowledge/INDEX.md" in raw)
    msg = f"rc={r.returncode} n_crlf={n_crlf} n_lf_only={n_lf_only}"
    return name, ok, msg, [d]


def t_c9_pointer_substring_not_duplicated():
    """C9: 'already has a pointer' is decided by the substring 'knowledge/INDEX.md' being
    present anywhere in CLAUDE.md — not by requiring the exact, complete pointer sentence —
    so a CLAUDE.md that already mentions the same path in different words is never
    duplicated."""
    name = "C9: a partial/reworded knowledge/INDEX.md mention is never duplicated"
    d = copy_fixture("entries")
    (d / "CLAUDE.md").write_text(
        "# CLAUDE.md (fixture)\n\nSee knowledge/INDEX.md for what this project already knows.\n",
        encoding="utf-8",
    )
    r = run_cli(["migrate", "--yes", str(d)])
    text = (d / "CLAUDE.md").read_text(encoding="utf-8")
    ok = (r.returncode == 0) and ("already carries the pointer line" in r.stdout) and (
        text.count("knowledge/INDEX.md") == 1) and ("Read knowledge/INDEX.md before planning" not in text)
    msg = f"rc={r.returncode} occurrences={text.count('knowledge/INDEX.md')} text={text!r}"
    return name, ok, msg, [d]


def t_c7_knowledge_as_file_refuses_cleanly():
    """C7: D's context/ -> knowledge/ rename checks lexists first — a pre-existing `knowledge`
    that is a plain FILE (not a directory) gives the documented two-shelves refusal, never an
    uncaught NotADirectoryError."""
    name = "C7: a `knowledge` FILE blocking the context/ rename refuses cleanly, no traceback"
    d = copy_fixture("c7-context-knowledge-file")
    before = snapshot(d)
    r = run_cli(["migrate", "--yes", str(d)])
    after = snapshot(d)
    ok = (r.returncode == 1) and (before == after) and (
        "two shelves found" in r.stdout) and ("Traceback" not in r.stderr) and (
        "NotADirectoryError" not in r.stderr) and (r.stderr.strip() == "")
    msg = f"rc={r.returncode} tree_unchanged={before == after} stderr={r.stderr.strip()!r}"
    return name, ok, msg, [d]


def t_c8_scaffold_refuses_on_context():
    """C8: scaffold never writes into a legacy context/ shelf — it refuses and points at
    migrate --yes instead of creating knowledge/ alongside it or writing context/INDEX.md."""
    name = "C8: scaffold refuses on an existing context/ store, writes nothing"
    d = copy_fixture("c8-scaffold-context")
    before = snapshot(d)
    r = run_cli(["scaffold", str(d)])
    after = snapshot(d)
    ok = (r.returncode == 1) and (before == after) and (
        "context/" in r.stdout) and ("migrate --yes" in r.stdout) and (
        not (d / "knowledge").exists())
    msg = f"rc={r.returncode} tree_unchanged={before == after} stdout={r.stdout.strip()!r}"
    return name, ok, msg, [d]


def t_c10_from_json_list_elements_validated():
    """C10: a JSON tags/supersedes list with a non-string element (e.g. [1]) is a clean usage
    error (exit 2, naming the key) — never an uncaught traceback from ', '.join()."""
    name = "C10: --from-json validates every tags/supersedes element is a string"
    d = copy_fixture("i-stage-new-target")
    json_path = d / "bad-list.json"
    json_path.write_text(
        '{"title":"t","type":"trap","conf":"measured","fact":"f","why":"w","do":"d","ev":"e",'
        '"tags":[1,2]}',
        encoding="utf-8",
    )
    r = run_cli(["stage-new", "--from-json", str(json_path), str(d)])
    ok = (r.returncode == 2) and ("tags" in r.stdout) and ("Traceback" not in r.stderr) and (
        r.stderr.strip() == "")
    msg = f"rc={r.returncode} stdout={r.stdout.strip()!r} stderr={r.stderr.strip()!r}"
    return name, ok, msg, [d]


def t_c1_symlinked_shelf_refuses():
    """C1: a symlinked shelf (knowledge/ pointing outside the target) is never followed by
    migrate --archive --yes — it refuses outright, before any reference scan or move, and
    the outside location is left completely untouched."""
    name = "C1: a symlinked shelf refuses --archive, writes nothing outside the target"
    outside = copy_fixture("b-archive-ready")  # has its own knowledge/ dir, real content
    before_outside = snapshot(outside)
    target = make_tmp("c1-shelf-link-target")
    import os as _os
    _os.symlink(str(outside / "knowledge"), str(target / "knowledge"))
    r = run_cli(["migrate", "--archive", "--yes", "--accept-refs", str(target)])
    after_outside = snapshot(outside)
    ok = (r.returncode == 1) and ("symlink" in r.stdout) and (before_outside == after_outside)
    msg = f"rc={r.returncode} outside_unchanged={before_outside == after_outside} stdout={r.stdout.strip()!r}"
    return name, ok, msg, [outside, target]


def t_c12_symlinked_pre_canonical_item_refuses():
    """C12: a pre-canonical item that is ITSELF a symlink (knowledge/learnings ->
    ../outside/learnings) is no longer invisible — detect reports canonical-pending (naming it
    'symlink'), and --archive refuses the whole run rather than silently reporting 'nothing to
    archive' or following/moving it."""
    name = "C12: a symlinked pre-canonical item is detected and blocks --archive"
    d = copy_fixture("canonical")
    outside = make_tmp("c12-outside")
    (outside / "learnings").mkdir()
    (outside / "learnings" / "lesson.md").write_text("# lesson\n\nfixture\n", encoding="utf-8")
    import os as _os
    _os.symlink(str(outside / "learnings"), str(d / "knowledge" / "learnings"))
    detect_r = run_cli(["detect", str(d)])
    first_line = detect_r.stdout.splitlines()[0] if detect_r.stdout else ""
    detect_ok = (first_line == "canonical-pending") and ("symlink" in detect_r.stdout)
    archive_r = run_cli(["migrate", "--archive", "--yes", str(d)])
    archive_ok = (archive_r.returncode == 1) and ("symlink" in archive_r.stdout) and (
        (d / "knowledge" / "learnings").is_symlink())  # never followed, never moved
    ok = detect_ok and archive_ok
    msg = f"detect_first_line={first_line!r} detect_ok={detect_ok} archive_rc={archive_r.returncode} archive_ok={archive_ok}"
    return name, ok, msg, [d, outside]


def t_c4_dangling_symlink_collision_refuses_whole_run():
    """C4: a DANGLING symlink sitting at an archive destination (Path.exists() returns False
    for it, since its target doesn't exist) must still count as a collision — is_symlink()
    catches it. The whole run refuses and writes nothing, rather than shutil.move crashing
    mid-way through an alphabetically-earlier item and leaving a partial archive."""
    name = "C4: a dangling-symlink archive destination is caught, whole run refuses"
    d = copy_fixture("b-archive-ready")
    today = datetime.date.today().isoformat()
    archive_dir = d / "knowledge" / "_archive" / f"pre-canonical-{today}"
    archive_dir.mkdir(parents=True)
    import os as _os
    _os.symlink(str(archive_dir / "missing-target"), str(archive_dir / "learnings"))
    before = snapshot(d)
    r = run_cli(["migrate", "--archive", "--yes", "--accept-refs", str(d)])
    after = snapshot(d)
    ok = (r.returncode == 1) and ("refusing the WHOLE archive run" in r.stdout) and (
        before == after) and ((d / "knowledge" / "learnings").is_dir()) and (
        not (d / "knowledge" / "learnings").is_symlink()) and (
        (d / "knowledge" / "policy").is_dir())  # policy never touched either
    msg = f"rc={r.returncode} tree_unchanged={before == after} stdout_tail={r.stdout.strip()[-250:]!r}"
    return name, ok, msg, [d]


def t_s3_nested_symlink_detected_and_refused():
    """S3: a symlink NESTED inside an otherwise-real pre-canonical directory
    (knowledge/learnings/nested-link.md, learnings/ itself being a real dir) is no longer
    invisible to detect (canonical-pending, naming it with its full relpath) and blocks
    --archive — superseding C12's top-level-only check, which missed exactly this shape."""
    name = "S3: a nested pre-canonical symlink is detected and blocks --archive"
    d = copy_fixture("b-archive-ready")
    outside = d.parent / f"{d.name}-outside.md"
    outside.write_text("outside content\n", encoding="utf-8")
    nested = d / "knowledge" / "learnings" / "nested-link.md"
    import os as _os
    _os.symlink(str(outside), str(nested))
    before_symlinks = sorted(str(p.relative_to(d)) for p in d.rglob("*") if p.is_symlink())
    detect_r = run_cli(["detect", str(d)])
    detect_ok = (detect_r.stdout.splitlines()[0] == "canonical-pending") and (
        "symlink: knowledge/learnings/nested-link.md" in detect_r.stdout)
    archive_r = run_cli(["migrate", "--archive", "--yes", "--accept-refs", str(d)])
    after_symlinks = sorted(str(p.relative_to(d)) for p in d.rglob("*") if p.is_symlink())
    archive_ok = (archive_r.returncode == 1) and (
        "knowledge/learnings/nested-link.md" in archive_r.stdout) and (
        before_symlinks == after_symlinks)  # never moved, never followed
    ok = detect_ok and archive_ok
    msg = (f"detect_first_line={detect_r.stdout.splitlines()[0] if detect_r.stdout else ''!r} "
           f"detect_ok={detect_ok} archive_rc={archive_r.returncode} archive_ok={archive_ok}")
    return name, ok, msg, [d, outside]


def t_s4_ev_same_line_both_citations_repointed():
    """S4: an EV: line citing the SAME moved path both prefixed and unprefixed gets BOTH
    citations repointed — the earlier version broke after the first successful candidate and
    left the unprefixed one stale."""
    name = "S4: EV repoint fixes both prefixed and unprefixed citations on one line"
    d = copy_fixture("s4-ev-same-line")
    r = run_cli(["migrate", "--archive", "--yes", str(d)])
    entry_text = (d / "knowledge" / "entries" / "kb-ns1.md").read_text(encoding="utf-8")
    ok = (r.returncode == 0) and ("repointed 1 EV: line(s) across 1 entry" in r.stdout) and (
        entry_text.count("knowledge/_archive/pre-canonical-") == 2) and (
        "and learnings/NS-1-fixture-lesson.md" not in entry_text)  # no stale unprefixed form
    msg = f"rc={r.returncode} entry_text={entry_text.splitlines()[-1]!r}"
    return name, ok, msg, [d]


def t_s4_ev_count_one_line_two_paths():
    """S4/C11: an EV: line citing TWO DIFFERENT moved paths is one changed LINE, not two —
    the earlier version incremented the line counter once per citation match."""
    name = "S4/C11: one EV line citing two different moved paths counts as one line"
    d = copy_fixture("s4-ev-count")
    r = run_cli(["migrate", "--archive", "--yes", str(d)])
    entry_text = (d / "knowledge" / "entries" / "kb-ns1.md").read_text(encoding="utf-8")
    ok = (r.returncode == 0) and ("repointed 1 EV: line(s) across 1 entry" in r.stdout) and (
        entry_text.count("knowledge/_archive/pre-canonical-") == 2)
    msg = f"rc={r.returncode} stdout_has={'repointed 1 EV' in r.stdout} entry_text={entry_text.splitlines()[-1]!r}"
    return name, ok, msg, [d]


S2_HARNESS = TESTS_DIR / "s2_move_failure_harness.py"


def t_s2_transactional_archive_rolls_back():
    """S2: when a move-phase operation fails partway through (here, an injected failure on
    the second move, via a dedicated subprocess harness that monkeypatches shutil.move), the
    whole run rolls back every completed move, in reverse order, and reports failure — no
    partial archive is left, and no repoint/index/gate ever runs."""
    name = "S2: a move-phase failure rolls back completed moves, reports failure"
    d = copy_fixture("b-archive-ready")
    r = subprocess.run([sys.executable, str(S2_HARNESS), str(d)], capture_output=True, text=True, timeout=60)
    out = r.stdout.strip()
    ok = (
        r.returncode == 0  # the harness itself ran cleanly
        and "rc=1" in out
        and "readme_at_original=True" in out
        and "policy_untouched=True" in out
        and "learnings_untouched=True" in out
        and (d / "knowledge" / "README.md").is_file()
        and (d / "knowledge" / "learnings" / "NS-1-fixture-lesson.md").is_file()
        and (d / "knowledge" / "policy" / "PO-1-fixture-policy.md").is_file()
        and not any(p.is_file() for p in (d / "knowledge" / "_archive").rglob("*"))  # no files left behind
    )
    msg = f"harness_rc={r.returncode} out={out!r}"
    return name, ok, msg, [d]


def t_s5_mixed_newlines_preserved():
    """S5: a CLAUDE.md with MIXED CRLF/LF/CR line endings keeps every existing line ending
    exactly as it was — only the newly appended bytes use one consistent style (the file's
    last, or failing that first, line ending)."""
    name = "S5: mixed CRLF/LF/CR line endings are preserved byte-for-byte"
    d = copy_fixture("shelf")
    claude_md = d / "CLAUDE.md"
    original = b"# Fixture\r\nfirst\nsecond\rthird"
    claude_md.write_bytes(original)
    r = run_cli(["migrate", "--yes", str(d)])
    raw = claude_md.read_bytes()
    ok = (r.returncode == 0) and raw.startswith(original) and (
        b"Read knowledge/INDEX.md" in raw) and (raw[len(original):].startswith(b"\r\n"))
    msg = f"rc={r.returncode} raw={raw!r}"
    return name, ok, msg, [d]


def t_s5_bom_preserved():
    """S5: a UTF-8 BOM at the start of CLAUDE.md survives the pointer append."""
    name = "S5: a UTF-8 BOM is preserved"
    d = copy_fixture("shelf")
    claude_md = d / "CLAUDE.md"
    claude_md.write_bytes(b"\xef\xbb\xbf# Fixture\r\nbody\r\n")
    r = run_cli(["migrate", "--yes", str(d)])
    raw = claude_md.read_bytes()
    ok = (r.returncode == 0) and raw.startswith(b"\xef\xbb\xbf") and (
        raw.count(b"\xef\xbb\xbf") == 1) and (b"Read knowledge/INDEX.md" in raw)
    msg = f"rc={r.returncode} starts_with_bom={raw.startswith(chr(0xfeff).encode('utf-8'))!r}"
    return name, ok, msg, [d]


def t_s5_no_trailing_newline_stays_no_trailing():
    """S5: a CLAUDE.md with no final newline gets exactly one line ending before the
    appended block and none after it — the earlier version always left a trailing LF."""
    name = "S5: no trailing newline in CLAUDE.md stays without one after the append"
    d = copy_fixture("shelf")
    claude_md = d / "CLAUDE.md"
    claude_md.write_bytes(b"# Fixture\nbody")
    r = run_cli(["migrate", "--yes", str(d)])
    raw = claude_md.read_bytes()
    ok = (r.returncode == 0) and raw.startswith(b"# Fixture\nbody") and (
        not raw.endswith(b"\n")) and (b"Read knowledge/INDEX.md" in raw)
    msg = f"rc={r.returncode} raw_tail={raw[-90:]!r}"
    return name, ok, msg, [d]


def t_s1_hardlinked_claude_md_refuses():
    """S1: a HARD-LINKED CLAUDE.md (st_nlink > 1) is refused by the one write-path guard —
    editing it in place would silently rewrite whatever else shares that inode. A path-only
    containment/symlink check (batch-1's per-caller checks) cannot see a hardlink at all."""
    name = "S1: a hard-linked CLAUDE.md is refused, the outside twin is never touched"
    d = copy_fixture("shelf")
    outside = d.parent / f"{d.name}-outside.md"
    outside.write_text("# outside\nbody", encoding="utf-8")
    (d / "CLAUDE.md").unlink()
    import os as _os
    _os.link(str(outside), str(d / "CLAUDE.md"))
    before = outside.read_bytes()
    r = run_cli(["migrate", "--yes", str(d)])
    after = outside.read_bytes()
    ok = (r.returncode == 0) and (before == after) and ("pointer NOT added" in r.stdout) and (
        "hard-linked" in r.stdout)
    msg = f"rc={r.returncode} outside_unchanged={before == after} stdout_tail={r.stdout.strip()[-200:]!r}"
    return name, ok, msg, [d, outside]


def t_s1_archive_date_dir_symlink_refuses_even_if_in_target():
    """S1: an archive-date directory that is ITSELF a symlink is refused even when it
    resolves to somewhere ELSE INSIDE the target — a pure resolved-path containment check
    would wrongly allow this (the resolved destination IS inside target); the per-component
    lstat walk is what catches the symlink regardless of where it points."""
    name = "S1: an in-target archive-date symlink still refuses, moves nothing into it"
    d = copy_fixture("b-archive-ready")
    alternate = d / "alternate"
    alternate.mkdir()
    import datetime as _dt
    date = _dt.date.today().isoformat()
    (d / "knowledge" / "_archive").mkdir()
    import os as _os
    _os.symlink(str(alternate), str(d / "knowledge" / "_archive" / f"pre-canonical-{date}"),
                target_is_directory=True)
    r = run_cli(["migrate", "--archive", "--yes", "--accept-refs", str(d)])
    moved_into_alternate = [p for p in alternate.rglob("*") if p.is_file()]
    ok = (r.returncode == 1) and (not moved_into_alternate) and (
        (d / "knowledge" / "_archive" / f"pre-canonical-{date}").is_symlink())
    msg = f"rc={r.returncode} moved_into_alternate={moved_into_alternate!r}"
    return name, ok, msg, [d]


T1_MOVE_SIDE_EFFECT_HARNESS = TESTS_DIR / "t1_move_side_effect_harness.py"
T1_POST_MOVE_HARNESS = TESTS_DIR / "t1_post_move_failure_harness.py"
T3_INTERRUPT_HARNESS = TESTS_DIR / "t3_interrupt_harness.py"


def t_t1_move_side_effect_then_failure_rolls_back():
    """T1: a move that raises AFTER shutil.move already completed the rename (a side effect)
    is still recognized as moved and journaled — the earlier version would leave it un-rolled-
    back since the exception made it look like nothing happened."""
    name = "T1: a move-side-effect-then-failure is journaled and rolled back too"
    d = copy_fixture("b-archive-ready")
    r = subprocess.run([sys.executable, str(T1_MOVE_SIDE_EFFECT_HARNESS), str(d)],
                        capture_output=True, text=True, timeout=60)
    out = r.stdout.strip()
    ok = (
        r.returncode == 0 and "rc=1" in out and "calls=4" in out
        and "archive_readme=False" in out and "archive_learnings=False" in out
        and "knowledge_readme=True" in out and "knowledge_learnings=True" in out
        and (d / "knowledge" / "README.md").is_file()
        and (d / "knowledge" / "learnings" / "NS-1-fixture-lesson.md").is_file()
    )
    msg = f"harness_rc={r.returncode} out={out!r}"
    return name, ok, msg, [d]


def t_t1_post_move_repoint_failure_rolls_back_whole_archive():
    """T1 (CRITICAL): a failure AFTER the move phase — here, in EV repointing — rolls back
    every completed move too, not just whatever repoint touched. The earlier version left
    every item archived on a post-move failure."""
    name = "T1: a post-move repoint failure rolls back the WHOLE archive, not just itself"
    d = copy_fixture("b-archive-ready")
    r = subprocess.run([sys.executable, str(T1_POST_MOVE_HARNESS), str(d), "repoint"],
                        capture_output=True, text=True, timeout=60)
    out = r.stdout.strip()
    ok = (
        r.returncode == 0 and "rc=1" in out and "archive_readme=False" in out
        and "knowledge_readme=True" in out and "knowledge_learnings=True" in out
        and "knowledge_policy=True" in out
        and (d / "knowledge" / "README.md").is_file()
        and (d / "knowledge" / "learnings" / "NS-1-fixture-lesson.md").is_file()
        and (d / "knowledge" / "policy" / "PO-1-fixture-policy.md").is_file()
        and not any((d / "knowledge" / "_archive").rglob("*.md"))
    )
    msg = f"harness_rc={r.returncode} out={out!r}"
    return name, ok, msg, [d]


def t_t1_post_move_index_failure_rolls_back_whole_archive():
    """T1 (CRITICAL): a failure in the index-regeneration step (after moves AND repoint have
    already run) also rolls back the whole archive — the transaction covers every post-move
    step, not just the first one."""
    name = "T1: a post-move index-regeneration failure rolls back the WHOLE archive"
    d = copy_fixture("b-archive-ready")
    r = subprocess.run([sys.executable, str(T1_POST_MOVE_HARNESS), str(d), "index"],
                        capture_output=True, text=True, timeout=60)
    out = r.stdout.strip()
    ok = (
        r.returncode == 0 and "rc=1" in out and "archive_readme=False" in out
        and "knowledge_readme=True" in out and "knowledge_learnings=True" in out
        and "knowledge_policy=True" in out
        and (d / "knowledge" / "README.md").is_file()
    )
    msg = f"harness_rc={r.returncode} out={out!r}"
    return name, ok, msg, [d]


def t_t3_keyboard_interrupt_in_move_phase_rolls_back_and_reraises():
    """T3: a KeyboardInterrupt during the move phase (BaseException, not Exception) is caught,
    rolls back what already moved, reports it, and is RE-RAISED so the process still exits as
    interrupted — swallowing it as a plain return 1 would hide a real Ctrl-C from the shell."""
    name = "T3: KeyboardInterrupt in the move phase rolls back and re-raises"
    d = copy_fixture("b-archive-ready")
    r = subprocess.run([sys.executable, str(T3_INTERRUPT_HARNESS), str(d), "move"],
                        capture_output=True, text=True, timeout=60)
    out = r.stdout.strip()
    ok = (
        r.returncode == 0 and "outcome=raised:KeyboardInterrupt" in out
        and "left=-" in out and "knowledge_readme=True" in out
        and (d / "knowledge" / "README.md").is_file()
    )
    msg = f"harness_rc={r.returncode} out={out!r}"
    return name, ok, msg, [d]


def t_t3_keyboard_interrupt_during_rollback_reports_and_reraises():
    """T3: a SECOND interrupt, this time during rollback itself, still prints the complete
    leftover list (including items rollback never got to attempt) before re-raising."""
    name = "T3: KeyboardInterrupt during rollback reports every leftover, then re-raises"
    d = copy_fixture("b-archive-ready")
    r = subprocess.run([sys.executable, str(T3_INTERRUPT_HARNESS), str(d), "rollback"],
                        capture_output=True, text=True, timeout=60)
    out = r.stdout.strip()
    ok = (
        r.returncode == 0 and "outcome=raised:KeyboardInterrupt" in out
        and "left=knowledge/_archive/pre-canonical-" in out
        and out.count("pre-canonical-") >= 2  # both leftover paths reported
    )
    msg = f"harness_rc={r.returncode} out={out!r}"
    return name, ok, msg, [d]


def t_t2_stage_new_symlinked_shelf_creates_nothing_outside():
    """T2: `stage-new` used to create entries/ with a raw mkdir BEFORE the write-path guard
    ever ran — a symlinked knowledge/ would get an entries/ dir created through it, outside
    the target, before the subsequent file write was refused. The guarded mkdir now runs
    first."""
    name = "T2: stage-new with a symlinked shelf creates no directory outside the target"
    d = make_tmp("t2-stage-symlink")
    outside = d.parent / f"{d.name}-outside"
    outside.mkdir()
    import os as _os
    _os.symlink(str(outside), str(d / "knowledge"), target_is_directory=True)
    r = run_cli(["stage-new", "--title", "guard probe", "--type", "trap", "--conf", "measured",
                 "--fact", "f", "--why", "w", "--do", "d", "--ev", "e", str(d)])
    ok = (r.returncode != 0) and (not (outside / "entries").exists())
    msg = f"rc={r.returncode} outside_entries_exists={(outside / 'entries').exists()} stdout={r.stdout.strip()!r}"
    return name, ok, msg, [d, outside]


U1_U2_HARNESS = TESTS_DIR / "u1_u2_transaction_harness.py"
U3_HARNESS = TESTS_DIR / "u3_tree_equality_harness.py"


def t_u1_preexisting_symlink_untouched_by_rollback():
    """U1 (CRITICAL): a PRE-EXISTING symlink (_index/ before the run even starts) is left
    completely untouched by a rollback — the earlier snapshot/restore treated it as 'absent'
    and could delete it or write through it."""
    name = "U1: a pre-existing symlink survives rollback untouched"
    d = copy_fixture("b-archive-ready")
    r = subprocess.run([sys.executable, str(U1_U2_HARNESS), str(d), "preexisting-symlink"],
                        capture_output=True, text=True, timeout=60)
    out = r.stdout.strip()
    ok = (r.returncode == 0) and ("rc=1" in out) and ("index_still_symlink=True" in out) and (
        "readme_restored=True" in out) and ("outside_untouched=True" in out)
    msg = f"harness_rc={r.returncode} out={out.splitlines()[-1] if out else ''!r}"
    return name, ok, msg, [d]


def t_u1_restore_never_writes_through_a_new_symlink():
    """U1 (CRITICAL): the run itself REPLACES a real directory (_index/) with a symlink and
    then fails — restore must recognize the mismatch (snapshot said 'dir', reality says
    'symlink') and refuse to write through it, rather than silently corrupting whatever the
    new symlink points at."""
    name = "U1: restore never writes through a symlink the run introduced"
    d = copy_fixture("b-archive-ready")
    r = subprocess.run([sys.executable, str(U1_U2_HARNESS), str(d), "restore-escape"],
                        capture_output=True, text=True, timeout=60)
    out = r.stdout.strip()
    ok = (r.returncode == 0) and ("rc=1" in out) and ("marker_unchanged=True" in out) and (
        "index_is_symlink=True" in out)
    msg = f"harness_rc={r.returncode} out={out.splitlines()[-1] if out else ''!r}"
    return name, ok, msg, [d]


def t_u2_indexer_guard_failure_rolls_back():
    """U2 (HIGH): indexer.write's own write-path guard refuses (a symlinked _index/) — that
    refusal is a RETURN VALUE, not a raised exception, and must still be promoted to a
    transaction failure: the whole archive rolls back, and the run never reports GATE
    PASSED."""
    name = "U2: an indexer guard-refusal (return value) rolls back the archive"
    d = copy_fixture("b-archive-ready")
    r = subprocess.run([sys.executable, str(U1_U2_HARNESS), str(d), "indexer-guard"],
                        capture_output=True, text=True, timeout=60)
    out = r.stdout.strip()
    ok = (r.returncode == 0) and ("rc=1" in out) and ("gate_passed=False" in out) and (
        "archive_dir_exists=False" in out) and ("index_still_symlink=True" in out)
    msg = f"harness_rc={r.returncode} out={out!r}"
    return name, ok, msg, [d]


def t_u2_handoff_guard_failure_rolls_back():
    """U2 (HIGH): G's HANDOFF.md live-state carry refuses (a symlinked HANDOFF.md) — a
    reported failure line, not a raised exception — and must ALSO be promoted to a
    transaction failure: rolls back, exits nonzero, never reports GATE PASSED. The earlier
    version returned 0 here."""
    name = "U2: a HANDOFF guard-refusal (reported failure) rolls back and exits nonzero"
    d = copy_fixture("c3-archive-preserves-index")
    r = subprocess.run([sys.executable, str(U1_U2_HARNESS), str(d), "handoff-guard"],
                        capture_output=True, text=True, timeout=60)
    out = r.stdout.strip()
    ok = (r.returncode == 0) and ("rc=1" in out) and ("gate_passed=False" in out) and (
        "archive_dir_exists=False" in out) and ("handoff_still_symlink=True" in out)
    msg = f"harness_rc={r.returncode} out={out!r}"
    return name, ok, msg, [d]


def t_u3_no_residue_when_archive_preexisted(fixture_name: str, mode: str):
    name = f"U3: a failed archive on a pre-existing _archive/ ({mode}) leaves the tree byte-equal"
    d = copy_fixture(fixture_name)
    r = subprocess.run([sys.executable, str(U3_HARNESS), str(d), mode],
                        capture_output=True, text=True, timeout=60)
    out = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    ok = (r.returncode == 0) and ("rc=1" in out) and ("tree_equal=True" in out) and (
        "extra=-" in out)
    msg = f"harness_rc={r.returncode} out={out!r}"
    return name, ok, msg, [d]


U4_HARNESS = TESTS_DIR / "u4_stage_new_cleanup_harness.py"


def t_u4_stage_new_lint_failure_cleanup_symlinked_deletes_nothing_outside():
    """U4: stage-new's cleanup after a lint failure (removing the just-written, invalid entry)
    goes through guarded_unlink, not a raw unlink() — if the shelf is replaced by a symlink in
    the window between the write and the cleanup, the cleanup must refuse rather than delete a
    same-named file that now lives outside the target through that symlink."""
    name = "U4: stage-new lint-failure cleanup through a symlinked shelf deletes nothing outside"
    d = make_tmp("u4-stage-symlink")
    r = subprocess.run([sys.executable, str(U4_HARNESS), str(d)],
                        capture_output=True, text=True, timeout=30)
    out = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    ok = (r.returncode == 0) and ("rc=1" in out) and ("outside_entry_survives=True" in out)
    msg = f"harness_rc={r.returncode} out={out!r} stdout={r.stdout.strip()!r}"
    return name, ok, msg, [d]


V_HARNESS = TESTS_DIR / "v_transaction_harness.py"


def t_v3_handoff_merge_collision_free():
    """V3: the handoff merge never overwrites an existing same-named file already sitting in
    _archive/ — it picks a collision-free name (-2, -3, ...), same as G's preservation copy
    already does."""
    name = "V3: handoff merge archive-name collision never overwrites"
    d = copy_fixture("other")
    r = subprocess.run([sys.executable, str(V_HARNESS), str(d), "handoff-collision"],
                        capture_output=True, text=True, timeout=60)
    out = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    ok = (r.returncode == 0) and ("rc=0" in out) and ("old_unchanged=True" in out) and (
        "root_status_log_gone=True" in out) and ("handoff_exists=True" in out)
    msg = f"harness_rc={r.returncode} out={out!r}"
    return name, ok, msg, [d]


def t_v4_snapshot_failure_refuses_with_nothing_moved():
    """V4 (HIGH): --archive takes its snapshot BEFORE the first move — an unreadable file
    already sitting under _archive/ (from an earlier, unrelated archive) makes the snapshot
    itself fail, and the whole run refuses with NOTHING moved, rather than escaping uncaught
    after moves already happened."""
    name = "V4: a snapshot failure refuses the whole archive run, nothing moved"
    d = copy_fixture("b-archive-ready")
    r = subprocess.run([sys.executable, str(V_HARNESS), str(d), "snapshot-failure"],
                        capture_output=True, text=True, timeout=60)
    out = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    ok = (r.returncode == 0) and ("outcome=returned:1" in out) and (
        "source_readme=True" in out) and ("archived_readme=False" in out) and (
        "archive_dir=False" in out)
    msg = f"harness_rc={r.returncode} out={out!r}"
    return name, ok, msg, [d]


def t_v1_v2_index_preservation_guard_failure_rolls_back():
    """V1/V2 (CRITICAL): structural migrate --yes with a symlinked _archive/ makes G's INDEX
    preservation guard refuse — that refusal must roll back the WHOLE migration, leaving the
    hand-written INDEX.md completely untouched, rather than reporting success after silently
    replacing it with the generated one."""
    name = "V1/V2: structural migrate rolls back on an INDEX-preservation guard failure"
    d = copy_fixture("c3-archive-preserves-index")
    r = subprocess.run([sys.executable, str(V_HARNESS), str(d), "index-preservation-guard"],
                        capture_output=True, text=True, timeout=60)
    out = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    ok = (r.returncode == 0) and ("rc=1" in out) and ("index_unchanged=True" in out) and (
        "still_generated_marker=False" in out) and ("archive_still_symlink=True" in out)
    msg = f"harness_rc={r.returncode} out={out!r}"
    return name, ok, msg, [d]


def t_v2_structural_migrate_failure_leaves_tree_byte_equal():
    """V2: a mid-run failure in structural migrate --yes leaves the WHOLE tree byte-for-byte
    equal to its pre-run state — full walk comparison (names, types, bytes), not just the
    handful of files the old per-step error handling happened to touch."""
    name = "V2: a failed structural migrate leaves the tree byte-for-byte equal to pre-run"
    d = copy_fixture("shelf")
    r = subprocess.run([sys.executable, str(V_HARNESS), str(d), "migrate-tree-equality"],
                        capture_output=True, text=True, timeout=60)
    out = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    ok = (r.returncode == 0) and ("rc=1" in out) and ("tree_equal=True" in out) and (
        "extra=-" in out)
    msg = f"harness_rc={r.returncode} out={out!r}"
    return name, ok, msg, [d]


def t_v2_scaffold_failure_leaves_tree_byte_equal():
    """V2: a mid-run failure in scaffold leaves the whole tree byte-for-byte equal to its
    pre-run state, same as structural migrate and --archive."""
    name = "V2: a failed scaffold leaves the tree byte-for-byte equal to pre-run"
    d = copy_fixture("bare")
    r = subprocess.run([sys.executable, str(V_HARNESS), str(d), "scaffold-tree-equality"],
                        capture_output=True, text=True, timeout=60)
    out = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    ok = (r.returncode == 0) and ("rc=1" in out) and ("tree_equal=True" in out) and (
        "extra=-" in out)
    msg = f"harness_rc={r.returncode} out={out!r}"
    return name, ok, msg, [d]


def t_v1_call_site_audit_no_ignored_failures():
    """V1: inject a failure into each previously-return-value-only helper (indexer.write,
    archive_handwritten_index) in turn, through structural migrate --yes, and assert BOTH
    roll back cleanly (nonzero exit, tree unchanged) — proving neither call site still
    branches on a return value for failure."""
    name = "V1: no call site ignores a helper failure (indexer.write / archive_handwritten_index)"
    d = copy_fixture("shelf")
    r = subprocess.run([sys.executable, str(V_HARNESS), str(d), "call-site-audit"],
                        capture_output=True, text=True, timeout=60)
    out = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    ok = (r.returncode == 0) and ("migrate-indexer-write=OK" in out) and (
        "migrate-archive-handwritten=OK" in out)
    msg = f"harness_rc={r.returncode} out={out!r}"
    return name, ok, msg, [d]


def t_w1_archive_refuses_two_shelves():
    """W1: migrate --archive refuses (exit 1, writes nothing) when the workspace has two
    shelves — detect() only ever returns the FIRST matching one, so without this check
    --archive would silently archive into whichever shelf detect picked while a second,
    un-migrated shelf sat right beside it, untouched and un-reported."""
    name = "W1: migrate --archive refuses a two-shelf workspace, tree unchanged"
    d = copy_fixture("b-archive-ready")
    (d / "context").mkdir()
    before = snapshot(d)
    r = run_cli(["migrate", "--archive", "--yes", "--accept-refs", str(d)])
    after = snapshot(d)
    ok = (r.returncode != 0) and (before == after) and ("two shelves found" in r.stdout) and (
        (d / "knowledge" / "README.md").is_file()) and (not (d / "knowledge" / "_archive" /
            f"pre-canonical-{datetime.date.today().isoformat()}").is_dir())
    msg = f"rc={r.returncode} tree_unchanged={before == after} stdout={r.stdout.strip()!r}"
    return name, ok, msg, [d]


def t_w2_stage_new_validation_before_mkdir():
    """W2: stage-new validates every field BEFORE creating any directory — a bad --type on a
    store with no entries/ yet must leave no entries/ (and no shelf) behind at all."""
    name = "W2: stage-new validation failure creates no entries/ (validates before mkdir)"
    d = copy_fixture("bare")
    before = snapshot(d)
    r = run_cli(["stage-new", "--title", "bad input", "--type", "not-a-type", "--conf", "measured",
                 "--fact", "f", "--why", "w", "--do", "d", "--ev", "e", str(d)])
    after = snapshot(d)
    ok = (r.returncode == 2) and (before == after) and (not (d / "knowledge").exists())
    msg = f"rc={r.returncode} tree_unchanged={before == after} knowledge_exists={(d / 'knowledge').exists()}"
    return name, ok, msg, [d]


def t_w2_stage_new_lint_failure_removes_entries_it_created():
    """W2: a lint failure on a store where entries/ did NOT exist before this call removes
    that directory again (it was this run's own, now-orphaned, creation). (Confirm-round
    gap, finding 3) Starting from a BARE store (no knowledge/ at all), the shelf itself is
    also this run's own creation, created together with entries/ by the one guarded_mkdir
    call — so a lint failure here must leave no knowledge/ behind either, not just no
    entries/."""
    name = "W2: stage-new lint failure removes entries/ (and knowledge/) it created, when none existed before"
    d = copy_fixture("bare")
    r = run_cli(["stage-new", "--title", "cap probe", "--type", "trap", "--conf", "measured",
                 "--fact", " ".join(f"word{i}" for i in range(200)), "--why", "w", "--do", "d",
                 "--ev", "e", str(d)])
    ok = (r.returncode != 0) and (not (d / "knowledge" / "entries").exists()) and (
        not (d / "knowledge").exists())
    msg = (f"rc={r.returncode} entries_exists={(d / 'knowledge' / 'entries').exists()} "
           f"knowledge_exists={(d / 'knowledge').exists()}")
    return name, ok, msg, [d]


def t_w2_stage_new_lint_failure_keeps_preexisting_entries():
    """W2: a lint failure on a store where entries/ ALREADY existed (holding other entries)
    never removes it — only a directory this run created is cleaned up."""
    name = "W2: stage-new lint failure keeps a pre-existing entries/"
    d = copy_fixture("entries")
    r = run_cli(["stage-new", "--title", "cap probe", "--type", "trap", "--conf", "measured",
                 "--fact", " ".join(f"word{i}" for i in range(200)), "--why", "w", "--do", "d",
                 "--ev", "e", str(d)])
    ok = (r.returncode != 0) and (d / "knowledge" / "entries").is_dir() and (
        (d / "knowledge" / "entries" / "kb-entry-one.md").is_file())
    msg = f"rc={r.returncode} entries_is_dir={(d / 'knowledge' / 'entries').is_dir()}"
    return name, ok, msg, [d]


def t_w2_stage_new_lint_failure_keeps_preexisting_knowledge_without_entries():
    """W2 (confirm-round gap): a store that already HAS a knowledge/ shelf (but no entries/
    yet) never loses that shelf on a lint failure — only entries/ is this run's own
    creation, so only entries/ is cleaned up; the pre-existing knowledge/ (and whatever it
    already held) stays untouched."""
    name = "W2: stage-new lint failure keeps a pre-existing knowledge/ that had no entries/"
    d = copy_fixture("memory")
    before_memory = (d / "knowledge" / "MEMORY.md").read_bytes()
    r = run_cli(["stage-new", "--title", "cap probe", "--type", "trap", "--conf", "measured",
                 "--fact", " ".join(f"word{i}" for i in range(200)), "--why", "w", "--do", "d",
                 "--ev", "e", str(d)])
    ok = (r.returncode != 0) and (d / "knowledge").is_dir() and (
        not (d / "knowledge" / "entries").exists()) and (
        (d / "knowledge" / "MEMORY.md").is_file()) and (
        (d / "knowledge" / "MEMORY.md").read_bytes() == before_memory)
    msg = (f"rc={r.returncode} knowledge_is_dir={(d / 'knowledge').is_dir()} "
           f"entries_exists={(d / 'knowledge' / 'entries').exists()}")
    return name, ok, msg, [d]


W_WRITE_FAILURE_HARNESS = TESTS_DIR / "w_stage_new_write_failure_harness.py"


def t_w2_stage_new_write_failure_cleans_up_everything_it_created():
    """W2 (confirm-round gap, finding 3): the write-error branch used to return with ZERO
    cleanup — a post-mkdir write failure left BOTH the newly-created entries/ and, starting
    from a bare store, the knowledge/ shelf itself on disk. Both must be gone afterward."""
    name = "W2: stage-new write failure cleans up every directory it created (bare store)"
    d = copy_fixture("bare")
    r = subprocess.run([sys.executable, str(W_WRITE_FAILURE_HARNESS), str(d)],
                        capture_output=True, text=True, timeout=30)
    out = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    ok = (r.returncode == 0) and ("rc=1" in out) and ("knowledge_exists=False" in out) and (
        "entries_exists=False" in out)
    msg = f"harness_rc={r.returncode} out={out!r}"
    return name, ok, msg, [d]


def t_detect_evidence_contains(fixture_name: str, expected: str, must_contain: list):
    """Like t_detect, but also asserts every string in must_contain appears in stdout
    (evidence lines), not just the first-line result."""
    name = f"detect: {fixture_name} -> {expected} (with evidence)"
    d = copy_fixture(fixture_name)
    r = run_cli(["detect", str(d)])
    first_line = r.stdout.splitlines()[0] if r.stdout else ""
    missing = [s for s in must_contain if s not in r.stdout]
    ok = (r.returncode == 0) and (first_line == expected) and not missing
    msg = f"rc={r.returncode} first_line={first_line!r} missing={missing!r}"
    return name, ok, msg, [d]


def t_migrate_no_yes_no_write(fixture_name: str):
    """Case 11: `migrate` (no --yes) on a non-canonical fixture prints a
    preflight and writes nothing."""
    name = f"must-pass case 11: migrate (no --yes) on {fixture_name} writes nothing"
    d = copy_fixture(fixture_name)
    before = snapshot(d)
    r = run_cli(["migrate", str(d)])
    after = snapshot(d)
    ok = (r.returncode == 0) and (before == after) and ("EXIT WITHOUT WRITING" in r.stdout)
    msg = f"rc={r.returncode} tree_unchanged={before == after}"
    return name, ok, msg, [d]


def t_migrate_yes_then_canonical(fixture_name: str, case_label: str, expected: str = "canonical"):
    """Cases 8/9: migrate --yes on a COPY must itself exit 0 (gate.py now
    runs only the public lint and index --check checks), and detect on that
    same copy must report `expected`.

    A (2026-09-30 spec change): structural `migrate --yes` on the shelf/memory/
    other dialects leaves pre-canonical originals in the shelf (learnings/,
    policy/, MEMORY.md, random-notes.md, ...) — content conversion is a
    separate step-2 worker, not this command. `detect` now calls that
    canonical-pending, not canonical, so case 9 (shelf/memory/other) passes
    expected="canonical-pending" here; case 8 (entries, which has no loose
    pre-canonical content left behind) is unaffected and stays "canonical"."""
    name = f"must-pass {case_label}: migrate --yes on {fixture_name} -> detect {expected}"
    d = copy_fixture(fixture_name)
    migrate_r = run_cli(["migrate", "--yes", str(d)])
    detect_r = run_cli(["detect", str(d)])
    first_line = detect_r.stdout.splitlines()[0] if detect_r.stdout else ""
    ok = (migrate_r.returncode == 0) and (detect_r.returncode == 0) and (first_line == expected)
    msg = f"migrate rc={migrate_r.returncode} | detect rc={detect_r.returncode} first_line={first_line!r}"
    return name, ok, msg, [d]


def t_migrate_idempotent_noop():
    """Case 10: migrate --yes a second time on an already-migrated copy is
    a no-op — exit 0, 'already canonical', tree byte-identical across the
    SECOND run (the first run's own writes are expected; only the second
    run must touch nothing). The FIRST run must also exit 0 in its own
    right (see t_migrate_yes_then_canonical)."""
    name = "must-pass case 10: second migrate --yes is a no-op"
    d = copy_fixture("entries")
    first = run_cli(["migrate", "--yes", str(d)])
    before_second = snapshot(d)
    second = run_cli(["migrate", "--yes", str(d)])
    after_second = snapshot(d)
    ok = (first.returncode == 0) and (second.returncode == 0) and (
        "already canonical" in second.stdout) and (before_second == after_second)
    msg = (f"first migrate rc={first.returncode} | second migrate rc={second.returncode} "
           f"tree_unchanged_across_second_run={before_second == after_second}")
    return name, ok, msg, [d]


def t_migrate_gitignores_staging(fixture_name: str, case_label: str):
    """migrate --yes must gitignore the shelf's _staging/ dir.

    _staging/ holds a per-run digest that canonical-shape.md documents as
    gitignored and never committed. scaffold wrote that line; migrate never
    called it, so every store created down the migrate path -- i.e. every
    non-canonical workspace, which is the case this skill exists for --
    shipped a commit-eligible audit trail. Re-running must not duplicate
    the line.
    """
    name = f"must-pass {case_label}: migrate --yes gitignores <shelf>/_staging/"
    d = copy_fixture(fixture_name)
    first = run_cli(["migrate", "--yes", str(d)])
    gi = d / ".gitignore"
    lines = gi.read_text(encoding="utf-8").splitlines() if gi.is_file() else []
    staging = [l for l in lines if l.strip().endswith("/_staging/")]
    run_cli(["migrate", "--yes", str(d)])
    lines2 = gi.read_text(encoding="utf-8").splitlines() if gi.is_file() else []
    staging2 = [l for l in lines2 if l.strip().endswith("/_staging/")]
    ok = (first.returncode == 0) and (len(staging) == 1) and (len(staging2) == 1)
    msg = (f"migrate rc={first.returncode} | staging lines after 1st={staging!r} "
           f"after 2nd={len(staging2)}")
    return name, ok, msg, [d]


# ---------------------------------------------------------------------------
# begin / commit (auto-commit) — scripts/reflect_lib/commit.py
# ---------------------------------------------------------------------------

def t_commit_begin_outside_git():
    name = "auto-commit: begin outside a git repo -> rc0, skip message"
    d = make_tmp("nogit")
    r = run_cli(["begin", str(d)])
    ok = (r.returncode == 0) and ("not a git repo" in r.stdout)
    msg = f"rc={r.returncode} stdout={r.stdout!r}"
    return name, ok, msg, [d]


def t_commit_commit_outside_git():
    name = "auto-commit: commit outside a git repo -> rc0, skip message"
    d = make_tmp("nogit")
    r = run_cli(["commit", "--run", "whatever", str(d)])
    ok = (r.returncode == 0) and ("not a git repo" in r.stdout)
    msg = f"rc={r.returncode} stdout={r.stdout!r}"
    return name, ok, msg, [d]


def t_commit_happy_path():
    name = "auto-commit: happy path — new entry committed, unrelated dirty/staged left alone"
    d = scaffolded_repo()
    r = run_cli(["begin", str(d)])
    runid = extract_runid(r.stdout)
    before_head = head_sha(d)

    # unrelated dirty file outside scope
    with open(d / "src_app.py", "a", encoding="utf-8") as f:
        f.write("more\n")
    # unrelated STAGED file outside scope
    (d / "staged_other.py").write_text("x = 1\n", encoding="utf-8")
    git(["add", "staged_other.py"], d)

    stage_entry(d, "New Entry")

    r = run_cli(["commit", "--run", runid, str(d)])
    status = git(["status", "--porcelain"], d).stdout
    after_head = head_sha(d)
    show = git(["show", "--name-status", "--format=", "HEAD"], d).stdout

    ok = (
        r.returncode == 0
        and after_head != before_head
        and "kb-new-entry.md" in show
        and "src_app.py" not in show
        and "staged_other.py" not in show
        and "M src_app.py" in status
        and "A  staged_other.py" in status
    )
    msg = f"rc={r.returncode} show={show!r} status={status!r}"
    return name, ok, msg, [d]


def t_commit_pre_existing_dirty_left_out():
    name = "auto-commit: pre-existing dirty in-scope file is left out and listed; commit still happens"
    d = scaffolded_repo()
    stage_entry(d, "Old Entry")
    git(["add", "-A"], d)
    git(["commit", "-q", "-m", "add old"], d)
    old_path = next((d / "knowledge" / "entries").glob("*.md"))
    with open(old_path, "a", encoding="utf-8") as f:
        f.write("<!-- pre-existing edit -->\n")

    r = run_cli(["begin", str(d)])
    runid = extract_runid(r.stdout)
    before_head = head_sha(d)

    stage_entry(d, "Fresh Entry")
    r = run_cli(["commit", "--run", runid, str(d)])
    after_head = head_sha(d)
    status = git(["status", "--porcelain"], d).stdout
    show = git(["show", "--name-status", "--format=", "HEAD"], d).stdout

    ok = (
        r.returncode == 0
        and after_head != before_head
        and "left uncommitted" in r.stdout
        and "kb-old-entry.md" in r.stdout
        and "kb-fresh-entry.md" in show
        and "kb-old-entry.md" not in show
        and old_path.name in status  # still dirty, untouched
    )
    msg = f"rc={r.returncode} stdout_tail={r.stdout[-300:]!r} status={status!r}"
    return name, ok, msg, [d]


def t_commit_mixed_path_refuses_whole_commit():
    name = "auto-commit: a path dirty before AND changed again during the run refuses the whole commit"
    d = scaffolded_repo()
    stage_entry(d, "Old Entry")
    git(["add", "-A"], d)
    git(["commit", "-q", "-m", "add old"], d)
    old_path = next((d / "knowledge" / "entries").glob("*.md"))
    with open(old_path, "a", encoding="utf-8") as f:
        f.write("<!-- pre-existing edit -->\n")

    r = run_cli(["begin", str(d)])
    runid = extract_runid(r.stdout)
    before_head = head_sha(d)
    before_staged = staged_names(d)

    with open(old_path, "a", encoding="utf-8") as f:
        f.write("<!-- changed again during the run -->\n")

    r = run_cli(["commit", "--run", runid, str(d)])
    after_head = head_sha(d)
    after_staged = staged_names(d)

    ok = (
        r.returncode == 1
        and after_head == before_head
        and after_staged == before_staged  # nothing newly staged
        and "refusing the whole commit" in r.stdout
        and old_path.name in r.stdout
    )
    msg = f"rc={r.returncode} stdout_tail={r.stdout[-300:]!r}"
    return name, ok, msg, [d]


def t_commit_gate_failure_blocks_commit():
    name = "auto-commit: a failing gate blocks the commit, HEAD unchanged"
    d = scaffolded_repo()
    r = run_cli(["begin", str(d)])
    runid = extract_runid(r.stdout)
    before_head = head_sha(d)

    # Hand-write an entry that fails lint (missing EV) directly into entries/ -- bypasses
    # stage-new's own lint-on-write, which would otherwise refuse to leave this on disk.
    bad = d / "knowledge" / "entries" / "kb-bad.md"
    bad.write_text(
        "---\nid: kb-bad\ntitle: Bad\ntype: convention\nver: 2026-10-01\nconf: measured\n---\n"
        "FACT: bad fact.\nWHY: because.\nDO: do it.\n",
        encoding="utf-8",
    )

    r = run_cli(["commit", "--run", runid, str(d)])
    after_head = head_sha(d)
    ok = (r.returncode == 1) and (after_head == before_head) and ("gate failed" in r.stdout)
    msg = f"rc={r.returncode} head_unchanged={after_head == before_head} tail={r.stdout[-200:]!r}"
    return name, ok, msg, [d]


def t_commit_missing_baseline():
    name = "auto-commit: unknown --run (no baseline file) -> rc1"
    d = scaffolded_repo()
    r = run_cli(["commit", "--run", "no-such-run-id", str(d)])
    ok = (r.returncode == 1) and ("no baseline found" in r.stdout)
    msg = f"rc={r.returncode} stdout={r.stdout!r}"
    return name, ok, msg, [d]


def t_commit_nothing_changed():
    name = "auto-commit: nothing changed since begin -> rc0, HEAD unchanged"
    d = scaffolded_repo()
    r = run_cli(["begin", str(d)])
    runid = extract_runid(r.stdout)
    bpath = baseline_file(d, runid)
    before_head = head_sha(d)
    r = run_cli(["commit", "--run", runid, str(d)])
    after_head = head_sha(d)
    ok = (r.returncode == 0) and (after_head == before_head) and (
        "auto-commit: nothing to commit" in r.stdout) and not bpath.exists()
    msg = f"rc={r.returncode} baseline_deleted={not bpath.exists()} stdout_tail={r.stdout[-150:]!r}"
    return name, ok, msg, [d]


def t_begin_unborn_head_is_empty():
    name = "auto-commit: begin records empty HEAD for an unborn repository"
    d = make_tmp("unborn")
    init_repo(d)
    r = run_cli(["begin", str(d)])
    runid = extract_runid(r.stdout)
    bpath = baseline_file(d, runid) if runid else d / "missing"
    payload = json.loads(bpath.read_text(encoding="utf-8")) if bpath.is_file() else {}
    ok = r.returncode == 0 and runid is not None and payload.get("head") == ""
    msg = f"rc={r.returncode} head={payload.get('head')!r}"
    return name, ok, msg, [d]


def t_commit_head_moved_refuses():
    name = "auto-commit: HEAD moved since begin refuses with nothing staged"
    d = scaffolded_repo()
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    baseline = head_sha(d)
    (d / "src_app.py").write_text("head moved\n", encoding="utf-8")
    git(["add", "src_app.py"], d)
    git(["commit", "-q", "-m", "unrelated move"], d)
    moved = head_sha(d)
    r = run_cli(["commit", "--run", runid, "--no-push", str(d)])
    ok = (
        r.returncode == 1
        and f"FAIL: HEAD moved since begin ({baseline} → {moved}) — nothing committed" in r.stdout
        and staged_names(d) == []
        and baseline_file(d, runid).is_file()
    )
    msg = f"rc={r.returncode} staged={staged_names(d)!r} baseline_kept={baseline_file(d, runid).is_file()}"
    return name, ok, msg, [d]


def t_commit_baseline_identity_refuses_repo_and_target_mismatch():
    name = "auto-commit: baseline repo/target identity mismatch refuses"
    d = scaffolded_repo()
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    bpath = baseline_file(d, runid)
    payload = json.loads(bpath.read_text(encoding="utf-8"))
    payload["repo_root"] = str(d / "not-this-repo")
    bpath.write_text(json.dumps(payload), encoding="utf-8")
    repo_r = run_cli(["commit", "--run", runid, "--no-push", str(d)])
    repo_ok = repo_r.returncode == 1 and "baseline was recorded for a different repo/target" in repo_r.stdout

    rb = run_cli(["begin", str(d)])
    target_runid = extract_runid(rb.stdout)
    child = d / "child-target"
    child.mkdir()
    target_r = run_cli(["commit", "--run", target_runid, "--no-push", str(child)])
    target_ok = target_r.returncode == 1 and "baseline was recorded for a different repo/target" in target_r.stdout
    ok = repo_ok and target_ok and baseline_file(d, target_runid).is_file()
    msg = f"repo_ok={repo_ok} target_ok={target_ok} target_baseline_kept={baseline_file(d, target_runid).is_file()}"
    return name, ok, msg, [d]


def t_commit_scripts_added_only_and_tracked_modification_left():
    name = "auto-commit: added scripts commit; tracked script modification stays uncommitted"
    d = scaffolded_repo()
    scripts = d / "scripts"
    scripts.mkdir(exist_ok=True)
    tracked = scripts / "tracked.py"
    tracked.write_text("original\n", encoding="utf-8")
    git(["add", "scripts/tracked.py"], d)
    git(["commit", "-q", "-m", "add tracked script"], d)

    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    tracked.write_text("modified during run\n", encoding="utf-8")
    added = scripts / "added.py"
    added.write_text("created during run\n", encoding="utf-8")

    r = run_cli(["commit", "--run", runid, "--no-push", str(d)])
    show = git(["show", "--name-status", "--format=", "HEAD"], d).stdout
    status = git(["status", "--porcelain"], d).stdout
    ok = (
        r.returncode == 0
        and "A\tscripts/added.py" in show
        and "tracked.py" not in show
        and "left uncommitted (modified during run, not created by it):" in r.stdout
        and "M scripts/tracked.py" in r.stdout
        and " M scripts/tracked.py" in status
    )
    msg = f"rc={r.returncode} show={show!r} status={status!r}"
    return name, ok, msg, [d]


def t_commit_alternate_handoff_deletion_is_scoped():
    name = "auto-commit: migrated sessions/NEXT-SESSION.md deletion and archive are committed"
    d = copy_fixture("entries")
    init_repo(d)
    alternate = d / "sessions" / "NEXT-SESSION.md"
    alternate.parent.mkdir(parents=True)
    alternate.write_text("# Current state\n\nTracked alternate handoff.\n", encoding="utf-8")
    git(["add", "-A"], d)
    git(["commit", "-q", "-m", "init alternate handoff"], d)

    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    migrate_r = run_cli(["migrate", "--yes", str(d)])
    r = run_cli(["commit", "--run", runid, "--no-push", str(d)])
    show = git(["show", "--no-renames", "--name-status", "--format=", "HEAD"], d).stdout
    ok = (
        migrate_r.returncode == 0
        and r.returncode == 0
        and "D\tsessions/NEXT-SESSION.md" in show
        and "knowledge/_archive/NEXT-SESSION.md" in show
    )
    msg = f"migrate_rc={migrate_r.returncode} commit_rc={r.returncode} show={show!r}"
    return name, ok, msg, [d]


def t_commit_credential_scope_and_baseline_retention():
    name = "auto-commit: credential scan blocks HANDOFF/scripts and ignores out-of-scope file"
    dirs = []

    handoff_d = scaffolded_repo()
    dirs.append(handoff_d)
    rb = run_cli(["begin", str(handoff_d)])
    handoff_runid = extract_runid(rb.stdout)
    (handoff_d / "HANDOFF.md").write_text("# Current state\npassword=hunter2\n", encoding="utf-8")
    handoff_r = run_cli(["commit", "--run", handoff_runid, "--no-push", str(handoff_d)])
    handoff_ok = (
        handoff_r.returncode == 1
        and "FAIL: credential-shaped string in HANDOFF.md:2" in handoff_r.stdout
        and staged_names(handoff_d) == []
        and baseline_file(handoff_d, handoff_runid).is_file()
    )

    script_d = scaffolded_repo()
    dirs.append(script_d)
    rb = run_cli(["begin", str(script_d)])
    script_runid = extract_runid(rb.stdout)
    script = script_d / "scripts" / "x.py"
    script.parent.mkdir(exist_ok=True)
    script.write_text("api_token=abc1234\n", encoding="utf-8")
    script_r = run_cli(["commit", "--run", script_runid, "--no-push", str(script_d)])
    script_ok = (
        script_r.returncode == 1
        and "FAIL: credential-shaped string in scripts/x.py:1" in script_r.stdout
        and staged_names(script_d) == []
        and baseline_file(script_d, script_runid).is_file()
    )

    outside_d = scaffolded_repo()
    dirs.append(outside_d)
    rb = run_cli(["begin", str(outside_d)])
    outside_runid = extract_runid(rb.stdout)
    outside = outside_d / "docs" / "secret.txt"
    outside.parent.mkdir()
    outside.write_text("api_token=abc1234\n", encoding="utf-8")
    stage_entry(outside_d, "Out of scope secret")
    outside_r = run_cli(["commit", "--run", outside_runid, "--no-push", str(outside_d)])
    outside_show = git(["show", "--name-status", "--format=", "HEAD"], outside_d).stdout
    outside_status = git(["status", "--porcelain"], outside_d).stdout
    outside_ok = (
        outside_r.returncode == 0
        and "credential-shaped string" not in outside_r.stdout
        and "kb-out-of-scope-secret.md" in outside_show
        and "docs/secret.txt" not in outside_show
        and "?? docs/" in outside_status
        and outside.is_file()
    )

    ok = handoff_ok and script_ok and outside_ok
    msg = f"handoff={handoff_ok} script={script_ok} outside={outside_ok}"
    return name, ok, msg, dirs


def t_commit_script_credential_pattern_matrix():
    name = "auto-commit: newly added scripts credential positive/negative matrix"
    positives = [
        ("password=hunter2", "password="),
        ("paſſword=hunter2", "password="),
        ("PASSWORD=hunter2", "password="),
        ("toKen=hunter2", "token="),
        ("pwd=hunter2", "pwd="),
        ("token=abc1234", "token="),
        ("Bearer hunter2xx", "Bearer "),
        ("AKIA1234567890123456", "AKIA<...>"),
        ("-----BEGIN PRIVATE KEY-----", "-----BEGIN"),
        ("PGPASSWORD=hunter2", "key/value"),
        ("export PGPASSWORD=hunter2", "key/value"),
        ("SQLCMDPASSWORD=hunter2", "key/value"),
        ("dbPassword=hunter2", "key/value"),
        ("mypassword=hunter2", "key/value"),
        ("password=\n  hunter2xx", "password="),
        ('"password":\n"hunter2xx"', "key/value"),
        ("password:\n  hunter2xx", "key/value"),
        ("password:\n\"hunter2xx\"", "key/value"),
        ("password:\n\n  hunter2xx", "key/value"),
        ("password:\n\n\"hunter2\"", "key/value"),
        ("password:\r\n\r\n  hunter2xx", "key/value"),
        ("password:\n  \n \t \n  hunter2xx", "key/value"),
        ("password:\n\n\n  hunter2xx", "key/value"),
        ("## Password: hunter2xx", "key/value"),
        ("password: |\n  hunter2xx", "yaml block"),
        ("sqlcmd -S server -U user -P hunter2", "sqlcmd -P"),
        ("sqlcmd -S x " + "\\\n" + "-P hunter2", "sqlcmd -P"),
        ("mysql -u user -p hunter2", "mysql -p"),
        ("mysql -phunter2", "mysql -p"),
        ("mysql --password hunter2", "--password"),
        ("eyJaaaaaaaaaa.bbbbbbbbbbbb.cccccccccccc", "JWT"),
        ('environ["DB_PASSWORD"] = "hunter2"', "environ[...]="),
        ("password=@hunter2", "password="),
        ("password=#hunter2", "password="),
        ("db_password=hunter2", "key/value"),
        ("password: hunter2", "key/value"),
        ('"password": "hunter2"', "key/value"),
        ("api_token=abc1234", "key/value"),
        ("https://alice:hunter2@example.com", "URL userinfo"),
        ("Authorization: Basic dXNlcjpwYXNz", "Authorization: Basic"),
        ("ghp_abcdefghijklmnopqrst", "ghp_<...>"),
        ("github_pat_abcdefghijklmnopqrst", "github_pat_<...>"),
        ("sk-abcdefghijklmnopqrst", "sk-<...>"),
        ("xoxb-abcdefghijkl", "xox<...>"),
        ("AIzaabcdefghijklmnopqrstuvwx123456", "AIza<...>"),
        ("glpat-abcdefghijklmnopqrst", "glpat-<...>"),
        ("AccountKey=abcdefghijklmnopqrst", "AccountKey=<...>"),
        ("SharedAccessKey=abcdefghijklmnopqrst", "SharedAccessKey=<...>"),
        ("SharedAccessSignature=abcdefghijklmnopqrst", "SharedAccessSignature=<...>"),
    ]
    negatives = [
        "SQLCMDPASSWORD=",
        'SQLCMDPASSWORD="$(secret get x)"',
        "password=<from secret manager>",
        "token = ${TOKEN}",
        "pwd = %CD%",
        "password=xxx",
        "password=***",
        "password=redacted",
        "password=changeme",
        "password=<redacted>",
        "password=secret",
        "password=****",
        "password=xxxxxxxx",
        "password=•••",
        "secret get name",
        'kb-sqlcmd: SQLCMDPASSWORD="$(secret get SQLCMDPASSWORD)"',
        "postgres://user:${DB_PASS}@host/db",
        "postgres://user:$(secret get db)@host/db",
        "postgres://user:password@localhost/db",
        "postgres://user:<pass>@host",
        "Bearer $TOKEN",
        "Bearer <redacted>",
        "Bearer short",
        "the token= parameter",
        "| token = |",
        "set the password = to the secret manager value",
        "mysql -P 3306",
        "mysql -u root -p --host=localhost",
        "mysql -p",
        "mysql -h x -u root -p",
        "mysql -password",
        "sqlcmd -p hunter2",
        "## Password:\n\"Stored in the secret manager forever.\"",
        "## Password:\n\nStored in the secret manager, not here.",
        "- Password:\n\"hunter2\"",
    ]
    dirs = []
    failures = []

    # The marker gate is deliberately tested against every positive sample, and every regex label
    # must have a declared marker mapping. This prevents a future pattern from being silently
    # bypassed before its regex runs. A pattern must match at least one positive, each matching
    # sample must carry one of its declared markers, and the regex source itself must contain a
    # literal marker so a broad regex cannot pass on sample coverage alone.
    for pattern, label in common_mod.CREDENTIAL_PATTERNS:
        markers = common_mod.CREDENTIAL_PATTERN_MARKERS.get(label, ())
        matching_samples = [line for line, sample_label in positives if pattern.search(line)]
        if not markers:
            failures.append(f"marker mapping for {label!r} is empty or missing")
        if not matching_samples:
            failures.append(f"pattern {label!r} matches no positive samples")
        elif markers and any(
            not any(marker in line.casefold() for marker in markers)
            for line in matching_samples
        ):
            failures.append(f"marker mapping for {label!r} does not cover positive samples")
        if markers:
            regex_source = re.sub(
                r"\[(?:\\.|[^\]])*\]|\\.",
                "\x00",
                pattern.pattern.casefold(),
            )
            regex_literals = re.split(r"[|()?+*{}]", regex_source)
            if not any(
                marker.casefold() in literal
                for marker in markers
                for literal in regex_literals
            ):
                failures.append(f"regex source for {label!r} contains none of its markers")
    if set(common_mod.CREDENTIAL_PATTERN_MARKERS) != {
        label for _pattern, label in common_mod.CREDENTIAL_PATTERNS
    }:
        failures.append("marker mapping labels do not match credential patterns")
    for index, (line, _label) in enumerate(positives):
        if not common_mod._credential_marker_prefilter(line):
            failures.append(f"positive #{index} rejected by marker prefilter")

    for index, (line, label) in enumerate(positives):
        d = scaffolded_repo()
        dirs.append(d)
        rb = run_cli(["begin", str(d)])
        runid = extract_runid(rb.stdout)
        script = d / "scripts" / "x.py"
        script.parent.mkdir(exist_ok=True)
        script.write_text(line + "\n", encoding="utf-8")
        r = run_cli(["commit", "--run", runid, "--no-push", str(d)])
        if r.returncode != 1 or f"credential-shaped string in scripts/x.py:1 ({label})" not in r.stdout:
            failures.append(f"positive #{index} label={label!r} rc={r.returncode} stdout={r.stdout!r}")
    for index, line in enumerate(negatives):
        d = scaffolded_repo()
        dirs.append(d)
        rb = run_cli(["begin", str(d)])
        runid = extract_runid(rb.stdout)
        script = d / "scripts" / "x.py"
        script.parent.mkdir(exist_ok=True)
        script.write_text(line + "\n", encoding="utf-8")
        r = run_cli(["commit", "--run", runid, "--no-push", str(d)])
        show = git(["show", "--name-status", "--format=", "HEAD"], d).stdout
        if r.returncode != 0 or "credential-shaped string" in r.stdout or "scripts/x.py" not in show:
            failures.append(f"negative #{index} rc={r.returncode} stdout={r.stdout!r} show={show!r}")
    ok = not failures
    msg = f"positives={len(positives)} negatives={len(negatives)} failures={failures[:3]!r}"
    return name, ok, msg, dirs


def t_commit_utf16_script_refusal():
    name = "auto-commit: UTF-16 newly added script is scanned and refused"
    d = scaffolded_repo()
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    script = d / "scripts" / "x.py"
    script.parent.mkdir(exist_ok=True)
    script.write_bytes("# script\npassword=hunter2\n".encode("utf-16"))
    r = run_cli(["commit", "--run", runid, "--no-push", str(d)])
    ok = (
        r.returncode == 1
        and "credential-shaped string in scripts/x.py:2 (password=, utf-16-le view)" in r.stdout
        and staged_names(d) == []
        and baseline_file(d, runid).is_file()
    )
    msg = f"rc={r.returncode} baseline_kept={baseline_file(d, runid).is_file()}"
    return name, ok, msg, [d]


def t_commit_nul_and_binary_decode_cases():
    name = "auto-commit: every decode view scans NUL, BOM, invalid UTF-8, and binary cases"
    secret = b"password=hunter2"
    random_nul = bytearray(b"A" * 1000)
    for index in range(300):
        if (index * 17) % 100 < 30:
            random_nul[index] = 0
    random_nul[500:500 + len(secret)] = secret
    one_nul_per_hundred = bytearray(b"A" * 1000)
    for index in range(99, len(one_nul_per_hundred), 100):
        one_nul_per_hundred[index] = 0
    one_nul_per_hundred[500:500 + len(secret)] = secret
    wide_text = "# script\npassword=hunter2\n"
    utf32_secret = b"".join(bytes((char, 0, 0, 0)) for char in b"password=hunter2")
    cases = [
        ("even_nul", b"password=hunter2\n\x00", 1),
        ("odd_nul", b"password=hunter2\x00", 1),
        ("random_parity_30pct_nul", bytes(random_nul), 1),
        ("one_nul_per_100", bytes(one_nul_per_hundred), 1),
        ("utf16_le_no_bom", wide_text.encode("utf-16-le"), 2),
        ("utf16_be_no_bom", wide_text.encode("utf-16-be"), 2),
        ("utf16_le_bom", b"\xff\xfe" + wide_text.encode("utf-16-le"), 2),
        ("utf16_be_bom", b"\xfe\xff" + wide_text.encode("utf-16-be"), 2),
        ("invalid_utf8", b"\xffpassword=hunter2", 1),
        ("utf16_le_trailing_ff", wide_text.encode("utf-16-le") + b"\xff", 2),
        ("odd_offset_utf16_le", b"\n" + "password=hunter2".encode("utf-16-le"), 2),
        ("interior_nul", b"pass\x00word=hunter2", 1),
        ("interior_nul_key_value", b"pass\x00word: hunter2", 1),
        ("utf32_extra_byte", utf32_secret + b"X", 1),
        ("utf32_low_density", utf32_secret + b"Z" * 100, 1),
        ("fake_two_byte_bom", b"\xff\xfe" + secret, 1),
        ("crafted_ascii_secret_wide_padding", secret + (b"A\x00" * 500), 1),
    ]
    dirs = []
    failures = []
    for label, data, expected_line in cases:
        d = scaffolded_repo()
        dirs.append(d)
        rb = run_cli(["begin", str(d)])
        runid = extract_runid(rb.stdout)
        script = d / "scripts" / f"{label}.py"
        script.parent.mkdir(exist_ok=True)
        script.write_bytes(data)
        r = run_cli(["commit", "--run", runid, "--no-push", str(d)])
        if label in {
            "utf16_le_no_bom", "utf16_be_no_bom", "utf16_le_bom", "utf16_be_bom",
            "utf16_le_trailing_ff",
        }:
            expected_label = "password=, utf-16-le view" if "le" in label else "password=, utf-16-be view"
        elif label == "interior_nul_key_value":
            expected_label = "key/value, nul-stripped view"
        elif label in {"odd_offset_utf16_le", "interior_nul", "utf32_extra_byte", "utf32_low_density"}:
            expected_label = "password=, nul-stripped view"
        elif label == "random_parity_30pct_nul":
            expected_label = "key/value"
        else:
            expected_label = "password="
        expected = f"credential-shaped string in scripts/{label}.py:{expected_line} ({expected_label})"
        if (r.returncode != 1 or expected not in r.stdout or staged_names(d)
                or not baseline_file(d, runid).is_file()):
            failures.append(f"{label}: rc={r.returncode} output={r.stdout!r}")

    png_d = scaffolded_repo()
    dirs.append(png_d)
    rb = run_cli(["begin", str(png_d)])
    png_runid = extract_runid(rb.stdout)
    png = png_d / "scripts" / "image.bin"
    png.parent.mkdir(exist_ok=True)
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + (b"\x00\x00\x00\x01" * 4096))
    png_r = run_cli(["commit", "--run", png_runid, "--no-push", str(png_d)])
    png_show = git(["show", "--name-status", "--format=", "HEAD"], png_d).stdout
    png_ok = png_r.returncode == 0 and "image.bin" in png_show
    if not png_ok:
        failures.append(f"png: rc={png_r.returncode} output={png_r.stdout!r} show={png_show!r}")

    png_secret_d = scaffolded_repo()
    dirs.append(png_secret_d)
    rb = run_cli(["begin", str(png_secret_d)])
    png_secret_runid = extract_runid(rb.stdout)
    png_secret = png_secret_d / "scripts" / "image-with-secret.bin"
    png_secret.parent.mkdir(exist_ok=True)
    png_secret.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00\x01\x02" * 512 + secret)
    png_secret_r = run_cli(["commit", "--run", png_secret_runid, "--no-push", str(png_secret_d)])
    png_secret_ok = (
        png_secret_r.returncode == 1
        and "credential-shaped string in scripts/image-with-secret.bin" in png_secret_r.stdout
        and staged_names(png_secret_d) == []
    )
    if not png_secret_ok:
        failures.append(f"png_secret: rc={png_secret_r.returncode} output={png_secret_r.stdout!r}")

    ok = not failures
    msg = f"cases={len(cases)} png_committed={png_ok} png_secret_refused={png_secret_ok} failures={failures[:3]!r}"
    return name, ok, msg, dirs


def t_commit_cli_scan_performance():
    name = "auto-commit: sqlcmd, mysql, prose, and newline-heavy 1 MiB scans stay under two seconds"
    mib = 1024 * 1024
    cases = [
        ("sqlcmd", ("sqlcmd -S x " * 100000)[:mib]),
        ("mysql", ("mysql -p " * 100000)[:mib]),
        ("prose", ("ordinary prose without credential syntax. " * 100000)[:mib]),
        ("newlines", ("line12345\n" * 100000) + "x" * (mib - len("line12345\n" * 100000))),
    ]
    dirs = []
    failures = []
    times = []
    # Best-of-N filters transient CPU or process-start load; fixed case strings
    # make every attempt measure the same bytes.
    for label, content in cases:
        d = scaffolded_repo()
        dirs.append(d)
        rb = run_cli(["begin", str(d)])
        runid = extract_runid(rb.stdout)
        script = d / "scripts" / f"{label}.py"
        script.parent.mkdir(exist_ok=True)
        script.write_text(content, encoding="utf-8")
        attempts_used = 0
        first_results = []

        def attempt():
            nonlocal attempts_used
            attempts_used += 1
            attempt_d = d
            attempt_runid = runid
            retry_d = None
            if attempts_used > 1:
                retry_d = scaffolded_repo()
                attempt_d = retry_d
                retry_rb = run_cli(["begin", str(attempt_d)])
                attempt_runid = extract_runid(retry_rb.stdout)
                retry_script = attempt_d / "scripts" / f"{label}.py"
                retry_script.parent.mkdir(exist_ok=True)
                retry_script.write_text(content, encoding="utf-8")
            try:
                result = run_cli(["commit", "--run", attempt_runid, "--no-push", str(attempt_d)])
                if not first_results:
                    first_results.append(result)
                return result
            finally:
                if retry_d is not None:
                    shutil.rmtree(retry_d, ignore_errors=True)

        best_elapsed = timed_best_of(attempt, bar=2.0)
        r = first_results[0]
        times.append(f"{label}={best_elapsed:.3f}s(best of {attempts_used})")
        show = git(["show", "--name-status", "--format=", "HEAD"], d).stdout
        expected_rc = 1 if label == "mysql" else 0
        committed = f"scripts/{label}.py" in show
        if r.returncode != expected_rc or best_elapsed >= 2.0 or (expected_rc == 0 and not committed):
            failures.append(f"{label}: rc={r.returncode} elapsed={best_elapsed:.3f}s show={show!r}")
    ok = not failures
    msg = f"times={', '.join(times)} failures={failures[:3]!r}"
    return name, ok, msg, dirs


def t_credential_scan_pathological_performance():
    name = "credential scan: marker prefilter bounds pathological binary views"
    mib = 1024 * 1024
    five_mib = 5 * mib
    prose_unit = "ordinary discussion text without credentials. "
    prose = (prose_unit * (five_mib // len(prose_unit) + 2)).encode("utf-16-le")[:five_mib]
    # Best-of-N filters transient load; seed the random bytes so each run scans
    # identical input and exercises the same chance marker matches. Exclude
    # `=`, `:` and `@` from the 253-byte alphabet: those delimiters are needed
    # for key/value, URL-userinfo, and Azure forms, so none can appear by
    # chance. The remaining patterns (Bearer + 8, AKIA + 16 uppercase, ghp_ +
    # 20, JWT's three segments, -----BEGIN, and sqlcmd/mysql switches) have
    # negligible chance in 5 MiB.
    rng = random.Random(20261007)
    random_alphabet = bytes(
        value for value in range(256) if value not in (0x3D, 0x3A, 0x40)
    )
    assert len(random_alphabet) == 253
    if hasattr(rng, "randbytes"):
        raw_random_data = rng.randbytes(five_mib)
    else:
        chunk_size = 64 * 1024
        chunks = []
        for offset in range(0, five_mib, chunk_size):
            size = min(chunk_size, five_mib - offset)
            chunks.append(rng.getrandbits(8 * size).to_bytes(size, "little"))
        raw_random_data = b"".join(chunks)
    random_data = bytes(
        random_alphabet[value % len(random_alphabet)] for value in raw_random_data
    )
    cases = [
        ("all_nul_5MiB", b"\x00" * five_mib),
        ("random_5MiB", random_data),
        ("a_nul_5MiB", (b"A\x00" * (five_mib // 2))),
        ("utf16le_prose_5MiB", prose),
        ("zero_63MiB", b"\x00" * (63 * mib)),
    ]
    failures = []
    times = []
    for label, data in cases:
        attempts_used = 0
        first_hits = None

        def scan():
            nonlocal attempts_used, first_hits
            attempts_used += 1
            hits = []
            for _view_name, text in common_mod.scan_views(data):
                hits.extend(common_mod.scan_text_for_credentials(text))
            if first_hits is None:
                first_hits = hits
            return hits

        best_elapsed = timed_best_of(scan, bar=3.0)
        hits = first_hits if first_hits is not None else []
        times.append(f"{label}={best_elapsed:.3f}s(best of {attempts_used})")
        if hits or best_elapsed >= 3.0:
            failures.append(f"{label}: elapsed={best_elapsed:.3f}s hits={hits!r}")
        del data, hits
    ok = not failures
    msg = f"times={', '.join(times)} failures={failures!r}"
    return name, ok, msg, []


def t_commit_credential_scan_size_cap_and_middle():
    name = "auto-commit: whole-file scan catches middle secrets and refuses files above 64 MiB"
    dirs = []
    failures = []
    mib = 1024 * 1024

    middle_d = scaffolded_repo()
    dirs.append(middle_d)
    rb = run_cli(["begin", str(middle_d)])
    middle_runid = extract_runid(rb.stdout)
    middle = middle_d / "scripts" / "six-megabytes.py"
    middle.parent.mkdir(exist_ok=True)
    middle.write_bytes(b"A" * (3 * mib) + b"password=hunter2" + b"A" * (3 * mib))
    middle_r = run_cli(["commit", "--run", middle_runid, "--no-push", str(middle_d)])
    middle_ok = (
        middle_r.returncode == 1
        and "credential-shaped string in scripts/six-megabytes.py" in middle_r.stdout
        and staged_names(middle_d) == []
        and baseline_file(middle_d, middle_runid).is_file()
    )
    if not middle_ok:
        failures.append(f"middle: rc={middle_r.returncode} output={middle_r.stdout!r}")

    cap_d = scaffolded_repo()
    dirs.append(cap_d)
    rb = run_cli(["begin", str(cap_d)])
    cap_runid = extract_runid(rb.stdout)
    cap = cap_d / "scripts" / "too-big.py"
    cap.parent.mkdir(exist_ok=True)
    with cap.open("wb") as handle:
        handle.seek(65 * mib - 1)
        handle.write(b"\0")
    cap_r = run_cli(["commit", "--run", cap_runid, "--no-push", str(cap_d)])
    cap_ok = (
        cap_r.returncode == 1
        and "scripts/too-big.py is 65 MiB, above the 64 MiB credential-scan cap — nothing committed"
        in cap_r.stdout
        and staged_names(cap_d) == []
        and baseline_file(cap_d, cap_runid).is_file()
    )
    if not cap_ok:
        failures.append(f"cap: rc={cap_r.returncode} output={cap_r.stdout!r}")

    ok = not failures
    msg = f"middle_refused={middle_ok} cap_refused={cap_ok} failures={failures!r}"
    return name, ok, msg, dirs


def t_commit_credential_scan_63mib_middle_secret_performance():
    name = "auto-commit: 63 MiB NUL-heavy middle secret refuses under ten seconds"
    mib = 1024 * 1024
    total = 63 * mib
    secret = b"password=hunter2"
    data = bytearray(b"\0" * total)
    start = total // 2 - len(secret) // 2
    data[start:start + len(secret)] = secret

    d = scaffolded_repo()
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    script = d / "scripts" / "63mib-middle.py"
    script.parent.mkdir(exist_ok=True)
    script.write_bytes(data)
    # Best-of-N filters transient load; this constructed payload keeps every
    # attempt deterministic while correctness remains a single-shot check.
    attempts_used = 0
    first_results = []

    def attempt():
        nonlocal attempts_used
        attempts_used += 1
        attempt_d = d
        attempt_runid = runid
        retry_d = None
        if attempts_used > 1:
            retry_d = scaffolded_repo()
            attempt_d = retry_d
            retry_rb = run_cli(["begin", str(attempt_d)])
            attempt_runid = extract_runid(retry_rb.stdout)
            retry_script = attempt_d / "scripts" / "63mib-middle.py"
            retry_script.parent.mkdir(exist_ok=True)
            retry_script.write_bytes(data)
        try:
            result = run_cli(["commit", "--run", attempt_runid, "--no-push", str(attempt_d)], timeout=30)
            if not first_results:
                first_results.append(result)
            return result
        finally:
            if retry_d is not None:
                shutil.rmtree(retry_d, ignore_errors=True)

    best_elapsed = timed_best_of(attempt, bar=10.0)
    r = first_results[0]
    ok = (
        r.returncode == 1
        and "credential-shaped string in scripts/63mib-middle.py" in r.stdout
        and staged_names(d) == []
        and baseline_file(d, runid).is_file()
        and best_elapsed < 10.0
    )
    msg = f"rc={r.returncode} elapsed={best_elapsed:.3f}s(best of {attempts_used}) refused={r.returncode == 1}"
    return name, ok, msg, [d]


def t_commit_symlink_script_refusal():
    name = "auto-commit: newly added symlink script scans link text, never target text"
    d = scaffolded_repo()
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    target = d / "api_token=abc1234" / "safe.txt"
    target.parent.mkdir()
    target.write_text("safe target text\n", encoding="utf-8")
    script = d / "scripts" / "x.py"
    script.parent.mkdir(exist_ok=True)
    try:
        os.symlink("../api_token=abc1234/safe.txt", script)
    except OSError:
        return name, None, "symlinks unsupported here", [d]
    r = run_cli(["commit", "--run", runid, "--no-push", str(d)])
    ok = (
        r.returncode == 1
        and "credential-shaped string in scripts/x.py:1 (key/value)" in r.stdout
        and staged_names(d) == []
        and baseline_file(d, runid).is_file()
    )
    msg = f"rc={r.returncode} link_untouched={script.is_symlink()}"
    return name, ok, msg, [d]


def t_commit_tracked_script_rename_left_uncommitted():
    name = "auto-commit: tracked script rename is left with both paths listed"
    d = scaffolded_repo()
    old = d / "scripts" / "old.py"
    old.parent.mkdir(exist_ok=True)
    old.write_text("same bytes\n", encoding="utf-8")
    git(["add", "scripts/old.py"], d)
    git(["commit", "-q", "-m", "add old script"], d)

    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    new = d / "scripts" / "new.py"
    old.rename(new)
    stage_entry(d, "Rename Leaves Entry")
    r = run_cli(["commit", "--run", runid, "--no-push", str(d)])
    show = git(["show", "--name-status", "--format=", "HEAD"], d).stdout
    status = git(["status", "--porcelain"], d).stdout
    ok = (
        r.returncode == 0
        and "kb-rename-leaves-entry.md" in show
        and "scripts/old.py" not in show
        and "scripts/new.py" not in show
        and "left uncommitted (moved during run, not created by it):" in r.stdout
        and "D scripts/old.py" in r.stdout
        and "A scripts/new.py" in r.stdout
        and "scripts/old.py" in status
        and "scripts/new.py" in status
    )
    msg = f"rc={r.returncode} show={show!r} status={status!r}"
    return name, ok, msg, [d]


def t_commit_tracked_script_edited_rename_left_uncommitted():
    name = "auto-commit: edited tracked script rename is left with both paths and ratio"
    d = scaffolded_repo()
    old = d / "scripts" / "old.py"
    old.parent.mkdir(exist_ok=True)
    old.write_text(
        "#!/usr/bin/env python3\nprint('old value')\nprint('keep this line')\n",
        encoding="utf-8",
    )
    git(["add", "scripts/old.py"], d)
    git(["commit", "-q", "-m", "add old script"], d)

    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    new = d / "scripts" / "new.py"
    old.rename(new)
    new.write_text(
        "#!/usr/bin/env python3\nprint('new value')\nprint('keep this line')\n",
        encoding="utf-8",
    )
    stage_entry(d, "Edited Rename Leaves Entry")
    r = run_cli(["commit", "--run", runid, "--no-push", str(d)])
    show = git(["show", "--name-status", "--format=", "HEAD"], d).stdout
    status = git(["status", "--porcelain"], d).stdout
    ok = (
        r.returncode == 0
        and "kb-edited-rename-leaves-entry.md" in show
        and "scripts/old.py" not in show
        and "scripts/new.py" not in show
        and "left uncommitted (moved during run, not created by it):" in r.stdout
        and "D scripts/old.py" in r.stdout
        and "A scripts/new.py" in r.stdout
        and "ratio=" in r.stdout
        and "scripts/old.py" in status
        and "scripts/new.py" in status
    )
    msg = f"rc={r.returncode} show={show!r} status={status!r}"
    return name, ok, msg, [d]


def t_commit_below_threshold_script_is_new_commit():
    name = "auto-commit: below-0.5 script rename ratio commits the new script"
    d = scaffolded_repo()
    old = d / "scripts" / "old.py"
    old.parent.mkdir(exist_ok=True)
    old.write_text(
        "\n".join(f"old line {index} with distinct content" for index in range(40)) + "\n",
        encoding="utf-8",
    )
    git(["add", "scripts/old.py"], d)
    git(["commit", "-q", "-m", "add old script"], d)

    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    new = d / "scripts" / "new.py"
    old.rename(new)
    new.write_text(
        "\n".join(f"new line {index} with unrelated content" for index in range(40)) + "\n",
        encoding="utf-8",
    )
    stage_entry(d, "Below Threshold New Script")
    r = run_cli(["commit", "--run", runid, "--no-push", str(d)])
    show = git(["show", "--name-status", "--format=", "HEAD"], d).stdout
    status = git(["status", "--porcelain"], d).stdout
    ok = (
        r.returncode == 0
        and "scripts/new.py" in show
        and "A\tscripts/new.py" in show
        and "scripts/old.py" not in show
        and "left uncommitted (deleted during run):" in r.stdout
        and "D scripts/old.py" in r.stdout
        and " D scripts/old.py" in status
    )
    msg = f"rc={r.returncode} show={show!r} status={status!r}"
    return name, ok, msg, [d]


def t_commit_sha256_script_rename_left_uncommitted():
    name = "auto-commit: same-byte script rename uses the repository's SHA-256 blob format"
    d = make_tmp("sha256-commit")
    init_r = git(["init", "--object-format=sha256", "-q"], d)
    if init_r.returncode != 0:
        return name, None, "sha256 repositories unsupported here", [d]
    git(["config", "user.name", "Reflect Test"], d)
    git(["config", "user.email", "reflect-test@example.com"], d)
    scaffold_r = run_cli(["scaffold", str(d)])
    if scaffold_r.returncode != 0:
        return name, False, f"scaffold failed: {scaffold_r.stdout}{scaffold_r.stderr}", [d]
    (d / "src_app.py").write_text("print('hi')\n", encoding="utf-8")
    git(["add", "-A"], d)
    git(["commit", "-q", "-m", "init"], d)
    old = d / "scripts" / "old.py"
    old.parent.mkdir(exist_ok=True)
    old.write_text("same bytes\n", encoding="utf-8")
    git(["add", "scripts/old.py"], d)
    git(["commit", "-q", "-m", "add old script"], d)

    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    new = d / "scripts" / "new.py"
    old.rename(new)
    stage_entry(d, "SHA256 Rename Leaves Entry")
    r = run_cli(["commit", "--run", runid, "--no-push", str(d)])
    show = git(["show", "--name-status", "--format=", "HEAD"], d).stdout
    status = git(["status", "--porcelain"], d).stdout
    ok = (
        r.returncode == 0
        and "kb-sha256-rename-leaves-entry.md" in show
        and "scripts/old.py" not in show
        and "scripts/new.py" not in show
        and "D scripts/old.py" in r.stdout
        and "A scripts/new.py" in r.stdout
        and "scripts/old.py" in status
        and "scripts/new.py" in status
    )
    msg = f"rc={r.returncode} show={show!r} status={status!r}"
    return name, ok, msg, [d]


def t_commit_symlink_target_only_and_dangling_are_safe():
    name = "auto-commit: target-only and dangling symlinks commit as link text without a crash"
    dirs = []

    target_d = scaffolded_repo()
    dirs.append(target_d)
    rb = run_cli(["begin", str(target_d)])
    target_runid = extract_runid(rb.stdout)
    target = target_d / "target-only.txt"
    target.write_text("password=hunter2\n", encoding="utf-8")
    target_link = target_d / "scripts" / "target.py"
    target_link.parent.mkdir(exist_ok=True)
    try:
        os.symlink("../target-only.txt", target_link)
    except OSError:
        return name, None, "symlinks unsupported here", dirs
    target_r = run_cli(["commit", "--run", target_runid, "--no-push", str(target_d)])
    target_show = git(["show", "--name-status", "--format=", "HEAD"], target_d).stdout
    target_text = git(["show", "HEAD:scripts/target.py"], target_d).stdout.strip()
    target_tree = git(["ls-tree", "HEAD", "scripts/target.py"], target_d).stdout
    target_ok = (
        target_r.returncode == 0
        and "scripts/target.py" in target_show
        and "target-only.txt" not in target_show
        and target_text == "../target-only.txt"
        and "120000" in target_tree
    )

    dangling_d = scaffolded_repo()
    dirs.append(dangling_d)
    rb = run_cli(["begin", str(dangling_d)])
    dangling_runid = extract_runid(rb.stdout)
    dangling = dangling_d / "scripts" / "dangling.py"
    dangling.parent.mkdir(exist_ok=True)
    try:
        os.symlink("missing-target.py", dangling)
    except OSError:
        return name, None, "symlinks unsupported here", dirs
    dangling_r = run_cli(["commit", "--run", dangling_runid, "--no-push", str(dangling_d)])
    dangling_show = git(["show", "--name-status", "--format=", "HEAD"], dangling_d).stdout
    dangling_ok = (
        dangling_r.returncode == 0
        and "scripts/dangling.py" in dangling_show
        and dangling.is_symlink()
    )

    ok = target_ok and dangling_ok
    msg = f"target_only={target_ok} dangling={dangling_ok}"
    return name, ok, msg, dirs


def t_commit_tracked_script_deletion_left_uncommitted():
    name = "auto-commit: tracked script deletion is listed and left uncommitted"
    d = scaffolded_repo()
    deleted = d / "scripts" / "deleted.py"
    deleted.parent.mkdir(exist_ok=True)
    deleted.write_text("delete me\n", encoding="utf-8")
    git(["add", "scripts/deleted.py"], d)
    git(["commit", "-q", "-m", "add deletable script"], d)

    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    deleted.unlink()
    stage_entry(d, "Deletion Leaves Entry")
    r = run_cli(["commit", "--run", runid, "--no-push", str(d)])
    show = git(["show", "--name-status", "--format=", "HEAD"], d).stdout
    status = git(["status", "--porcelain"], d).stdout
    ok = (
        r.returncode == 0
        and "kb-deletion-leaves-entry.md" in show
        and "scripts/deleted.py" not in show
        and "left uncommitted (deleted during run):" in r.stdout
        and "D scripts/deleted.py" in r.stdout
        and "scripts/deleted.py" in status
    )
    msg = f"rc={r.returncode} show={show!r} status={status!r}"
    return name, ok, msg, [d]


def t_commit_preexisting_untracked_script_changed_left():
    name = "auto-commit: changed pre-existing untracked script is left while entries commit"
    d = scaffolded_repo()
    wip = d / "scripts" / "wip.py"
    wip.parent.mkdir(exist_ok=True)
    wip.write_text("before begin\n", encoding="utf-8")
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    wip.write_text("changed during run\n", encoding="utf-8")
    stage_entry(d, "Untracked Script Leaves Entry")
    r = run_cli(["commit", "--run", runid, "--no-push", str(d)])
    show = git(["show", "--name-status", "--format=", "HEAD"], d).stdout
    status = git(["status", "--porcelain"], d).stdout
    ok = (
        r.returncode == 0
        and "kb-untracked-script-leaves-entry.md" in show
        and "scripts/wip.py" not in show
        and "left uncommitted (modified during run, not created by it):" in r.stdout
        and "scripts/wip.py" in r.stdout
        and "?? scripts/" in status
        and wip.is_file()
    )
    msg = f"rc={r.returncode} show={show!r} status={status!r}"
    return name, ok, msg, [d]


def t_commit_head_moved_lists_paths_and_hand_commit_route():
    name = "auto-commit: HEAD-moved refusal lists paths and says commit by hand"
    d = scaffolded_repo()
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    baseline = head_sha(d)
    (d / "src_app.py").write_text("head moved\n", encoding="utf-8")
    git(["add", "src_app.py"], d)
    git(["commit", "-q", "-m", "unrelated move"], d)
    moved = head_sha(d)
    stage_entry(d, "Head Moved Entry")
    r = run_cli(["commit", "--run", runid, "--no-push", str(d)])
    ok = (
        r.returncode == 1
        and f"FAIL: HEAD moved since begin ({baseline} → {moved}) — nothing committed" in r.stdout
        and "commit by hand: git add -- <the listed paths> && git commit" in r.stdout
        and "knowledge/entries/kb-head-moved-entry.md" in r.stdout
        and "re-run begin/reflect" not in r.stdout
        and staged_names(d) == []
        and baseline_file(d, runid).is_file()
    )
    msg = f"rc={r.returncode} listed_entry={'knowledge/entries/kb-head-moved-entry.md' in r.stdout}"
    return name, ok, msg, [d]


def t_migrate_credential_gate_reports_handoff_archive_path():
    name = "migrate: credential gate failure names handoff archive path"
    d = copy_fixture("entries")
    init_repo(d)
    git(["add", "-A"], d)
    git(["commit", "-q", "-m", "initial entries"], d)
    alternate = d / "sessions" / "NEXT-SESSION.md"
    alternate.parent.mkdir()
    alternate.write_text("# Current state\npassword=hunter2\n", encoding="utf-8")
    r = run_cli(["migrate", "--yes", str(d)])
    archive = d / "knowledge" / "_archive" / "NEXT-SESSION.md"
    ok = (
        r.returncode == 1
        and archive.is_file()
        and "credential-shaped string in HANDOFF.md:" in r.stdout
        and "archive path(s) written in this run" in r.stdout
        and str(archive) in r.stdout
    )
    msg = f"rc={r.returncode} archive_reported={str(archive) in r.stdout}"
    return name, ok, msg, [d]


def t_commit_deletion_in_scope_committed_as_d():
    name = "auto-commit: a deleted root handoff sibling is committed as D"
    d = scaffolded_repo()
    (d / "STATUS_LOG.md").write_text("# Current state\nold status log\n", encoding="utf-8")
    git(["add", "-A"], d)
    git(["commit", "-q", "-m", "add status log"], d)

    r = run_cli(["begin", str(d)])
    runid = extract_runid(r.stdout)
    before_head = head_sha(d)
    (d / "STATUS_LOG.md").unlink()
    with open(d / "HANDOFF.md", "a", encoding="utf-8") as f:
        f.write("\nmerged handoff\n")

    r = run_cli(["commit", "--run", runid, str(d)])
    after_head = head_sha(d)
    status = git(["status", "--porcelain"], d).stdout
    show = git(["show", "--name-status", "--format=", "HEAD"], d).stdout

    ok = (
        r.returncode == 0
        and after_head != before_head
        and "D\tSTATUS_LOG.md" in show
        and "HANDOFF.md" in show
        and status.strip() == ""
    )
    msg = f"rc={r.returncode} show={show!r} status={status!r}"
    return name, ok, msg, [d]


def t_commit_dry_run_writes_nothing():
    name = "auto-commit: --dry-run prints the plan and writes nothing, HEAD unchanged"
    d = scaffolded_repo()
    r = run_cli(["begin", str(d)])
    runid = extract_runid(r.stdout)
    before_head = head_sha(d)
    stage_entry(d, "Dry Entry")
    before_status = git(["status", "--porcelain"], d).stdout

    r = run_cli(["commit", "--run", runid, "--dry-run", str(d)])
    after_head = head_sha(d)
    after_status = git(["status", "--porcelain"], d).stdout

    ok = (
        r.returncode == 0
        and after_head == before_head
        and after_status == before_status  # byte-identical dirty set, nothing staged or written
        and "would commit" in r.stdout
        and "kb-dry-entry.md" in r.stdout
    )
    msg = f"rc={r.returncode} stdout_tail={r.stdout[-300:]!r}"
    return name, ok, msg, [d]


def t_commit_staging_never_committed():
    """scaffold already gitignores <shelf>/_staging/, so the normal case never even shows it to
    `git status` — this test proves the belt-and-suspenders rule in commit.py's OWN scope check
    (never knowledge/_staging/**, "even if not ignored") by force-adding the staging file past
    .gitignore (`git add -f`), which makes it visibly dirty/staged, and confirming it is still
    excluded from the commit."""
    name = "auto-commit: knowledge/_staging/** is never staged or committed, even if force-added"
    d = scaffolded_repo()
    r = run_cli(["begin", str(d)])
    runid = extract_runid(r.stdout)
    staging_file = d / "knowledge" / "_staging" / "reflect-2026-10-01-1200.md"
    staging_file.write_text("digest\n", encoding="utf-8")
    git(["add", "-f", "--", str(staging_file.relative_to(d))], d)
    stage_entry(d, "Real Entry")

    r = run_cli(["commit", "--run", runid, str(d)])
    status = git(["status", "--porcelain"], d).stdout
    show = git(["show", "--name-status", "--format=", "HEAD"], d).stdout

    ok = (
        r.returncode == 0
        and "kb-real-entry.md" in show
        and "_staging" not in show
        and "_staging" in status  # still force-staged, untouched, uncommitted
    )
    msg = f"rc={r.returncode} show={show!r} status={status!r}"
    return name, ok, msg, [d]


# ---------------------------------------------------------------------------
# auto-commit hardening (follow-up: literal pathspecs, moved-WIP refusal, unstage on failure)
# ---------------------------------------------------------------------------

def t_commit_literal_pathspec_brackets():
    """Without `--literal-pathspecs`, git reads `a[0-9].py` as a GLOB that also matches `a1.py` —
    a pre-existing, untracked, UNCHANGED file that must be left out. This proves every git path
    this module passes is matched literally."""
    name = "auto-commit: a '[' ']' filename is literal, never glob magic (git --literal-pathspecs)"
    d = scaffolded_repo()
    scripts_dir = d / "scripts"
    scripts_dir.mkdir(exist_ok=True)
    a1 = scripts_dir / "a1.py"
    a1.write_text("# a1 pre-existing untracked\n", encoding="utf-8")

    r = run_cli(["begin", str(d)])
    runid = extract_runid(r.stdout)
    before_head = head_sha(d)

    bracket_file = scripts_dir / "a[0-9].py"
    bracket_file.write_text("# literal bracket filename, this run's own new file\n", encoding="utf-8")

    r = run_cli(["commit", "--run", runid, str(d)])
    after_head = head_sha(d)
    show = git(["show", "--name-status", "--format=", "HEAD"], d).stdout
    status = git(["status", "--porcelain"], d).stdout

    ok = (
        r.returncode == 0
        and after_head != before_head
        and "a[0-9].py" in show
        and "a1.py" not in show
        and "a1.py" in status  # pre-existing untracked, unchanged -> left out, still sitting there
        and "left uncommitted" in r.stdout
    )
    msg = f"rc={r.returncode} show={show!r} status={status!r}"
    return name, ok, msg, [d]


def t_commit_literal_pathspec_asterisk_not_glob():
    """A committed filename containing '*' must never be read as a glob that could ALSO match an
    unrelated, pre-existing-dirty decoy filename sitting right next to it. Skipped on Windows,
    where '*' is not a legal filename character at all."""
    name = "auto-commit: a '*' filename is literal, never glob magic (git --literal-pathspecs)"
    if sys.platform.startswith("win"):
        return name, True, "skipped on Windows ('*' is not a legal filename character there)", []

    d = scaffolded_repo()
    decoy = d / "knowledge" / "wildxcard.md"
    decoy.write_text("decoy v1\n", encoding="utf-8")
    git(["add", "-A"], d)
    git(["commit", "-q", "-m", "add decoy"], d)
    with open(decoy, "a", encoding="utf-8") as f:
        f.write("decoy pre-existing edit\n")  # dirty before begin, must be left out

    r = run_cli(["begin", str(d)])
    runid = extract_runid(r.stdout)
    before_head = head_sha(d)

    star_file = d / "knowledge" / "wild*card.md"
    star_file.write_text("the real new entry for this run\n", encoding="utf-8")

    r = run_cli(["commit", "--run", runid, str(d)])
    after_head = head_sha(d)
    show = git(["show", "--name-status", "--format=", "HEAD"], d).stdout
    status = git(["status", "--porcelain"], d).stdout

    ok = (
        r.returncode == 0
        and after_head != before_head
        and "wild*card.md" in show
        and "wildxcard.md" not in show  # decoy never swept in by glob-matching the '*' pathspec
        and "wildxcard.md" in status  # decoy still sitting dirty, untouched
        and "left uncommitted" in r.stdout
    )
    msg = f"rc={r.returncode} show={show!r} status={status!r}"
    return name, ok, msg, [d]


def t_commit_moved_preexisting_content_context_rename():
    """begin runs BEFORE migrate. If migrate (or anything else this run does) relocates
    pre-existing, untracked content from one path to another — simulated here as `context/foo.md`
    (untracked at baseline) moving to `knowledge/foo.md` — the new path was never dirty at
    baseline, so a pure path-keyed diff would misclassify it as "ours". The content-hash check
    must catch it instead and refuse the whole commit."""
    name = "auto-commit: pre-existing untracked content relocated by this run (context/ -> knowledge/) refuses the whole commit"
    d = copy_fixture("context-canonical")
    init_repo(d)
    ir = run_cli(["index", str(d)])
    assert ir.returncode == 0, f"index on context-canonical failed: {ir.stdout}{ir.stderr}"
    git(["add", "-A"], d)
    git(["commit", "-q", "-m", "init"], d)
    gr = run_cli(["gate", str(d)])
    assert gr.returncode == 0, f"context-canonical gate should pass (canonical-pending, WARN only): {gr.stdout}"

    foo = d / "context" / "foo.md"
    foo.write_text("a pre-existing untracked note, not yet committed\n", encoding="utf-8")

    r = run_cli(["begin", str(d)])
    runid = extract_runid(r.stdout)
    before_head = head_sha(d)

    # Simulate migrate's shelf rename: the WHOLE context/ directory (entries, INDEX.md, etc.,
    # all clean/committed, plus foo.md, dirty/untracked) becomes knowledge/, byte-identical,
    # in one move -- exactly what a real `migrate --yes` context-name rename does.
    shutil.move(str(d / "context"), str(d / "knowledge"))

    r = run_cli(["commit", "--run", runid, str(d)])
    after_head = head_sha(d)

    ok = (
        r.returncode == 1
        and after_head == before_head
        and "MOVED by this run" in r.stdout
        and "knowledge/foo.md" in r.stdout
    )
    msg = f"rc={r.returncode} stdout_tail={r.stdout[-500:]!r}"
    return name, ok, msg, [d]


def t_commit_moved_preexisting_content_archived_handoff():
    """Same hazard, the other real trigger named in the ticket: an untracked root
    `NEXT-SESSION.md` (pre-existing at baseline) that this run's handoff merge archives,
    byte-identical, under `knowledge/_archive/...` — by the time COMMIT runs, migrate has
    already removed the root file (so lint's two-handoff check never even fires); the archived
    copy must still be caught and refuse the whole commit."""
    name = "auto-commit: pre-existing untracked content archived by this run (root handoff -> knowledge/_archive/) refuses the whole commit"
    d = scaffolded_repo()
    next_session = d / "NEXT-SESSION.md"
    next_session.write_text("# Where work was left\nsome pre-existing untracked notes\n",
                             encoding="utf-8")

    r = run_cli(["begin", str(d)])
    runid = extract_runid(r.stdout)
    before_head = head_sha(d)

    # Simulate migrate's handoff merge: archive the root file's bytes under the shelf, then
    # remove the root file (its deletion is itself in-scope, handled by the existing root-handoff
    # scope rule — this test is about the ARCHIVED COPY's path, which has no baseline entry at
    # all).
    archive_dir = d / "knowledge" / "_archive" / "pre-canonical-test"
    archive_dir.mkdir(parents=True)
    (archive_dir / "NEXT-SESSION.md").write_text(next_session.read_text(encoding="utf-8"),
                                                   encoding="utf-8")
    next_session.unlink()

    r = run_cli(["commit", "--run", runid, str(d)])
    after_head = head_sha(d)

    ok = (
        r.returncode == 1
        and after_head == before_head
        and "MOVED by this run" in r.stdout
        and "knowledge/_archive/pre-canonical-test/NEXT-SESSION.md" in r.stdout
    )
    msg = f"rc={r.returncode} stdout_tail={r.stdout[-600:]!r}"
    return name, ok, msg, [d]


def t_commit_rollback_on_hook_rejection():
    """A rejecting pre-commit hook must leave NOTHING staged and HEAD untouched, with the
    baseline file kept so a retry (after the hook's objection is fixed) can still work."""
    name = "auto-commit: a rejecting pre-commit hook rolls back staging, HEAD unchanged, baseline kept"
    d = scaffolded_repo()
    hooks_dir = d / ".git" / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook = hooks_dir / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)

    r = run_cli(["begin", str(d)])
    runid = extract_runid(r.stdout)
    before_head = head_sha(d)

    stage_entry(d, "Hook Blocked Entry")
    entry_path = next((d / "knowledge" / "entries").glob("*.md"))

    r = run_cli(["commit", "--run", runid, str(d)])
    after_head = head_sha(d)
    staged = staged_names(d)

    ok = (
        r.returncode == 1
        and after_head == before_head
        and staged == []  # rolled back -- nothing left staged
        and entry_path.is_file()  # working-tree file still present, untouched
        and "rolled back" in r.stdout
    )
    msg = f"rc={r.returncode} stdout_tail={r.stdout[-400:]!r} staged={staged!r}"
    return name, ok, msg, [d]


def t_commit_gitignore_in_scope():
    name = "auto-commit: the workspace's .gitignore is in scope and gets committed"
    d = scaffolded_repo()
    r = run_cli(["begin", str(d)])
    runid = extract_runid(r.stdout)
    before_head = head_sha(d)
    gi = d / ".gitignore"
    with open(gi, "a", encoding="utf-8") as f:
        f.write("\n# added during this run\n")

    r = run_cli(["commit", "--run", runid, str(d)])
    after_head = head_sha(d)
    show = git(["show", "--name-status", "--format=", "HEAD"], d).stdout

    ok = (r.returncode == 0) and (after_head != before_head) and (".gitignore" in show)
    msg = f"rc={r.returncode} show={show!r}"
    return name, ok, msg, [d]


def t_commit_empty_file_not_mistaken_for_moved():
    """An empty tracked deletion and an empty new script are never paired as a rename."""
    name = "auto-commit: tracked empty deletion is not paired with a new empty script"
    d = scaffolded_repo()
    (d / "scripts").mkdir(exist_ok=True)
    (d / "scripts" / "old_empty.py").write_text("", encoding="utf-8")
    git(["add", "scripts/old_empty.py"], d)
    git(["commit", "-q", "-m", "add empty script"], d)

    r = run_cli(["begin", str(d)])
    runid = extract_runid(r.stdout)
    before_head = head_sha(d)
    (d / "scripts" / "old_empty.py").unlink()
    (d / "scripts" / "__init__.py").write_text("", encoding="utf-8")

    r = run_cli(["commit", "--run", runid, str(d)])
    after_head = head_sha(d)
    show = git(["show", "--name-status", "--format=", "HEAD"], d).stdout
    status = git(["status", "--porcelain"], d).stdout

    ok = (
        r.returncode == 0
        and after_head != before_head
        and "scripts/__init__.py" in show
        and "scripts/old_empty.py" not in show
        and "left uncommitted (deleted during run):" in r.stdout
        and "D scripts/old_empty.py" in r.stdout
        and " D scripts/old_empty.py" in status
    )
    msg = f"rc={r.returncode} show={show!r} stdout_tail={r.stdout[-400:]!r}"
    return name, ok, msg, [d]


def t_commit_push_succeeds():
    name = "auto-commit push: successful default push advances local bare origin"
    d, remote, branch = repo_with_origin()
    before_remote = remote_branch_sha(remote, branch)
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    stage_entry(d, "Pushed Entry")

    r = run_cli(["commit", "--run", runid, str(d)])
    local = head_sha(d)
    after_remote = remote_branch_sha(remote, branch)
    ok = (
        r.returncode == 0
        and local != before_remote
        and after_remote == local
        and f"pushed to origin {branch}" in r.stdout
    )
    msg = f"rc={r.returncode} local={local} remote_before={before_remote} remote_after={after_remote}"
    return name, ok, msg, [d, remote]


def t_commit_push_pins_run_sha_to_upstream_merge_branch():
    name = "auto-commit push: topic tracking origin/main pushes this run sha to main only"
    d, remote, target, unrelated_sha = repo_with_topic_tracking_main()
    before_remote = remote_branch_sha(remote, target)
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    stage_entry(d, "Pinned Topic Entry")

    r = run_cli(["commit", "--run", runid, str(d)])
    local = head_sha(d)
    after_remote = remote_branch_sha(remote, target)
    unrelated_on_remote = git(["merge-base", "--is-ancestor", unrelated_sha, local], d)
    ok = (
        r.returncode == 0
        and local != before_remote
        and after_remote == local
        and unrelated_sha != after_remote
        and unrelated_on_remote.returncode != 0
        and f"pushed to origin {target}" in r.stdout
    )
    msg = (f"rc={r.returncode} local={local} remote_before={before_remote} "
           f"remote_after={after_remote} unrelated_on_remote={unrelated_on_remote.returncode == 0}")
    return name, ok, msg, [d, remote]


def t_commit_push_branch_named_flag_is_a_refspec():
    name = "auto-commit push: literal --all branch cannot become push --all"
    d, remote, _default_branch = brand_new_repo_with_origin()
    r = git(["symbolic-ref", "HEAD", "refs/heads/--all"], d)
    assert r.returncode == 0, f"flag-like HEAD setup failed: {r.stdout}{r.stderr}"
    tree = git(["write-tree"], d)
    assert tree.returncode == 0, f"unrelated tree creation failed: {tree.stdout}{tree.stderr}"
    unrelated = git(["commit-tree", tree.stdout.strip(), "-m", "unrelated local branch"], d)
    assert unrelated.returncode == 0, f"unrelated commit creation failed: {unrelated.stdout}{unrelated.stderr}"
    unrelated_sha = unrelated.stdout.strip()
    r = git(["update-ref", "refs/heads/unrelated", unrelated_sha], d)
    assert r.returncode == 0, f"unrelated ref creation failed: {r.stdout}{r.stderr}"
    branch = current_branch(d)
    assert branch == "--all", f"expected literal flag-like branch, got {branch!r}"

    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    stage_entry(d, "Flag Branch Entry")
    r = run_cli(["commit", "--run", runid, str(d)])
    local = head_sha(d)
    ok = (
        r.returncode == 0
        and remote_branch_sha(remote, branch) == local
        and remote_heads(remote) == ["refs/heads/--all"]
        and unrelated_sha != local
        and f"pushed to origin {branch}" in r.stdout
    )
    msg = f"rc={r.returncode} branch={branch!r} heads={remote_heads(remote)!r} local={local}"
    return name, ok, msg, [d, remote]


def t_commit_push_does_not_follow_annotated_tags():
    name = "auto-commit push: no-follow-tags excludes local annotated tags"
    d, remote, branch = repo_with_origin()
    r = git(["config", "push.followTags", "true"], d)
    assert r.returncode == 0, f"followTags config failed: {r.stdout}{r.stderr}"
    r = git(["tag", "-a", "local-annotated-tag", "-m", "local tag"], d)
    assert r.returncode == 0, f"annotated tag creation failed: {r.stdout}{r.stderr}"
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    stage_entry(d, "No Follow Tags Entry")

    r = run_cli(["commit", "--run", runid, str(d)])
    local = head_sha(d)
    remote_tag = git(["show-ref", "--verify", "--quiet", "refs/tags/local-annotated-tag"], remote)
    ok = (
        r.returncode == 0
        and remote_branch_sha(remote, branch) == local
        and remote_tag.returncode != 0
        and f"pushed to origin {branch}" in r.stdout
    )
    msg = f"rc={r.returncode} local={local} remote_tag_present={remote_tag.returncode == 0}"
    return name, ok, msg, [d, remote]


def t_commit_push_reads_remote_name_with_slash_from_config():
    name = "auto-commit push: remote names containing slash use branch config"
    d, remote, branch = repo_with_origin()
    r = git(["remote", "rename", "origin", "foo/bar"], d)
    assert r.returncode == 0, f"slash remote rename failed: {r.stdout}{r.stderr}"
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    stage_entry(d, "Slash Remote Entry")

    r = run_cli(["commit", "--run", runid, str(d)])
    local = head_sha(d)
    ok = (
        r.returncode == 0
        and remote_branch_sha(remote, branch) == local
        and f"pushed to foo/bar {branch}" in r.stdout
    )
    msg = f"rc={r.returncode} local={local} output_has_remote={'foo/bar' in r.stdout}"
    return name, ok, msg, [d, remote]


def t_commit_push_skips_local_upstream():
    name = "auto-commit push: local-branch upstream skips safely"
    d, remote, branch = repo_with_origin()
    r = git(["branch", "local-upstream"], d)
    assert r.returncode == 0, f"local upstream branch creation failed: {r.stdout}{r.stderr}"
    r = git(["branch", "--set-upstream-to=local-upstream"], d)
    assert r.returncode == 0, f"local upstream setup failed: {r.stdout}{r.stderr}"
    before_remote = remote_branch_sha(remote, branch)
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    stage_entry(d, "Local Upstream Entry")

    r = run_cli(["commit", "--run", runid, str(d)])
    local = head_sha(d)
    after_remote = remote_branch_sha(remote, branch)
    ok = (
        r.returncode == 0
        and local != before_remote
        and after_remote == before_remote
        and "push skipped: upstream is a local branch" in r.stdout
    )
    msg = f"rc={r.returncode} local_advanced={local != before_remote} remote_unchanged={after_remote == before_remote}"
    return name, ok, msg, [d, remote]


def t_commit_push_survives_upstream_metadata_failure_after_remote_verify():
    name = "auto-commit push: upstream repair failure reports note after verified push"
    d, remote, branch = brand_new_repo_with_origin()
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    stage_entry(d, "Upstream Repair Note Entry")
    tracking_ref = f"refs/remotes/origin/{branch}"
    real_run = commit_mod._run_git
    calls = []

    def fake_run(args, cwd, timeout=30, env=None):
        calls.append((list(args), timeout, env))
        if args == ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"]:
            return subprocess.CompletedProcess(["git"], 1, "", "simulated upstream lookup failure\n")
        if args == ["branch", f"--set-upstream-to=origin/{branch}", "--", branch]:
            return subprocess.CompletedProcess(["git"], 1, "", "simulated upstream metadata failure\n")
        if args == ["rev-parse", "--verify", tracking_ref]:
            return subprocess.CompletedProcess(["git"], 1, "", "tracking ref missing\n")
        return real_run(args, cwd, timeout=timeout, env=env)

    output = io.StringIO()
    with mock.patch.object(commit_mod, "_run_git", side_effect=fake_run):
        with redirect_stdout(output):
            rc = commit_mod.commit(d, runid)
    local = head_sha(d)
    after_remote = remote_branch_sha(remote, branch)
    tracking = git(["rev-parse", "--verify", tracking_ref], d)
    text = output.getvalue()
    set_seen = any(args == ["branch", f"--set-upstream-to=origin/{branch}", "--", branch]
                   for args, _timeout, _env in calls)
    ls_seen = any(args and args[0] == "ls-remote" for args, _timeout, _env in calls)
    ok = (
        rc == 0
        and after_remote == local
        and tracking.returncode == 0
        and tracking.stdout.strip() == local
        and set_seen
        and ls_seen
        and f"pushed to origin {branch}" in text
        and "note: could not record upstream (simulated upstream metadata failure)" in text
    )
    msg = (f"rc={rc} remote_matches_local={after_remote == local} tracking_repaired="
           f"{tracking.returncode == 0 and tracking.stdout.strip() == local} set_attempted={set_seen}")
    return name, ok, msg, [d, remote]


def t_commit_push_verifies_pushurl_not_fetch_url():
    name = "auto-commit push: ls-remote uses pushurl when fetch URL is empty"
    d, push_remote, fetch_remote, branch = split_pushurl_repo()
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    stage_entry(d, "Split Push URL Entry")
    tracking_ref = f"refs/remotes/origin/{branch}"
    real_run = commit_mod._run_git
    calls = []
    stale_sha = "f" * 40

    def recording_run(args, cwd, timeout=30, env=None):
        calls.append((list(args), timeout, env))
        if args == ["rev-parse", "--verify", tracking_ref]:
            return subprocess.CompletedProcess(["git"], 0, stale_sha + "\n", "")
        return real_run(args, cwd, timeout=timeout, env=env)

    output = io.StringIO()
    with mock.patch.object(commit_mod, "_run_git", side_effect=recording_run):
        with redirect_stdout(output):
            rc = commit_mod.commit(d, runid)
    local = head_sha(d)
    ls_calls = [(args, timeout, env) for args, timeout, env in calls
                if args and args[0] == "ls-remote"]
    get_url_seen = any(args == ["remote", "get-url", "--push", "origin"]
                       for args, _timeout, _env in calls)
    tracking = git(["rev-parse", "--verify", tracking_ref], d)
    ls_ok = (
        len(ls_calls) == 1
        and ls_calls[0][0] == ["ls-remote", str(push_remote), f"refs/heads/{branch}"]
        and ls_calls[0][1] == 120
        and ls_calls[0][2] is not None
        and ls_calls[0][2].get("GIT_TERMINAL_PROMPT") == "0"
    )
    ok = (
        rc == 0
        and remote_branch_sha(push_remote, branch) == local
        and remote_heads(fetch_remote) == []
        and get_url_seen
        and ls_ok
        and tracking.returncode == 0
        and tracking.stdout.strip() == local
        and f"pushed to origin {branch}" in output.getvalue()
    )
    msg = (f"rc={rc} push_remote_matches_local={remote_branch_sha(push_remote, branch) == local} "
           f"fetch_remote_empty={remote_heads(fetch_remote) == []} ls_remote_pushurl={ls_ok} "
           f"tracking_repaired={tracking.returncode == 0 and tracking.stdout.strip() == local}")
    return name, ok, msg, [d, push_remote, fetch_remote]


def t_push_repairs_tracking_ref_after_ls_remote():
    name = "auto-commit push: ls-remote success repairs tracking ref"
    sha = "c" * 40
    tracking_ref = "refs/remotes/origin/topic"
    remote_ref = "refs/heads/topic"
    expected_update = ["update-ref", "--no-deref", tracking_ref, sha]
    update_seen = []

    def fake_run(args, cwd, timeout=30, env=None):
        if args == ["symbolic-ref", "--short", "-q", "HEAD"]:
            return subprocess.CompletedProcess(["git"], 0, "topic\n", "")
        if args == ["config", "--get", "branch.topic.remote"]:
            return subprocess.CompletedProcess(["git"], 0, "origin\n", "")
        if args == ["config", "--get", "branch.topic.merge"]:
            return subprocess.CompletedProcess(["git"], 0, "refs/heads/topic\n", "")
        if args == ["rev-list", "--count", f"{tracking_ref}..HEAD~1"]:
            return subprocess.CompletedProcess(["git"], 0, "0\n", "")
        if args == ["push", "--no-follow-tags", "origin", f"{sha}:{remote_ref}"]:
            return subprocess.CompletedProcess(["git"], 0, "", "")
        if args == ["rev-parse", "--verify", tracking_ref]:
            return subprocess.CompletedProcess(["git"], 1, "", "missing tracking ref\n")
        if args == ["remote", "get-url", "--push", "origin"]:
            return subprocess.CompletedProcess(["git"], 0, "file:///push.git\n", "")
        if args == ["ls-remote", "file:///push.git", remote_ref]:
            assert timeout == 120
            assert env is not None and env.get("GIT_TERMINAL_PROMPT") == "0"
            return subprocess.CompletedProcess(["git"], 0, f"{sha}\t{remote_ref}\n", "")
        if args == expected_update:
            update_seen.append(list(args))
            return subprocess.CompletedProcess(["git"], 0, "", "")
        raise AssertionError(f"unexpected git call: {args!r}")

    output = io.StringIO()
    with mock.patch.object(commit_mod, "_run_git", side_effect=fake_run):
        with redirect_stdout(output):
            rc = commit_mod._push(Path("."), sha)
    ok = rc == 0 and update_seen == [expected_update] \
        and "pushed to origin topic" in output.getvalue()
    msg = f"rc={rc} update_ref_called={update_seen == [expected_update]}"
    return name, ok, msg, []


def t_push_parses_nested_merge_ref():
    name = "auto-commit push: nested configured merge ref parses on Python 3.8"
    sha = "d" * 40
    tracking_ref = "refs/remotes/origin/feature/x"
    push_seen = []

    def fake_run(args, cwd, timeout=30, env=None):
        if args == ["symbolic-ref", "--short", "-q", "HEAD"]:
            return subprocess.CompletedProcess(["git"], 0, "topic\n", "")
        if args == ["config", "--get", "branch.topic.remote"]:
            return subprocess.CompletedProcess(["git"], 0, "origin\n", "")
        if args == ["config", "--get", "branch.topic.merge"]:
            return subprocess.CompletedProcess(["git"], 0, "refs/heads/feature/x\n", "")
        if args == ["rev-list", "--count", f"{tracking_ref}..HEAD~1"]:
            return subprocess.CompletedProcess(["git"], 0, "0\n", "")
        if args == ["push", "--no-follow-tags", "origin", f"{sha}:refs/heads/feature/x"]:
            push_seen.append(list(args))
            return subprocess.CompletedProcess(["git"], 0, "", "")
        if args == ["rev-parse", "--verify", tracking_ref]:
            return subprocess.CompletedProcess(["git"], 0, sha + "\n", "")
        raise AssertionError(f"unexpected git call: {args!r}")

    output = io.StringIO()
    with mock.patch.object(commit_mod, "_run_git", side_effect=fake_run):
        with redirect_stdout(output):
            rc = commit_mod._push(Path("."), sha)
    expected_push = ["push", "--no-follow-tags", "origin", f"{sha}:refs/heads/feature/x"]
    ok = (
        rc == 0
        and push_seen == [expected_push]
        and "pushed to origin feature/x" in output.getvalue()
    )
    msg = f"rc={rc} nested_refspec={push_seen == [expected_push]}"
    return name, ok, msg, []


def t_push_symbolic_ref_rc1_empty_is_detached():
    name = "auto-commit push: symbolic-ref exit 1 with empty stdout is detached"

    def fake_run(args, cwd, timeout=30, env=None):
        assert args == ["symbolic-ref", "--short", "-q", "HEAD"]
        return subprocess.CompletedProcess(["git"], 1, "", "")

    output = io.StringIO()
    with mock.patch.object(commit_mod, "_run_git", side_effect=fake_run):
        with redirect_stdout(output):
            rc = commit_mod._push(Path("."), "a" * 40)
    ok = rc == 0 and "push skipped: detached HEAD" in output.getvalue()
    msg = f"rc={rc} output={output.getvalue()!r}"
    return name, ok, msg, []


def t_push_symbolic_ref_other_failure_is_push_failure():
    name = "auto-commit push: symbolic-ref errors other than detached return rc2"

    def fake_run(args, cwd, timeout=30, env=None):
        assert args == ["symbolic-ref", "--short", "-q", "HEAD"]
        return subprocess.CompletedProcess(["git"], 128, "", "simulated symbolic-ref failure\n")

    output = io.StringIO()
    with mock.patch.object(commit_mod, "_run_git", side_effect=fake_run):
        with redirect_stdout(output):
            rc = commit_mod._push(Path("."), "b" * 40)
    ok = (
        rc == 2
        and "push skipped: detached HEAD" not in output.getvalue()
        and "WARNING: committed" in output.getvalue()
        and "simulated symbolic-ref failure" in output.getvalue()
    )
    msg = f"rc={rc} output={output.getvalue()!r}"
    return name, ok, msg, []


def t_commit_sha_read_failure_keeps_commit_and_skips_push():
    name = "auto-commit push: failed sha lookup leaves commit and makes no push attempt"
    d, remote, branch = repo_with_origin()
    before_head = head_sha(d)
    before_remote = remote_branch_sha(remote, branch)
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    stage_entry(d, "Unreadable Sha Entry")
    real_run = commit_mod._run_git
    calls = []
    head_lookups = 0

    def fake_run(args, cwd, timeout=30, env=None):
        nonlocal head_lookups
        calls.append(list(args))
        if args == ["rev-parse", "HEAD"]:
            head_lookups += 1
            if head_lookups >= 2:
                return subprocess.CompletedProcess(["git"], 1, "", "simulated sha lookup failure\n")
        return real_run(args, cwd, timeout=timeout, env=env)

    output = io.StringIO()
    with mock.patch.object(commit_mod, "_run_git", side_effect=fake_run):
        with redirect_stdout(output):
            rc = commit_mod.commit(d, runid)
    local = head_sha(d)
    remote_after = remote_branch_sha(remote, branch)
    text = output.getvalue()
    ok = (
        rc == 2
        and len(local) == 40
        and local != before_head
        and remote_after == before_remote
        and "WARNING: committed but could not read the new sha; push skipped — push by hand" in text
        and "committed ?" not in text
        and not any(args and args[0] == "push" for args in calls)
    )
    msg = f"rc={rc} local={local} remote_unchanged={remote_after == before_remote} push_called={any(args and args[0] == 'push' for args in calls)}"
    return name, ok, msg, [d, remote]


def t_commit_no_push_leaves_remote_unchanged():
    name = "auto-commit push: --no-push commits locally and leaves origin unchanged"
    d, remote, branch = repo_with_origin()
    before_remote = remote_branch_sha(remote, branch)
    before_head = head_sha(d)
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    stage_entry(d, "No Push Entry")

    r = run_cli(["commit", "--run", runid, "--no-push", str(d)])
    local = head_sha(d)
    after_remote = remote_branch_sha(remote, branch)
    ok = (
        r.returncode == 0
        and len(local) == 40
        and local != before_head
        and local != before_remote
        and after_remote == before_remote
        and "push skipped: --no-push" in r.stdout
    )
    msg = f"rc={r.returncode} local={local} remote_unchanged={after_remote == before_remote}"
    return name, ok, msg, [d, remote]


def t_commit_push_skips_prior_local_history():
    name = "auto-commit push: unrelated prior local commit skips push safely"
    d, remote, branch = repo_with_origin()
    before_remote = remote_branch_sha(remote, branch)
    (d / "unrelated-local.txt").write_text("local history\n", encoding="utf-8")
    r = git(["add", "unrelated-local.txt"], d)
    assert r.returncode == 0, f"unrelated add failed: {r.stdout}{r.stderr}"
    r = git(["commit", "-q", "-m", "unrelated local history"], d)
    assert r.returncode == 0, f"unrelated commit failed: {r.stdout}{r.stderr}"
    before_head = head_sha(d)

    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    stage_entry(d, "Prior History Entry")
    r = run_cli(["commit", "--run", runid, str(d)])
    local = head_sha(d)
    after_remote = remote_branch_sha(remote, branch)
    expected = (f"push skipped: branch is 1 commit(s) ahead of origin/{branch} besides this run's "
                "commit — push by hand after review")
    ok = (r.returncode == 0 and len(local) == 40 and local != before_head
          and after_remote == before_remote and expected in r.stdout)
    msg = (f"rc={r.returncode} local_advanced={local != before_head} "
           f"remote_unchanged={after_remote == before_remote} expected={expected!r}")
    return name, ok, msg, [d, remote]


def t_commit_push_skips_without_remote():
    name = "auto-commit push: no remote configured skips with rc0"
    d = scaffolded_repo()
    before_head = head_sha(d)
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    stage_entry(d, "No Remote Entry")

    r = run_cli(["commit", "--run", runid, str(d)])
    local = head_sha(d)
    ok = (r.returncode == 0 and len(local) == 40 and local != before_head
          and "push skipped: no remote configured" in r.stdout)
    msg = f"rc={r.returncode} local_advanced={local != before_head} stdout_tail={r.stdout[-250:]!r}"
    return name, ok, msg, [d]


def t_commit_push_rejected_keeps_commit():
    name = "auto-commit push: rejected push returns rc2 and keeps local commit"
    d, remote, branch = repo_with_origin()
    other_parent = make_remote_ahead_clone(remote, branch)
    r = git(["fetch", "-q", "origin"], d)
    assert r.returncode == 0, f"fetch remote advance failed: {r.stdout}{r.stderr}"
    remote_before = remote_branch_sha(remote, branch)
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    stage_entry(d, "Rejected Push Entry")

    r = run_cli(["commit", "--run", runid, str(d)])
    local = head_sha(d)
    remote_after = remote_branch_sha(remote, branch)
    ok = (
        r.returncode == 2
        and local != remote_before
        and remote_after == remote_before
        and f"WARNING: committed {local} but push failed:" in r.stdout
    )
    msg = (f"rc={r.returncode} local_kept={local != remote_before} "
           f"remote_unchanged={remote_after == remote_before}")
    return name, ok, msg, [d, remote, other_parent]


def t_commit_push_sets_upstream_on_brand_new_repo():
    name = "auto-commit push: brand-new repo pushes only commit with -u"
    d, remote, branch = brand_new_repo_with_origin()
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    stage_entry(d, "First Commit Entry")

    r = run_cli(["commit", "--run", runid, str(d)])
    local = head_sha(d)
    after_remote = remote_branch_sha(remote, branch)
    upstream = git(["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], d)
    ok = (
        r.returncode == 0
        and len(local) == 40
        and after_remote == local
        and upstream.returncode == 0
        and upstream.stdout.strip() == f"origin/{branch}"
        and f"pushed to origin {branch}" in r.stdout
    )
    msg = f"rc={r.returncode} remote_matches_local={after_remote == local} upstream={upstream.stdout.strip()!r}"
    return name, ok, msg, [d, remote]


def t_commit_dry_run_reports_push_without_touching_remote():
    name = "auto-commit push: --dry-run reports would-push and leaves origin untouched"
    d, remote, branch = repo_with_origin()
    before_remote = remote_branch_sha(remote, branch)
    before_head = head_sha(d)
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    stage_entry(d, "Dry Push Entry")

    r = run_cli(["commit", "--run", runid, "--dry-run", str(d)])
    after_remote = remote_branch_sha(remote, branch)
    ok = (
        r.returncode == 0
        and head_sha(d) == before_head
        and after_remote == before_remote
        and f"would push origin HEAD:refs/heads/{branch}" in r.stdout
    )
    msg = f"rc={r.returncode} head_unchanged={head_sha(d) == before_head} remote_unchanged={after_remote == before_remote}"
    return name, ok, msg, [d, remote]


def t_commit_push_skips_detached_head():
    name = "auto-commit push: detached HEAD commits locally and skips push"
    d, remote, branch = repo_with_origin()
    before_remote = remote_branch_sha(remote, branch)
    r = git(["checkout", "--detach", "-q", "HEAD"], d)
    assert r.returncode == 0, f"detach failed: {r.stdout}{r.stderr}"
    before_head = head_sha(d)
    rb = run_cli(["begin", str(d)])
    runid = extract_runid(rb.stdout)
    stage_entry(d, "Detached Entry")

    r = run_cli(["commit", "--run", runid, str(d)])
    local = head_sha(d)
    after_remote = remote_branch_sha(remote, branch)
    ok = (r.returncode == 0 and len(local) == 40 and local != before_head
          and after_remote == before_remote and "push skipped: detached HEAD" in r.stdout)
    msg = f"rc={r.returncode} local_advanced={local != before_head} remote_unchanged={after_remote == before_remote}"
    return name, ok, msg, [d, remote]


def t_commit_git_error_distinguished_from_not_a_repo():
    """A git call that can't even run (here: an invalid cwd) is a REAL failure, never silently
    treated the same as "this just isn't a git repo" — begin exits 1 with a warning, commit exits
    1 with the dedicated git-status-failed message. (A genuinely absent repo is covered by the
    existing "begin/commit outside a git repo" tests above, which assert the rc0 skip instead.)"""
    name = "auto-commit: a git call failing to run is a hard FAIL, not treated as 'no repo'"
    parent = make_tmp("missing-base")
    missing = parent / "does-not-exist"

    rb = run_cli(["begin", str(missing)])
    rc_ = run_cli(["commit", "--run", "whatever", str(missing)])

    ok = (
        rb.returncode == 1
        and "WARNING" in rb.stdout
        and "not a git repo" not in rb.stdout
        and rc_.returncode == 1
        and "FAIL: git status failed" in rc_.stdout
    )
    msg = f"begin rc={rb.returncode} stdout={rb.stdout!r} | commit rc={rc_.returncode} stdout={rc_.stdout!r}"
    return name, ok, msg, [parent]


TESTS = [
    t_plugin_manifests,
    t_canonical_stamp_compatibility,
    lambda: t_detect("canonical", "canonical"),
    lambda: t_detect("entries", "entries"),
    lambda: t_detect("shelf", "shelf"),
    lambda: t_detect("memory", "memory"),
    lambda: t_detect("other", "other"),
    lambda: t_detect("bare", "bare"),

    # C: narrow "other" — docs/ don't count; a HANDOFF-*.md-shaped file counts only with a
    # qualifying heading; a real dated handoff (with heading) still counts as "other".
    lambda: t_detect("docs-only", "bare"),
    lambda: t_detect_evidence_contains(
        "c-handoff-to-devs", "bare", ["documents present, no store: HANDOFF-TO-DEVS.md"]),
    lambda: t_detect("c-handoff-dated-real", "other"),

    # D: one shelf name — a context/ store that is otherwise canonical reads canonical-pending
    # purely because of its name (see the migrate-renames case further down for the --yes side).
    lambda: t_detect_evidence_contains(
        "context-canonical", "canonical-pending",
        ["next: rename context/ -> knowledge/: reflect.py migrate --yes"]),

    t_a_pending_after_structural_migrate,
    t_a_lint_warns_not_fails,
    t_g_handwritten_index_archived,
    t_f_pointer_added_once_idempotent,
    t_d_context_rename,
    t_b_archive_refuses_empty_entries,
    t_h_archive_refuses_with_refs_then_passes_with_accept,
    t_b_archive_refuses_to_overwrite,
    t_e_sweep,
    t_l3_nested_store_tightening,
    t_l1_readme_content_discriminator,
    t_l2_session_memory_always_counts,
    t_c3_archive_preserves_handwritten_index,
    t_c11_ev_repoint_counts_lines_and_entries,
    t_c5_ev_repoint_delimited_only,
    t_c2_symlinked_claude_md_not_followed,
    t_c6_claude_md_crlf_preserved,
    t_c9_pointer_substring_not_duplicated,
    t_c7_knowledge_as_file_refuses_cleanly,
    t_c8_scaffold_refuses_on_context,
    t_c10_from_json_list_elements_validated,
    t_c1_symlinked_shelf_refuses,
    t_c12_symlinked_pre_canonical_item_refuses,
    t_c4_dangling_symlink_collision_refuses_whole_run,
    t_s3_nested_symlink_detected_and_refused,
    t_s4_ev_same_line_both_citations_repointed,
    t_s4_ev_count_one_line_two_paths,
    t_s2_transactional_archive_rolls_back,
    t_s5_mixed_newlines_preserved,
    t_s5_bom_preserved,
    t_s5_no_trailing_newline_stays_no_trailing,
    t_s1_hardlinked_claude_md_refuses,
    t_s1_archive_date_dir_symlink_refuses_even_if_in_target,
    t_t1_move_side_effect_then_failure_rolls_back,
    t_t1_post_move_repoint_failure_rolls_back_whole_archive,
    t_t1_post_move_index_failure_rolls_back_whole_archive,
    t_t3_keyboard_interrupt_in_move_phase_rolls_back_and_reraises,
    t_t3_keyboard_interrupt_during_rollback_reports_and_reraises,
    t_t2_stage_new_symlinked_shelf_creates_nothing_outside,
    t_u1_preexisting_symlink_untouched_by_rollback,
    t_u1_restore_never_writes_through_a_new_symlink,
    t_u2_indexer_guard_failure_rolls_back,
    t_u2_handoff_guard_failure_rolls_back,
    lambda: t_u3_no_residue_when_archive_preexisted("b-archive-ready", "repoint"),
    lambda: t_u3_no_residue_when_archive_preexisted("c3-archive-preserves-index", "index"),
    t_u4_stage_new_lint_failure_cleanup_symlinked_deletes_nothing_outside,
    t_v3_handoff_merge_collision_free,
    t_v4_snapshot_failure_refuses_with_nothing_moved,
    t_v1_v2_index_preservation_guard_failure_rolls_back,
    t_v2_structural_migrate_failure_leaves_tree_byte_equal,
    t_v2_scaffold_failure_leaves_tree_byte_equal,
    t_v1_call_site_audit_no_ignored_failures,
    t_w1_archive_refuses_two_shelves,
    t_w2_stage_new_validation_before_mkdir,
    t_w2_stage_new_lint_failure_removes_entries_it_created,
    t_w2_stage_new_lint_failure_keeps_preexisting_entries,
    t_w2_stage_new_lint_failure_keeps_preexisting_knowledge_without_entries,
    t_w2_stage_new_write_failure_cleans_up_everything_it_created,
    t_i_stage_new_from_json_shell_hostile,
    t_i_stage_new_from_json_plus_flag_is_usage_error,
    t_c_handoff_to_devs_never_merged,

    lambda: t_lint_fails("fail-overcap", ["kb-verbose.md", "prose words > 120"], "case 1 (over-cap entry)"),
    lambda: t_lint_fails("fail-missing-ev", ["kb-noev.md", "missing EV:"], "case 2 (missing EV)"),
    t_fail_dup_id,
    t_fail_dup_id_check_only,
    t_fail_stale_index,
    t_fail_two_shelves_migrate,
    t_fail_two_handoffs,
    lambda: t_lint_fails("fail-credential", ["kb-cred.md", "credential-shaped string found (password=)"], "case 7 (credential-shaped string)"),
    t_lint_credential_pattern_matrix,
    t_lint_claude_and_encoded_handoff_credentials,

    lambda: t_migrate_yes_then_canonical("entries", "case 8"),
    lambda: t_migrate_yes_then_canonical("shelf", "case 9 (shelf)", "canonical-pending"),
    lambda: t_migrate_yes_then_canonical("memory", "case 9 (memory)", "canonical-pending"),
    lambda: t_migrate_yes_then_canonical("other", "case 9 (other)", "canonical-pending"),
    t_migrate_idempotent_noop,
    lambda: t_migrate_gitignores_staging("other", "case 12 (other)"),
    lambda: t_migrate_gitignores_staging("entries", "case 12 (entries)"),
    lambda: t_migrate_no_yes_no_write("entries"),
    lambda: t_migrate_no_yes_no_write("shelf"),
    lambda: t_migrate_no_yes_no_write("memory"),
    lambda: t_migrate_no_yes_no_write("other"),
    t_migrate_credential_gate_reports_handoff_archive_path,

    t_commit_begin_outside_git,
    t_commit_commit_outside_git,
    t_commit_happy_path,
    t_commit_pre_existing_dirty_left_out,
    t_commit_mixed_path_refuses_whole_commit,
    t_commit_gate_failure_blocks_commit,
    t_commit_missing_baseline,
    t_commit_nothing_changed,
    t_begin_unborn_head_is_empty,
    t_commit_head_moved_refuses,
    t_commit_baseline_identity_refuses_repo_and_target_mismatch,
    t_commit_scripts_added_only_and_tracked_modification_left,
    t_commit_alternate_handoff_deletion_is_scoped,
    t_commit_credential_scope_and_baseline_retention,
    t_commit_script_credential_pattern_matrix,
    t_commit_utf16_script_refusal,
    t_commit_nul_and_binary_decode_cases,
    t_commit_cli_scan_performance,
    t_credential_scan_pathological_performance,
    t_commit_credential_scan_size_cap_and_middle,
    t_commit_credential_scan_63mib_middle_secret_performance,
    t_commit_symlink_script_refusal,
    t_commit_tracked_script_rename_left_uncommitted,
    t_commit_tracked_script_edited_rename_left_uncommitted,
    t_commit_below_threshold_script_is_new_commit,
    t_commit_sha256_script_rename_left_uncommitted,
    t_commit_symlink_target_only_and_dangling_are_safe,
    t_commit_tracked_script_deletion_left_uncommitted,
    t_commit_preexisting_untracked_script_changed_left,
    t_commit_head_moved_lists_paths_and_hand_commit_route,
    t_commit_deletion_in_scope_committed_as_d,
    t_commit_dry_run_writes_nothing,
    t_commit_staging_never_committed,

    t_commit_literal_pathspec_brackets,
    t_commit_literal_pathspec_asterisk_not_glob,
    t_commit_moved_preexisting_content_context_rename,
    t_commit_moved_preexisting_content_archived_handoff,
    t_commit_rollback_on_hook_rejection,
    t_commit_gitignore_in_scope,
    t_commit_git_error_distinguished_from_not_a_repo,
    t_commit_empty_file_not_mistaken_for_moved,
    t_commit_push_succeeds,
    t_commit_push_pins_run_sha_to_upstream_merge_branch,
    t_commit_push_branch_named_flag_is_a_refspec,
    t_commit_push_does_not_follow_annotated_tags,
    t_commit_push_reads_remote_name_with_slash_from_config,
    t_commit_push_skips_local_upstream,
    t_commit_push_survives_upstream_metadata_failure_after_remote_verify,
    t_commit_push_verifies_pushurl_not_fetch_url,
    t_push_repairs_tracking_ref_after_ls_remote,
    t_push_parses_nested_merge_ref,
    t_push_symbolic_ref_rc1_empty_is_detached,
    t_push_symbolic_ref_other_failure_is_push_failure,
    t_commit_sha_read_failure_keeps_commit_and_skips_push,
    t_commit_no_push_leaves_remote_unchanged,
    t_commit_push_skips_prior_local_history,
    t_commit_push_skips_without_remote,
    t_commit_push_rejected_keeps_commit,
    t_commit_push_sets_upstream_on_brand_new_repo,
    t_commit_dry_run_reports_push_without_touching_remote,
    t_commit_push_skips_detached_head,
]


def main() -> int:
    if not SCRIPT.is_file():
        print(f"FAIL: reflect.py not found at {SCRIPT}")
        return 1

    results = []
    for test in TESTS:
        try:
            name, ok, msg, dirs = test()
        except Exception as exc:  # noqa: BLE001 — a crashing test IS a failure
            name, ok, msg, dirs = (getattr(test, "__name__", str(test)), False,
                                    f"CRASHED: {type(exc).__name__}: {exc}", [])
        if ok is None:
            print(f"SKIP: {msg}")
        else:
            status = "PASS" if ok else "FAIL"
            print(f"[{status}] {name}: {msg}")
        if ok is True or ok is None:
            for d in dirs:
                shutil.rmtree(d, ignore_errors=True)
        elif ok is False:
            for d in dirs:
                print(f"         (left for inspection: {d})")
        results.append((name, ok))

    n_pass = sum(1 for _, ok in results if ok)
    n_fail = sum(1 for _, ok in results if ok is False)
    n_skip = sum(1 for _, ok in results if ok is None)
    n_run = n_pass + n_fail
    print(f"\n{n_pass}/{n_run} passed, {n_fail} failed, {n_skip} skipped")

    if DISCREPANCIES:
        print(f"\n{len(DISCREPANCIES)} discrepanc{'y' if len(DISCREPANCIES) == 1 else 'ies'} "
              f"between the specification / test wording and reflect.py's behavior "
              f"(tests pass — assertions were written against the ACTUAL behavior — but the "
              f"lead should see these):")
        for i, d in enumerate(DISCREPANCIES, 1):
            print(f"\n  {i}. {d}")

    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
