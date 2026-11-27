# reflect

`reflect` is a portable session-ending skill for filing what the next session needs into a
project's own knowledge store. It distils facts, decisions, rules, handoff state, and useful
automation; deduplicates and bounds entries; regenerates indexes; runs validation; and can commit
only the files changed by that run.

The implementation is Python standard library only and works with Claude Code, Codex, Grok, and
desktop Skills/Capabilities uploads. The skill is explicitly invoked with `/reflect` or `$reflect`.

## What it does

1. Detects the current knowledge-store dialect and prints its evidence.
2. Offers a one-confirm migration to the canonical shape when needed.
3. Distils a bounded digest of the current session.
4. Files validated, deduplicated entries and a single handoff.
5. Regenerates indexes and runs the gate.
6. Auto-commits the run's scoped changes unless `--no-auto-commit` is used; `--no-push` keeps a
   successful commit local.

The canonical store uses one `knowledge/` shelf, one fact per entry, generated indexes, and a
single `HANDOFF.md`. A legacy `context/` shelf is detected and can be migrated.

## Install

Claude Code marketplace:

```text
/plugin marketplace add Mabuti/reflect
/plugin install reflect@reflect
```

Codex CLI:

```text
codex plugin marketplace add Mabuti/reflect
codex plugin add reflect@reflect
```

Grok CLI after cloning:

```bash
git clone https://github.com/Mabuti/reflect.git
grok plugin install ./reflect --trust
```

For Claude desktop or another Skills/Capabilities uploader, build the desktop artifact with
`bash build.sh` (or `pwsh ./build.ps1`) and upload `reflect.zip`.

## Repository layout

```text
.claude-plugin/       Claude Code manifest and single-plugin marketplace
.codex-plugin/        Codex manifest
commands/reflect.md   Claude Code `/reflect` command
codex/prompts/        Codex prompt mirror
skills/reflect/       SKILL.md, scripts, references, and integration tests
build.sh              Linux/macOS build
build.ps1             Windows build
reflect-plugin.zip    generated Claude Code/Codex plugin artifact
reflect.zip           generated desktop Skills artifact
```

The ZIP files are generated outputs and are intentionally gitignored. See [INSTALL.md](INSTALL.md)
for method-specific setup, updates, and removal.

## License

MIT. See [LICENSE](LICENSE).
