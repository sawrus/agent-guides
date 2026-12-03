---
covers:
  - .claude-plugin/**
  - plugins/agentic-gate/**
  - scripts/check_plugin.py
---

# Claude Code plugin: `agentic-gate`

The plugin gives Claude Code the agentic quality gate and guardrails without the `agentic` CLI.
It has no rules, skills, agents, or workflows. For those, use [`agentic install`](README.md).

## Install

Run these commands inside Claude Code:

```text
/plugin marketplace add sawrus/agent-guides
/plugin install agentic-gate@agentic
```

The shell form also works: `claude plugin marketplace add sawrus/agent-guides`, then
`claude plugin install agentic-gate@agentic`. On Claude Code 2.1.275 or later, one step also works:
`/plugin install agentic-gate --marketplace sawrus/agent-guides`.

Python 3 must be on `PATH` (the gate uses only the standard library). The hook commands pick the interpreter with
`"$(command -v python3 || command -v python || echo python3)"`. On Windows, Claude Code runs hooks in Git Bash,
where often only `python` exists. The command picks one interpreter and runs the gate once. A plain
`python3 ... || python ...` would run the gate twice when it exits non-zero. `agentic install` writes `python` on
Windows and `python3` elsewhere (`src/hookmerge.rs`).

## What it does

The plugin registers the same three hooks that `agentic install` writes to `.claude/settings.json`:

| Hook | Event | What it does |
|---|---|---|
| Stop | `--event stop` | When the working tree changed, runs the project checks (`make test`, `make lint`, or `commands` from `.agent/gate.json`) and asks the agent to continue when they fail. It asks once for a CHANGELOG entry when source files changed. Writes `.agentic/gate/last.json`. |
| PreToolUse | `--event guard` | Denies secret reads, force pushes, recursive deletes outside the project, and write SQL on non-local databases. Asks before production access. |
| SessionStart | `--event start` | Adds one line when the checkout is older than the origin default branch. |

The runtime is `plugins/agentic-gate/hooks/gate.py`. See [Quality gate](../agentic-v2-lean/README.md#quality-gate)
for the full behavior. The plugin also adds the `/agentic-gate:status` command. It shows the last gate record.

## Differences from `agentic install`

| | Plugin | `agentic install` |
|---|---|---|
| Needs the CLI | No | Yes |
| Rules, skills, agents, workflows | No | Yes |
| Hosts | Claude Code only | Claude Code, Codex, OpenCode, Copilot |
| Gate and guardrails | Yes | Yes |
| Install baseline | No: every uncommitted change counts as a change | Yes: files that were already uncommitted at install time are ignored |
| Updates | The plugin version (`/plugin update`) | `agentic upgrade` |

## Configuration

Both install methods read the same optional `.agent/gate.json` in the project:

```json
{"commands": ["make test"], "changelog": true, "max_blocks": 3, "guard": {"defaults": true}}
```

## Both the plugin and `agentic install`

A project can have both hook sets, so Stop fires twice for one stop. The gate runs its checks once:

- The two Stop hooks use one project lock (`.agentic/gate/stop.lock`). The second hook waits for the first.
- The second hook sees the same tree within 10 seconds and returns the first answer. It does not run the checks
  again and does not count a second block toward `max_blocks`.
- The guard (PreToolUse) is stateless. Both hooks reach the same decision, and Claude Code shows one deny or one
  question per tool call. The duplicate costs a few milliseconds.

`tests/gate/test_plugin.py` checks this with the plugin copy and an installed copy of the gate. To avoid the
duplicate anyway, run `agentic install --disable-gate` or disable one of them.

## Uninstall

```text
/plugin uninstall agentic-gate@agentic
/plugin marketplace remove agentic
```

The gate leaves state in `.agentic/gate/` in each project. Delete that directory if you do not need it.

## Maintaining the plugin

`plugins/agentic-gate/hooks/gate.py` is a copy of `extensions/codex/hooks/gate/gate.py`. Do not edit it.
After a gate change, run `make plugin-sync`. It copies the file and sets the plugin version to the `Cargo.toml`
version. `make check-plugin` (part of `make lint`) fails when the copy or the version differs.
Manifest formats follow the Claude Code docs: <https://code.claude.com/docs/en/plugins-reference> and
<https://code.claude.com/docs/en/plugin-marketplaces>.
