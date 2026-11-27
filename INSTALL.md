# Install — reflect

`reflect` is a standalone, cross-platform skill. It uses Python 3 and the standard library only.
Run it from the project whose knowledge store should be updated. It never needs a fixed machine
path or a separate service.

## Claude Code — marketplace

In Claude Code, add the marketplace and install the plugin:

```text
/plugin marketplace add Mabuti/reflect
/plugin install reflect@reflect
```

Restart Claude Code if it was already running. Invoke `/reflect` explicitly. The command performs
the begin, detect, migrate-if-needed, distil, file, validate, commit, and report phases described
in `skills/reflect/SKILL.md`.

## Claude Code — local clone

Clone the repository, then install the checkout as a local plugin using the local-plugin workflow
provided by your Claude Code version:

```bash
git clone https://github.com/Mabuti/reflect.git
```

From the directory containing the cloned `reflect/` directory (the clone's parent), add it as a
local marketplace and install the plugin in Claude Code:

```text
/plugin marketplace add ./reflect
/plugin install reflect@reflect
```

The two `/plugin` commands add the local clone as a marketplace and install its `reflect` plugin.
The plugin root is the cloned `reflect` directory. Its command is `commands/reflect.md`, and its
skill body is `skills/reflect/SKILL.md`. A direct copy of `skills/reflect/` into a Claude Code
skills directory provides the skill body but not the slash command.

## Codex CLI

Use the repository as a Codex plugin marketplace:

```text
codex plugin marketplace add Mabuti/reflect
codex plugin add reflect@reflect
```

The Codex manifest points at `./skills/`. Invoke `$reflect` explicitly when automatic selection is
not desired.

For a manual skill-only install, copy the directory `skills/reflect/` to the Codex skills directory
under the name `reflect`, such as `~/.codex/skills/reflect/` or the directory selected by your
`CODEX_HOME`. The copied directory must contain `SKILL.md` at its root.

## Grok CLI

Clone the repository and install its root as a trusted local plugin:

```bash
git clone https://github.com/Mabuti/reflect.git
grok plugin install ./reflect --trust
```

Invoke the installed `reflect` skill explicitly. To update a local install, pull the clone and
repeat the install command. To remove it, use `grok plugin uninstall reflect`.

## Claude desktop — Skills/Capabilities upload

Build the desktop artifact from the repository root:

```bash
bash build.sh
```

On Windows PowerShell:

```powershell
pwsh ./build.ps1
```

Upload `reflect.zip`. This archive contains one top-level `reflect/` folder with `SKILL.md` and
its supporting files. It does not provide a slash command; invoke the uploaded skill by name.

## Build artifacts

The builders emit two different archives:

- `reflect-plugin.zip` contains the Claude Code and Codex plugin manifests, command, skill, agent
  metadata, scripts, and references.
- `reflect.zip` contains the desktop Skills/Capabilities layout only.

Both archives are ignored by Git. The builders fail before replacing an existing archive if a
required source file is missing or unreadable.

## Requirements and behavior

- Python 3; no third-party packages.
- Git for the begin and commit phases. Migration and validation can run outside a Git repository.
- A project directory, optionally containing `knowledge/` or legacy `context/`.
- An optional host Agent tool. Filing falls back to the current session when no worker tool exists.

Pass `--no-auto-commit` to leave filing changes for manual review, or `--no-push` to keep an
automatic commit local. Read `skills/reflect/SKILL.md` before using the write phases.
