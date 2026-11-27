#!/usr/bin/env python3
"""reflect.py — the reflect skill's core CLI.

Detects, lints, indexes, scaffolds, gates and migrates a project's knowledge
store to the canonical reflect shape (see references/canonical-shape.md).
Stdlib only, cross-platform (Windows/macOS/Linux/WSL). No network calls,
no database access, ever.

Usage:
    python3 reflect.py <subcommand> [PATH] [options]

Subcommands: detect, scaffold, lint, index, stats, gate, migrate, stage-new, begin, commit.
PATH defaults to the current directory for every subcommand that takes one.
Run `python3 reflect.py <subcommand> --help` for that subcommand's options.

Exit codes: 0 success, 1 check failure or refusal, 2 usage error or a committed-but-push-failed
result.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from reflect_lib import commit as commit_mod, common, detect as detect_mod, filing  # noqa: E402
from reflect_lib import gate as gate_mod, indexer, lint as lint_mod  # noqa: E402
from reflect_lib import migrate as migrate_mod, scaffold, stats  # noqa: E402


def cmd_detect(args) -> int:
    if args.sweep:
        dir_path = common.resolve_target(args.sweep)
        return detect_mod.sweep(dir_path, as_json=args.json)
    target = common.resolve_target(args.path)
    result, evidence = detect_mod.detect(target)
    print(result)
    for e in evidence:
        print(f"  {e}")
    return 0


def cmd_scaffold(args) -> int:
    target = common.resolve_target(args.path)
    return scaffold.scaffold(target)


def cmd_lint(args) -> int:
    target = common.resolve_target(args.path)
    return lint_mod.run(target)


def cmd_index(args) -> int:
    target = common.resolve_target(args.path)
    if args.check:
        return indexer.check(target)
    # V1: indexer.write() now raises instead of returning a nonzero code — this plain CLI
    # command (outside any transaction) converts the raise back to the same exit code.
    try:
        indexer.write(target)
    except (common.UnsafeWriteError, common.StepFailed) as exc:
        print(f"FAIL: {exc}")
        return 1
    return 0


def cmd_stats(args) -> int:
    target = common.resolve_target(args.path)
    return stats.run(target, similar_title=args.similar)


def cmd_gate(args) -> int:
    target = common.resolve_target(args.path)
    return gate_mod.run(target)


def cmd_begin(args) -> int:
    target = common.resolve_target(args.path)
    return commit_mod.begin(target)


def cmd_commit(args) -> int:
    target = common.resolve_target(args.path)
    return commit_mod.commit(target, runid=args.run, dry_run=args.dry_run, no_push=args.no_push)


def cmd_migrate(args) -> int:
    target = common.resolve_target(args.path)
    if args.archive:
        return migrate_mod.run_archive(target, yes=args.yes, accept_refs=args.accept_refs)
    return migrate_mod.run(target, yes=args.yes)


_STAGE_NEW_FIELD_FLAGS = ["title", "type", "conf", "fact", "why", "do", "ev", "tags",
                          "supersedes", "binding"]


def _stage_new_field_flags_given(args) -> list:
    given = []
    for name in _STAGE_NEW_FIELD_FLAGS:
        val = getattr(args, name)
        if name == "binding":
            if val:
                given.append("--binding")
        elif val is not None:
            given.append(f"--{name}")
    return given


def cmd_stage_new(args) -> int:
    target = common.resolve_target(args.path)

    if args.from_json is not None:
        # I: --from-json together with any field flag is a usage error — pick one input shape.
        given = _stage_new_field_flags_given(args)
        if given:
            print(f"FAIL: --from-json cannot be combined with {', '.join(given)} — use one or "
                  f"the other")
            return 2
        return filing.stage_new_from_json(target, args.from_json)

    missing = [f"--{n}" for n in ("title", "type", "conf", "fact", "why", "do", "ev")
               if getattr(args, n) is None]
    if missing:
        print(f"FAIL: missing required flag(s): {', '.join(missing)} (or use --from-json <file>)")
        return 2

    tags = [t.strip() for t in args.tags.split(",")] if args.tags else None
    supersedes = [s.strip() for s in args.supersedes.split(",")] if args.supersedes else None
    return filing.stage_new(
        target, title=args.title, typ=args.type, conf=args.conf,
        fact=args.fact, why=args.why, do=args.do, ev=args.ev,
        tags=tags, supersedes=supersedes, binding=args.binding,
    )


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="reflect.py",
        description="Detect/lint/index/scaffold/gate/migrate a project's knowledge store.",
    )
    sub = p.add_subparsers(dest="subcommand", required=True)

    def add_path_arg(sp):
        sp.add_argument("path", nargs="?", default=None,
                         help="workspace path (default: current directory)")

    sp = sub.add_parser("detect", help="print the detected dialect + evidence")
    add_path_arg(sp)
    sp.add_argument("--sweep", metavar="DIR", default=None,
                     help="E: one row per immediate child dir of DIR (DIR itself is a "
                          "container, never reported), plus any nested store found below it")
    sp.add_argument("--json", action="store_true",
                     help="with --sweep, print a machine-readable JSON list instead of text rows")
    sp.set_defaults(func=cmd_detect)

    sp = sub.add_parser("scaffold", help="build the empty canonical shape")
    add_path_arg(sp)
    sp.set_defaults(func=cmd_scaffold)

    sp = sub.add_parser("lint", help="validate every entries/*.md against the canonical schema")
    add_path_arg(sp)
    sp.set_defaults(func=cmd_lint)

    sp = sub.add_parser("index", help="regenerate knowledge/INDEX.md + _index/<type>.md")
    add_path_arg(sp)
    sp.add_argument("--check", action="store_true",
                     help="do not write; report whether the on-disk INDEX.md is within budget and current")
    sp.set_defaults(func=cmd_index)

    sp = sub.add_parser("stats", help="print store size and, optionally, similarity candidates")
    add_path_arg(sp)
    sp.add_argument("--similar", metavar="TITLE", default=None,
                     help="print existing entries whose title is a likely duplicate of TITLE")
    sp.set_defaults(func=cmd_stats)

    sp = sub.add_parser("gate", help="run lint + index --check")
    add_path_arg(sp)
    sp.set_defaults(func=cmd_gate)

    sp = sub.add_parser("begin", help="snapshot pre-existing dirty/untracked paths before a run")
    add_path_arg(sp)
    sp.set_defaults(func=cmd_begin)

    sp = sub.add_parser("commit", help="commit only what this run filed into the knowledge store")
    add_path_arg(sp)
    sp.add_argument("--run", required=True, metavar="RUNID",
                     help="the runid `begin` printed for this run")
    sp.add_argument("--dry-run", action="store_true",
                     help="print the commit and push plan (ours / left uncommitted) and write nothing")
    sp.add_argument("--no-push", action="store_true",
                     help="commit normally but do not push the new commit")
    sp.set_defaults(func=cmd_commit)

    sp = sub.add_parser("migrate", help="restructure an existing store into canonical shape, once")
    add_path_arg(sp)
    sp.add_argument("--yes", action="store_true",
                     help="perform the migration (default: preflight only, no writes)")
    sp.add_argument("--archive", action="store_true",
                     help="B: move converted pre-canonical originals into "
                          "<shelf>/_archive/pre-canonical-<date>/ (only valid on a canonical or "
                          "canonical-pending store; combine with --yes to write)")
    sp.add_argument("--accept-refs", action="store_true",
                     help="H: proceed with --archive --yes even though references to a path "
                          "about to move were found outside the shelf")
    sp.set_defaults(func=cmd_migrate)

    sp = sub.add_parser("stage-new", help="write one new entry file and lint it immediately")
    add_path_arg(sp)
    sp.add_argument("--title", default=None)
    sp.add_argument("--type", default=None, choices=sorted(common.TYPES))
    sp.add_argument("--conf", default=None, choices=sorted(common.CONF))
    sp.add_argument("--fact", default=None)
    sp.add_argument("--why", default=None)
    sp.add_argument("--do", default=None)
    sp.add_argument("--ev", default=None)
    sp.add_argument("--tags", default=None, help="comma-separated")
    sp.add_argument("--supersedes", default=None, help="comma-separated ids")
    sp.add_argument("--binding", action="store_true")
    sp.add_argument("--from-json", metavar="FILE", default=None,
                     help="I: read title/type/conf/fact/why/do/ev(+tags/supersedes/binding) "
                          "from a JSON object in FILE ('-' for stdin) instead of the flags "
                          "above — required when entry text holds shell-hostile substrings "
                          "(->, >=, <root>, touch, quotes). Mutually exclusive with every "
                          "field flag above.")
    sp.set_defaults(func=cmd_stage_new)

    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except FileNotFoundError as exc:
        print(f"FAIL: {exc}")
        return 1
    except PermissionError as exc:
        print(f"FAIL: permission denied: {exc}")
        return 1
    except (common.UnsafeWriteError, common.StepFailed) as exc:
        # V1: a final safety net — every command handler is expected to catch these itself
        # (and most run a transaction that rolls back first), but a bare raise here still
        # becomes a clean FAIL and a nonzero exit, never a traceback.
        print(f"FAIL: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
