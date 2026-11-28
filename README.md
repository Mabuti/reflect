<p align="center">
  <img src="assets/banner.png" alt="reflect — file what the next session needs" width="840">
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-818cf8?style=flat-square" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/python-stdlib%20only-a5b4fc?style=flat-square" alt="Python standard library only">
  <img src="https://img.shields.io/badge/Claude%20Code-plugin-c7d2fe?style=flat-square" alt="Claude Code plugin">
  <img src="https://img.shields.io/badge/Codex-plugin-c7d2fe?style=flat-square" alt="Codex plugin">
  <img src="https://img.shields.io/badge/Grok-plugin-c7d2fe?style=flat-square" alt="Grok plugin">
</p>

<p align="center">
  <b>A session-ending skill for coding agents.</b><br>
  It files what the next session needs into your project's own knowledge store.
</p>

---

Every agent session learns things: a command that finally worked, a decision and its reason, a
trap you walked into, where the work stopped. Most of it is gone when the session ends.

`reflect` runs at the end of a session. It turns what was learned into short, checked, one-fact
entries in a `knowledge/` folder that lives in your repository, next to the code it describes. The
next session reads the index and starts where this one stopped.

## Highlights

| | |
|---|---|
| **One fact per entry** | Short entries with a type, a confidence level and evidence. Each one is capped in length. |
| **Deduplicated** | New facts are checked against the store before they are written. |
| **Generated indexes** | Indexes are rebuilt from the entries, so they never drift. |
| **One handoff** | A single `HANDOFF.md` says where the work stopped and what comes next. |
| **Linted and gated** | Every run ends with lint plus an index check. A failure is reported, not hidden. |
| **Scoped commits** | Commits only the files this run changed. `--no-auto-commit` and `--no-push` are available. |
| **Migrates old layouts** | Detects older store layouts and offers a one-confirm migration to the canonical shape. |
| **No dependencies** | Python standard library only. Runs on Linux, macOS, Windows and WSL. |

## How it works

```mermaid
flowchart LR
    A["Session ends"] --> B["Detect store layout"]
    B -->|"older layout"| M["Offer one-confirm migration"]
    M --> C
    B -->|"canonical"| C["Distil a bounded digest"]
    C --> D["File deduplicated entries and handoff"]
    D --> E["Regenerate indexes"]
    E --> F{"Gate: lint and index check"}
    F -->|"pass"| G["Commit the files this run changed"]
    F -->|"fail"| H["Report the failure verbatim"]
```

1. **Detect** the current knowledge-store layout and print the evidence for the decision.
2. **Migrate** to the canonical shape when needed, after one confirmation.
3. **Distil** a bounded digest of the session: facts, decisions, rules, handoff state, automation.
4. **File** validated, deduplicated entries and a single handoff.
5. **Index** the store again and run the **gate**.
6. **Commit** the run's scoped changes, unless you opt out.

## The store it builds

```text
knowledge/
├── SCHEMA.md        entry format, stamped `canonical: reflect/1`
├── INDEX.md         generated door: newest entries and pointers to each type index
├── _index/          generated per-type indexes (decision, trap, environment, ...)
└── entries/
    ├── kb-cache-ttl-is-per-tenant.md
    └── kb-staging-deploy-needs-vpn.md
HANDOFF.md           where the work stopped and what comes next
```

A legacy `context/` shelf is detected too and can be migrated.

## Install

**Claude Code** (marketplace):

```text
/plugin marketplace add Mabuti/reflect
/plugin install reflect@reflect
```

**Codex CLI:**

```text
codex plugin marketplace add Mabuti/reflect
codex plugin add reflect@reflect
```

**Grok CLI** (after cloning):

```bash
git clone https://github.com/Mabuti/reflect.git
grok plugin install ./reflect --trust
```

**Claude desktop / other Skills uploaders:** run `bash build.sh` (or `pwsh ./build.ps1`) and
upload `reflect.zip`.

See [INSTALL.md](INSTALL.md) for every method, updates and removal.

## Use

`reflect` runs only when you ask for it:

```text
/reflect          # Claude Code
$reflect          # Codex
```

It reads the session, files what matters, runs the gate and reports what it did.

## Repository layout

```text
.claude-plugin/       Claude Code manifest and single-plugin marketplace
.codex-plugin/        Codex manifest
commands/reflect.md   Claude Code /reflect command
codex/prompts/        Codex prompt mirror
skills/reflect/       SKILL.md, scripts, references and integration tests
assets/               logo and banner (SVG source, PNG renders, ASCII)
build.sh / build.ps1  build the plugin and desktop ZIPs (generated, gitignored)
```

Run the test suite with `python3 skills/reflect/tests/run.py`.

## Logo

<p>
  <img src="assets/logo-256.png" alt="reflect logo" width="96" align="left">
  The mark is a stack of entries with its reflection below the line: what one session files, the
  next one reads. SVG sources and high-resolution PNGs are in <a href="assets/"><code>assets/</code></a>.
</p>
<br clear="left">

```text
                 *
             .-------.
          .-------------.
       .-------------------.
    ===========================
       '-------------------'
          ' - - - - - - '
             ' . . . '
                 .

           r e f l e c t
    file what the next session needs
```

## License

MIT. See [LICENSE](LICENSE).
