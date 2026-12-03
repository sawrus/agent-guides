---
covers:
  - src/bench.rs
  - src/bench/**
  - scripts/bench_user.py
  - scripts/bench_sdlc.py
  - tests/bench_user/**
---

# Bench on your repository

`agentic bench` answers one question for a team lead: do the agentic rules and the gate help on **my**
repository? It runs the same tasks twice on a clean copy of your repository, once without agentic and once with
your agentic install, and compares the results.

The [SDLC benchmark](agentic-v2-lean/README.md) of this repository runs fixed tasks on fixture projects. `agentic
bench` uses the same harness (the headless agent session, trace parsing, token and cost accounting, gate records,
and the statistics), but with your code and your tasks.

## What it measures

Two variants, both built from your `HEAD` commit:

| Variant | Content |
|---|---|
| `plain` | `HEAD` without agentic files. The files that the committed `.agentic.json` manages are removed, and the manifest too. Merged configs (`.claude/settings.json`, `.opencode/opencode.json`, `.codex/config.toml`) keep your content: only agentic's keys and hook entries go. Paths outside the copy (global configs in `$HOME`, `..`) are never touched. |
| `agentic` | `HEAD` plus your agentic install: the selection in the `.agentic.json` committed at `HEAD` (`agentic upgrade --force` in the copy, with the current binary). Without a committed `.agentic.json`: a default install (`--areas software --specializations software.backend,software.general`). |

Both variants read `.agentic.json` from `HEAD`. When the file in your checkout is not committed or has uncommitted
changes, the bench stops and asks you to commit it. When `HEAD` has agentic files (`.agent/`) but no committed
manifest, the plan warns: the plain variant keeps those files.

Each variant is a fresh repository with one commit of its tree, so no agent can read the other variant's history.
The tasks file is removed from both copies (`.agentic/bench/` and the `--tasks` file when it lies in the
repository), so no agent can read the acceptance checks.

The install step of the agentic variant runs with an isolated `HOME` and XDG folders below the out directory
(`install-home/`). Your agentic settings and caches are copied in, so custom profiles still resolve. The install
cannot write global configs, such as an MCP config in `$HOME`. Agent runs keep your real `HOME`, so the host CLI
login works.

For each task, variant, host, and run, the bench copies the variant into a work directory, starts the agent CLI
headless with the task prompt, commits the result in the copy, and grades it:

- **Passed**: every acceptance command exits `0` and every diff check holds.
- **Gate accepted**: `agentic gate --ci --base <start commit>` accepts the committed result. Both variants use
  the same gate, so the gate is a neutral second grader (project checks, CHANGELOG rule, secret checks).
- **Stop gate**: the verdict of the gate hook during the agentic run (`n/a` in `plain`).
- **Tokens and cost**, when the host CLI reports them (Claude reports its cost; Codex and OpenCode use
  API-equivalent prices). Time per run.

## Usage

```bash
agentic bench --init                 # writes .agentic/bench/tasks.yml with 3 starter tasks
agentic bench --dry-run              # prints the plan and the number of agent runs; starts nothing
agentic bench                        # asks for confirmation, then runs
agentic bench --runs 3 --yes         # no question (scripts)
```

| Option | Meaning |
|---|---|
| `--project-dir <dir>` | Repository root. Default: the current directory. |
| `--tasks <file>` | Tasks file. Default: `.agentic/bench/tasks.yml`. |
| `--hosts <list>` | `claude` (default), `codex`, `opencode`, comma-separated. |
| `--runs <n>` | Runs per task, variant, and host: `1` to `5`. Default `1`. |
| `--out <dir>` | Output directory, outside any git repository. Default: `<temp>/agentic-user-bench/<repo>-<head>`. |
| `--timeout <s>` | Time cap per agent run. Default `480`. |
| `--agent-cmd <cmd>` | Run this shell command instead of a host CLI; the prompt comes on stdin. For tests and wrappers. |
| `--dry-run` | Print the plan only. Nothing is written. |
| `--yes` | Do not ask for confirmation. Without a terminal, a real run needs it. |
| `--init [--force]` | Write the starter tasks file (`--force` replaces it). With `--dry-run` it writes nothing. |

Exit codes: `0` done, `2` usage or setup error, other codes come from the harness.

Requirements: Linux or macOS, `git`, Python 3.11 or newer as `python3`, and the host CLI on `PATH`.

## Write tasks

The tasks file is YAML (a simple subset: mappings, lists, quoted strings, `|` and `>` blocks, `[a, b]`) or JSON.

```yaml
setup:                     # optional: runs once in each variant before the agents, for example `npm ci`
  - npm ci
tasks:
  - id: add-unit-test      # a-z, 0-9, '-', '_'; at most 40 characters
    prompt: |
      Find one small function without a unit test and add one. Run the tests before you finish.
    acceptance:            # shell commands in the result copy; every one must exit 0
      - npm test
    diff_contains: ['(?i)test']        # an added line must match each regular expression
    diff_excludes: ['console\.log']    # no added line may match
    changed: ['^src/']                 # a changed path must match each
    unchanged: ['^migrations/']        # no changed path may match
```

Each task needs a `prompt` and at least one acceptance command or diff check. Unknown keys are errors, so a typo
does not silently remove a check. Regular expressions use Python `re` syntax. The bench compiles them with
Python before the plan (also with `--dry-run`) and again before the first agent run, so a bad pattern never wastes
a paid run.

Good tasks are small (one agent session), have a deterministic check, and look like your real work. The three
starter tasks (add a unit test, fix a lint issue, a small feature with a CHANGELOG line) are generic: change their
commands to the ones your project uses.

## Cost warning

Every run is a real headless agent session on your account. It spends tokens or money. The number of runs is
`tasks x 2 variants x hosts x runs`; `--dry-run` prints it and the worst-case time. Start with `--runs 1` and the
starter tasks, then grow.

## Safety

- Your checkout is only read. The bench clones `HEAD` into the out directory (`git clone --no-hardlinks`); it does
  not create worktrees or branches in your repository. Uncommitted changes are not part of the bench.
- The clones have no remote, so no run can push. The bench never touches remotes.
- The out directory must be outside any git repository, so the agents do not read another project's guidance.
  It must not contain the project. A non-empty directory is accepted only when the bench made it: the bench writes
  the marker file `.agentic-bench-out` and removes folders only below a directory with that marker.
- Agent CLIs run headless as in the SDLC benchmark; the agentic variant keeps the gate hooks and guards.

## Read the results

The out directory holds `report.md`, `report.json`, `plan.json`, and per run `runs/<host>-<task>-<variant>-r<n>/`
with `result.json`, `trace.jsonl`, and `diff.patch`. A second call with the same `--out` skips completed runs.

The bench key in the report header names what the runs depend on: `HEAD`, the committed `.agentic.json`, the
agentic version, the install mode, `setup`, and the tasks file location. A run also depends on its task, the agent
command, and the time cap. When any of these changes, the variants are built again and the affected runs run again.

Harness errors (a host crash, a quota stop, untrusted Codex hooks, a grading error) are not in n. The report counts
them per variant. When the counts differ between the variants, the Difference section warns that the comparison
can be biased. A grading error keeps the run's tokens and cost and is not run again, because the agent run was
paid.

The report has a summary per host and variant (pass rate and gate acceptance with a 95% Wilson interval), the
difference "agentic minus plain" in percentage points, a table per task, and one row per run.

Be honest about n. Each variant has `tasks x runs` runs per host. Agents do not give the same result twice. With
fewer than about 10 runs per variant, the interval is wide and only a large difference is real. Overlapping
intervals mean "this sample shows no difference", not "there is no difference". More runs or more tasks narrow
the interval.

## Limits

- A small sample: at most 5 runs per task. It is a check on your code, not a statistic.
- The copy has only tracked files at `HEAD`: no `.env`, no installed dependencies (use `setup`), no submodule
  content, no Git LFS objects, and no git history.
- The plain variant removes agentic files that the committed manifest lists. Merged configs in other formats
  than JSON and TOML stay as they are.
- Claude runs with the SDLC benchmark's tool allowlist (`python`, `node`, `npm`, `pytest`, `ruff`, `make`, `git`,
  and a few more). An agent that needs another tool, such as `cargo` or `go`, can fail on permissions in both
  variants; wrap it in `make` targets or use `--agent-cmd`.
- Codex trusts hooks per path. The agentic Codex runs report `harness_error` until you trust the hooks in
  `<out>/work/codex-agentic` with `/hooks`; then run again with the same `--out`.
- The stub host (`--agent-cmd`) reports no tokens or cost.
- Windows is not supported.
