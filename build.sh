#!/usr/bin/env bash
# build.sh — regenerate BOTH distribution zips for reflect (WSL/Linux/macOS).
#
# Uses a FIXED manifest of required files, a disk
# preflight that fails loudly on any unlisted file, and an atomic `.partial`-then-rename write so a
# failed build never leaves a half-written zip in place. The preflight checks every source before
# either archive is opened, and the completed archive replaces the old one atomically.
#
# Emits two DIFFERENT, NON-INTERCHANGEABLE artifacts:
#
#   1. reflect-plugin.zip — Claude Code and Codex CLI plugin (CLI + desktop app's Claude Code,
#      and the marketplaces). Archive ROOT holds .claude-plugin/plugin.json, .codex-plugin/plugin.json,
#      commands/reflect.md and the skills/ component dir.
#      NOT SKILL.md at the root (older format; fails `claude plugin validate`).
#
#   2. reflect.zip — Claude desktop app / claude.ai *Skills* upload. Archive holds a single
#      top-level folder `reflect/` with SKILL.md inside (reflect/SKILL.md) — no
#      .claude-plugin wrapper and no commands/ (the desktop Skills format has no slash-command
#      routing) and no codex/prompts (Codex reads that directly off a checkout, never off either
#      zip — Codex reads prompts directly from a checkout, not from either archive).
#
# MANIFEST SHAPE — a fixed list PLUS two globs, not one flat fixed list, and that split is
# deliberate:
#   - `skills/reflect/SKILL.md`, `agents/openai.yaml`, and `scripts/reflect.py` are named,
#     required files with known filenames — fixed entries, and the build fails loudly, naming the
#     file, if any is missing.
#   - `scripts/reflect_lib/**/*.py` and `references/*.md` are each a whole SET of files whose
#     names may grow over time. Both are discovered by GLOB at build time, the same way a
#     the builder discovers `assets/templates/**` by walking a directory rather than naming each
#     template file. An empty or missing directory for either FAILS the build loudly —
#     that is the correct outcome when a required directory is missing.
#   - The preflight below therefore only checks for stray `*.py` files sitting directly under
#     `scripts/` (not inside `scripts/reflect_lib/`, which is globbed and always swept in) that
#     aren't `reflect.py` — that is the one place a new required file could silently slip past the
#     fixed list without this check.

set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
plugin_zip="$root/reflect-plugin.zip"
skill_zip="$root/reflect.zip"

# Claude Code/Codex plugin zip: arcname == source path (relative to root). Fixed files only —
# scripts/reflect_lib/**/*.py and references/*.md are appended dynamically below.
plugin_files=(
    ".claude-plugin/plugin.json"
    ".codex-plugin/plugin.json"
    "LICENSE"
    "README.md"
    "commands/reflect.md"
    "skills/reflect/SKILL.md"
    "skills/reflect/agents/openai.yaml"
    "skills/reflect/scripts/reflect.py"
)

# Skills-upload zip: source path -> arcname under the reflect/ folder. Only what ships inside
# skills/reflect/ — no .claude-plugin, no commands/, no codex/prompts.
skill_map=(
    "LICENSE|reflect/LICENSE"
    "skills/reflect/SKILL.md|reflect/SKILL.md"
    "skills/reflect/agents/openai.yaml|reflect/agents/openai.yaml"
    "skills/reflect/scripts/reflect.py|reflect/scripts/reflect.py"
)

command -v python3 >/dev/null 2>&1 || { echo "build.sh: python3 not found" >&2; exit 1; }

# Preflight: any *.py sitting directly under scripts/ that isn't reflect.py is a required file this
# fixed manifest doesn't know about yet (reflect_lib/*.py is globbed separately and always included,
# so files actually inside that subdirectory are not flagged here).
skill_dir="$root/skills/reflect"
unlisted=()
for f in "$skill_dir"/scripts/*.py; do
    [ -e "$f" ] || continue
    rel="${f#"$root"/}"
    if [ "$rel" != "skills/reflect/scripts/reflect.py" ]; then
        unlisted+=("$rel")
    fi
done
if [ "${#unlisted[@]}" -gt 0 ]; then
    echo "build.sh: file(s) directly under scripts/ not present in the fixed manifest:" >&2
    for f in "${unlisted[@]}"; do
        echo "  $f" >&2
    done
    echo "build.sh: add each to plugin_files/skill_map in BOTH build.sh and build.ps1, or move it" \
         "into scripts/reflect_lib/ if it belongs to the globbed library." >&2
    exit 1
fi

# GLOB 1: scripts/reflect_lib/**/*.py — library modules. Fails loudly if the directory is missing
# or empty rather than shipping a silently smaller zip.
lib_dir="$skill_dir/scripts/reflect_lib"
lib_files=()
if [ -d "$lib_dir" ]; then
    while IFS= read -r -d '' f; do
        lib_files+=("${f#"$root"/}")
    done < <(find "$lib_dir" -type f -name '*.py' -print0 | sort -z)
fi
if [ "${#lib_files[@]}" -eq 0 ]; then
    echo "build.sh: no files found under skills/reflect/scripts/reflect_lib/*.py" \
         "— the library directory must be present before building." >&2
    exit 1
fi

# GLOB 2: references/*.md — reference docs. Same fail-loudly rule. Non-recursive: this
# skill's references/ has no subdirectories in the planned layout.
refs_dir="$skill_dir/references"
ref_files=()
if [ -d "$refs_dir" ]; then
    while IFS= read -r -d '' f; do
        ref_files+=("${f#"$root"/}")
    done < <(find "$refs_dir" -maxdepth 1 -type f -name '*.md' -print0 | sort -z)
fi
if [ "${#ref_files[@]}" -eq 0 ]; then
    echo "build.sh: no files found under skills/reflect/references/*.md" \
         "— the references directory must be present before building." >&2
    exit 1
fi

for f in "${lib_files[@]}" "${ref_files[@]}"; do
    plugin_files+=("$f")
    skill_map+=("$f|reflect/${f#skills/reflect/}")
done

ROOT="$root" PLUGIN_ZIP="$plugin_zip" SKILL_ZIP="$skill_zip" \
PLUGIN_FILES="$(printf '%s\n' "${plugin_files[@]}")" \
SKILL_MAP="$(printf '%s\n' "${skill_map[@]}")" python3 - <<'PY'
import os, zipfile

root = os.environ["ROOT"]

# Preflight every source (exists, is a regular file, opens for reading) before touching either
# archive; write to a `<zip>.partial` temp file beside the target and os.replace() it into place
# only once the archive is complete, so a failed build leaves either nothing new or the previous
# zip, never a half-written one. Uses the same atomic-build shape and the
# reasoning in its header (unreadable/deleted sources, directory targets, symlink/hardlink
# `.partial` paths) — not repeated here, just relied on.
def build(out, pairs):
    for src, _arc in pairs:
        full = os.path.join(root, src)
        if not os.path.exists(full):
            raise SystemExit(f"build.sh: missing file: {src}")
        if not os.path.isfile(full):
            raise SystemExit(f"build.sh: not a regular file: {src}")
        try:
            with open(full, "rb"):
                pass
        except OSError as exc:
            raise SystemExit(f"build.sh: unreadable file: {src} ({exc.strerror})")
    if os.path.exists(out) and not os.path.isfile(out):
        raise SystemExit(f"build.sh: output path is not a regular file: {os.path.basename(out)}")
    tmp = out + ".partial"
    if os.path.lexists(tmp) and (os.path.islink(tmp) or not os.path.isfile(tmp)
                                 or os.lstat(tmp).st_nlink > 1):
        raise SystemExit(f"build.sh: temp path is not a regular file: {os.path.basename(tmp)}")
    replaced = False
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for src, arc in pairs:
                z.write(os.path.join(root, src), arcname=arc)
        os.replace(tmp, out)
        replaced = True
    finally:
        if not replaced:
            try:
                os.remove(tmp)
            except OSError:
                pass

plugin_pairs = [(p, p) for p in os.environ["PLUGIN_FILES"].splitlines() if p]
skill_pairs = [tuple(x.split("|", 1)) for x in os.environ["SKILL_MAP"].splitlines() if x]

build(os.environ["PLUGIN_ZIP"], plugin_pairs)
build(os.environ["SKILL_ZIP"], skill_pairs)
PY

echo "Generated:"
echo "  $plugin_zip   (Claude Code plugin / marketplace)"
echo "  $skill_zip    (Claude desktop app / claude.ai Skills upload)"
