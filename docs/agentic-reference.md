---
covers:
  - Cargo.toml
  - package.json
  - Makefile
  - bin/**
  - install
  - src/**
  - extensions/*/agents/**
  - extensions/*/profiles/**
  - extensions/*/commands/**
  - extensions/*/model-tiers.json
  - extensions/codex/skills/**
  - extensions/codex/AGENTS.override.md
  - extensions/claude/CLAUDE.md
  - extensions/gemini/**
  - extensions/antigravity/**
  - extensions/copilot/**
  - scripts/render_coverage_scorecard.py
  - scripts/generate_how_to_use_agentic_gif.py
---

# agentic reference

Technical details moved from the README: layout, install options, platform matrix, JEV and run history. Start with the [README](../README.md) for the overview.

---


## What this is

agent-guides is a structured knowledge base for AI coding agents. Instead of writing long system prompts, you install
focused, composable guidance files that agents load on demand based on the task at hand.

Each **area** (e.g., `devops/kubernetes`) provides:

| File type           | Purpose                                   | When loaded                        |
|:--------------------|:------------------------------------------|:-----------------------------------|
| `AGENTS.md`         | Navigation index, load order, constraints | First — always                     |
| `rules/*.md`        | Hard constraints the agent must follow    | Always, for the active spec        |
| `skills/*/SKILL.md` | Technical capabilities and patterns       | On demand, matching "When to load" |
| `workflows/*.md`    | Step-by-step checklists, each with an `Example request:` line | On `/command` trigger |

`agentic` does not install `prompts/*.md` files. An upgrade removes prompt files that an older release installed
when they are unchanged; edited copies stay in place.

---

---

## Repository structure

```text
agent-guides/
├── areas/
│   ├── software/              # Application development
│   │   ├── general/           # Shared rules + develop-feature, debug-issue, new-project, refactor-module, code-review
│   │   ├── backend/           # Python/Go/Java services: API contracts, data access, security, testing
│   │   ├── frontend/          # Rules only: components, accessibility, performance
│   │   ├── data-engineering/  # Rules only: pipelines, schemas, governance, PII
│   │   ├── mlops/             # Rules only: reproducibility, governance, serving safety
│   │   ├── mobile/            # Rules only: offline, performance, store compliance
│   │   ├── qa/                # Rules only: test strategy, data, flakiness, gates
│   │   └── security/          # Secure coding, secrets, dependencies, compliance
│   └── devops/                # Platform and operations
│       ├── kubernetes/        # Workload standards, Helm, pod troubleshooting, upgrades
│       ├── ci-cd/             # GitLab CI first, GitHub Actions, supply chain, release pipeline
│       ├── infrastructure/    # Terraform, Ansible, state, drift, iac-change
│       ├── observability/     # Golden signals, alerting, retention, SLO alerts
│       ├── sre/               # On-call, SLO policy, incident-response
│       ├── networking/        # Rules only: ingress, segmentation, TLS
│       ├── devsecops/         # Scan gates, SBOM and signing, policy-as-code
│       └── database-ops/      # Access, backups, production migrations
├── extensions/
│   ├── opencode/              # OpenCode agent definitions, commands, skills
│   │   └── agents/            # SDLC agents + post-task specialists for .opencode/agents/
│   ├── claude/                # Claude Code configs
│   │   └── agents/            # SDLC agents + post-task specialists for .claude/agents/
│   ├── antigravity/           # Antigravity platform configs
│   ├── codex/                 # Codex custom agents and override configs
│   │   └── agents/            # SDLC agents + post-task specialists for .codex/agents/
│   ├── copilot/               # GitHub Copilot files for .github/ (instructions pointer, explorer agent)
│   └── gemini/                # Gemini-specific configs
│   │   └── agents/            # SDLC agents + post-task specialists for .gemini/agents/
├── areas/template/            # Authoring templates — start here for new content
├── docs/                      # Setup and usage guides
├── AGENTS.md                  # Root agent guidance (loaded into every project)
└── src/                       # Rust CLI installer (self-contained binary)
```

### README images

- `images/coverage_scorecard.png`: `python3 scripts/render_coverage_scorecard.py` after `make build`. It reads the
  `areas/` catalog, `reports/area-quality.json` (`make assess-areas`), the `scripts/check_artifacts.py` findings,
  the always-on budget (`scripts/context_budget.py --all-selections`), and `reports/bench-round6.json`, a copy of
  benchmark round 6 from [results.md](agentic-v2-lean/results.md). It renders with headless Chrome and Pillow;
  `--no-render` updates only `reports/coverage-scorecard.jsx`.
- `images/how_to_use_agentic.gif`: `scripts/generate_how_to_use_agentic_gif.py --work <dir outside the repo>`
  (needs `pyte` and Pillow in a venv, and headless Chrome). It drives the real `agentic tui` (lean profile per
  host, a demo company rule) and asks each host's main session one short question. It makes three paid host
  calls; `--reuse` renders saved answers again.

---

## Install details

### Requirements

`agentic` is a single self-contained binary — no runtime dependencies. The
knowledge base (areas, extensions) is embedded into the binary.

- required: nothing (the binary works standalone)
- optional: agent binaries such as `codex`, `opencode`, `claude`, `gemini` (for doctor smoke
  checks and actual agent work)

Build from source (Rust toolchain required):

```bash
make release-build && make install
```

### Quality gate in CI

`agentic gate --ci [--base <ref>]` runs the quality gate on the diff of a pull request or merge request: the
project checks, the CHANGELOG rule, secret checks, and optional docs coverage. It writes a JSON record and exits
`1` when the change is not accepted. The GitHub Action `sawrus/agent-guides/actions/gate` and the GitLab template
`ci/gitlab/agentic-gate.yml` run it. The install script takes `AGENTIC_VERSION=vX.Y.Z` to install one release.
See [quality gate in CI](gate-ci.md).

### Team report

`agentic report [<path>...]` reads gate records (CI artifacts and `last.json` files) and prints the acceptance rate,
the breakdown by reason, mode, host, and CI provider, and the newest not accepted records. It is read-only and uses
no network. See [team report](team-report.md).

### Bench on your repository

`agentic bench` runs a small A/B on your own repository: the same tasks on a clean copy of `HEAD` without agentic
(`plain`) and with your agentic install (`agentic`). It grades each result with your acceptance commands and diff
checks and with `agentic gate --ci`, and writes a Markdown and JSON report with pass rates and 95% intervals.
`--dry-run` prints the plan and the number of agent runs; a real run spends tokens. See
[bench on your repository](user-bench.md).

### Upgrade behavior


```bash
agentic upgrade
agentic upgrade --project-dir /path/to/project
agentic upgrade --force --dry-run
agentic upgrade --force
agentic upgrade --no-doctor
agentic upgrade --version v16.5.0
```

`upgrade` downloads the newest release binary from GitHub Releases and
atomically replaces the installed one, then synchronizes project instructions using
the new executable. Recognizable legacy artifacts are adopted; non-overlapping
local edits are merged. Conflicts are replaced after backup, and fully user-owned
instructions are preserved. `--force` rebuilds Agentic artifacts without prompts,
using manifest settings or `default + software.general` when settings are unavailable.
To find the latest release, `upgrade` reads the tag from the redirect of
`https://github.com/sawrus/agent-guides/releases/latest`. This page has no GitHub API rate limit. When the page
fails, `upgrade` asks the GitHub API (with `GITHUB_TOKEN` or `GH_TOKEN`, if set, only for github.com) and prints
a warning. No token is needed and none is built into the binary. The binary comes from the direct link `https://github.com/sawrus/agent-guides/releases/download/<tag>/<asset>`.
Before extraction, `upgrade` downloads `SHA256SUMS` of the same release from the same direct link and compares the
SHA-256 of the archive with the line for the asset. The check fails closed: when `SHA256SUMS` is missing, has no
line for the asset, or has a different hash, `upgrade` stops with an error and does not replace the binary. A
release without an asset for this platform is still skipped with a warning. The npm launcher (`bin/agentic.js`)
and the bootstrap script (`install`) check the archive against `SHA256SUMS` in the same way before extraction.
`upgrade --version vX.Y.Z` (or `X.Y.Z`, or `--version=vX.Y.Z`) installs that exact release instead of the
latest one. Use it to roll back to an older release. It skips the latest-release lookup and downloads the asset and
`SHA256SUMS` from `releases/download/<tag>/`, checks them as above, and then synchronizes the project with that
binary. The value must be digits in the form `X.Y.Z`; `agentic` rejects anything else before any network request.
It also rejects releases before `v1.2.0`: they have no `__sync-project` command, so they cannot synchronize the
project after the install. (`v0.7.0` and newer have `SHA256SUMS`, but `--version` does not support them.) When the tag equals the
installed version, `upgrade` prints `Already at vX.Y.Z`, keeps the binary, and still synchronizes the project.
When the tag is older, it prints that this is a downgrade. A missing release or asset is an error (an explicit
request never does nothing); the latest-release path still skips a missing asset with a warning. `--dry-run` prints
the download links. `--version` cannot be combined with `AGENTIC_SKIP_BINARY_UPGRADE=1`. Plain `agentic --version`
still prints the installed version.
`AGENTIC_SKIP_BINARY_UPGRADE=1` skips the GitHub release query and the binary replacement: `upgrade` only
refreshes the project (offline machines, CI, a pinned binary). `--no-doctor` (or `AGENTIC_DOCTOR=0`) skips the
doctor smoke checks after the synchronization, also in the new binary after a binary upgrade.

#### Verify a release binary

Every release has a `SHA256SUMS` file and signed build provenance (GitHub artifact attestations) for each archive.
To check a downloaded archive by hand:

```bash
gh attestation verify agentic-x86_64-unknown-linux-musl.tar.gz -R sawrus/agent-guides
curl -fsSLO https://github.com/sawrus/agent-guides/releases/download/<tag>/SHA256SUMS
sha256sum -c --ignore-missing SHA256SUMS   # macOS: shasum -a 256 -c --ignore-missing SHA256SUMS
```

The doctor finds integration errors in the smoke output. For Claude Code `stream-json` output it parses each
line: in the `init` line only a `failed` entry in `mcp_servers` counts, and in the `result` line only
`is_error: true` or an `error*` subtype counts. Other `system` metadata (tool, skill, plugin, and capability
names) is ignored. Output of other agents goes through text patterns.

At most once per interval (default 7 days) an agent session start reminds you of a newer release and offers
`agentic upgrade`; it never upgrades by itself. Set `update_check.interval_days` in
`~/.config/agentic/config.json` (`0` = off) or `AGENTIC_UPDATE_CHECK=0`. See [upgrade reminder](upgrade-reminder.md).

- **No `.agentic.json`.** When the project has Agentic files but no `.agentic.json`, `upgrade` stops with an
  error: the install settings are unknown. Run `agentic install --project-dir <dir> --agent-os ... --areas ...
  --specializations ...` (or `agentic tui`) with the intended settings. `--force` keeps the old behaviour and
  rebuilds with `default + software.general`.
- **Removed specializations.** `install` and `upgrade` replace a removed specialization with its successors and
  print a warning. The alias table is `SPEC_ALIASES` in `src/kb.rs`:

  | Removed | Installed instead |
  |---|---|
  | `software.full-stack` | `software.backend`, `software.frontend`, `software.general` |
  | `software.platform` | `devops.kubernetes`, `devops.infrastructure`, `devops.ci-cd` (adds the `devops` area) |

  An alias applies only when the knowledge base no longer has that specialization.
- **Unknown specializations.** A specialization that does not exist and has no alias stops `install` and
  `upgrade` with `unknown specialization(s): <ids>. Available: ...`. `upgrade --force` falls back to
  `default + software.general`.
- **Company rules.** `upgrade` replays `settings.company_rules`, fetches git sources again (or uses the cached
  copy offline), and removes company files that a source dropped and pack rules that became excluded
  ([company rules](company-rules.md)).
- **Root `AGENTS.md` mode.** `upgrade` replays `settings.agents_md` (see
  [Root AGENTS.md: generate or keep](#root-agentsmd-generate-or-keep)). In `keep` mode, `upgrade` and
  `upgrade --force` never change, move, or delete root `AGENTS.md`.
Unrelated project files and global configuration are preserved. Backups live in
`.agentic-backups/` and may contain credentials; exclude them from source control.
See [smart upgrade behavior](agentic-upgrade/README.md) for details.

---

## SDLC agent team: details

The same 7-agent SDLC team works across **Claude Code**, **OpenCode**, **Codex**, and any tool that supports agent or
subagent files. Agentic also ships post-task review specialists for instruction quality and docs/memory hygiene, automatic for hooked workflows and optional elsewhere.

| Agent             | Role                                           | Invoke when                                   |
|:------------------|:-----------------------------------------------|:----------------------------------------------|
| `product-owner`   | Scope, acceptance criteria, SDLC orchestration | Start of any feature; final acceptance        |
| `pm`              | Planning, milestones, risk register            | Scope is defined, execution needs tracking    |
| `team-lead`       | Architecture, code review, quality gates       | Planning and pre-release sign-off             |
| `developer`       | Implementation, tests, delivery                | Implementation plan is approved               |
| `qa`              | Verification, defect classification, go/no-go  | Developer hands off an increment              |
| `analyst`         | Requirements, scenarios, API/data contracts, UX states | Planning; requirement and contract review |
| `devops-engineer` | CI/CD, IaC, platform reliability               | Anything touching infra, pipelines, or deploy |

Each agent has an `Identity`, `Communication Style`, `Success Metrics`, and explicit `Boundaries` (OpenCode agents also
carry a one-line `vibe`), so roles never overlap and handoffs are always documented. In Claude Code the
`product-owner` runs as the main session because subagents cannot start other subagents.

Post-task specialists run outside the mandatory SDLC role matrix. The six delivery workflows listed in the [Review Pipeline](review-pipeline.md) invoke both automatically after successful top-level delivery:

| Agent                  | Role                                             | Invoke when                                      |
|:-----------------------|:-------------------------------------------------|:-------------------------------------------------|
| `instruction-reviewer` | Post-task instruction effectiveness review       | Successful delivery workflow with a review hook |
| `memory-curator`       | Post-task docs and memory hygiene recommendations         | Successful delivery workflow with a review hook      |

See [Review Pipeline](review-pipeline.md) for the guidance-mode pipeline and `.reviews/<task-id>/` output
convention. The installed [REVIEW_PIPELINE.md](../REVIEW_PIPELINE.md) is loaded only at review time. Reports are compact, evidence-backed, and advisory; no instructions, docs, or memory are changed automatically.

| Platform    | Agent path                      | Format                         | Guide                                                                                           |
|:------------|:--------------------------------|:-------------------------------|:------------------------------------------------------------------------------------------------|
| Claude Code | `project/.claude/agents/*.md`   | Markdown with YAML frontmatter | [Claude Code subagents](https://docs.claude.com/en/docs/claude-code/sub-agents) · [setup](claude-code/README.md) |
| OpenCode    | `project/.opencode/agents/*.md` | Markdown with frontmatter      | [OpenCode agents](https://opencode.ai/docs/agents/) · [repo setup note](opencode_setup.md) |
| Codex       | `project/.codex/agents/*.toml`  | TOML custom agents             | [Codex subagents](https://developers.openai.com/codex/subagents)                                |
| Gemini      | `project/.gemini/agents/*.md`   | Markdown with YAML frontmatter | [Gemini subagents](https://geminicli.com/docs/core/subagents)                                   |
| GitHub Copilot | `project/.github/agents/*.agent.md` | Markdown with YAML frontmatter; `explorer` only | [Copilot custom agents](https://docs.github.com/en/copilot/reference/custom-agents-configuration) |

---

## JEV: native decision hooks

[JEV](jev-integration/README.md) is an optional, paid decision service (TypeSafe AI) that runs inside each
host's native hooks. It does not add an MCP server or a workflow runner.

- **Workflow selection.** On the first prompt it picks one of the installed `.agent/workflows/*.md` (options use each
  workflow's `selection.use-when`), or `native` / `clarify`, and tells the host to execute the workflow as the declared
  initiator. A role-neutral workflow (no `roles`, no `execution.initiator`) runs in the main session; with `team`,
  each step goes to the installed role agent that fits it, one subagent per step at most.
- **Model routing.** Before a subagent starts, it picks the cheapest sufficient tier (`fast` / `balanced` /
  `frontier`). The hook maps the tier to a model: Claude `haiku`/`sonnet`/`opus`, Codex
  `extensions/codex/model-tiers.json`, OpenCode by catalog price, or by the shipped tier map
  `extensions/opencode/model-tiers.json` when the catalog has no usable prices. Without a confident answer the role
  default applies; on OpenCode it falls back to the role's tier model, so a default install also routes. Explicit
  pins are preserved.
- **Permission decisions.** allow / deny / ask from path and command metadata (never file content), with automatic
  approval limited to bounded project paths.
- **Review packet.** A task-scoped `.agentic/jev/review-*.json` packet goes to `instruction-reviewer`.
- **Safety and audit.** Errors, timeouts (8 s) and confidence below the per-question threshold
  (`settings.jev.thresholds`, default 0.9) keep the native behavior. Cleansed audit records with `decision`,
  `outcome` and `model_source` are kept 30 days in `.agentic/jev/`.

```sh
agentic install --project-dir <dir> --agent-os claude,codex,opencode --areas software \
  --specializations software.backend,software.general --enable-jev   # TYPESAFE_API_KEY or JEV_API_KEY in env/.env
make blackbox-claude   # paid real-CLI check; also blackbox-codex, blackbox-opencode, blackbox (all)
```

---

## Feature support by platform

✅ supported **and verified in a real CLI blackbox run** · ☑️ supported, covered by offline tests only · ➖ not supported

| Feature | OpenCode | Codex | Claude Code | GitHub Copilot | Gemini | Cursor · Kilocode · Antigravity |
|:--|:-:|:-:|:-:|:-:|:-:|:-:|
| SDLC role subagents (9 roles incl. `analyst`, reviewers) | ✅ | ✅ | ✅ | ➖ (`explorer` only) | ☑️ | ➖ |
| Rules (auto-loaded) | ☑️ | ☑️ ¹ | ✅ | ☑️ | ☑️ ¹ | ☑️ |
| Skills | ☑️ | ☑️ ¹ | ✅ | ☑️ | ☑️ ¹ | ☑️ |
| Workflows as commands | ✅ | ✅ ¹ | ✅ | ☑️ ¹ | ☑️ ¹ | ☑️ ¹ |
| MCP servers (Context7, Playwright, …) | ☑️ | ☑️ | ☑️ | ☑️ | ☑️ | ☑️ (Cursor, Kilocode) |
| Memory guidance (`MEMORY.md`) | ☑️ | ☑️ | ✅ | ☑️ | ☑️ | ☑️ |
| Post-task review (`instruction-reviewer` + `memory-curator`) | ✅ | ✅ | ✅ | ➖ | ☑️ | ➖ |
| Model profiles per role | ☑️ (openai, githubcopilot, user) | ☑️ (TOML defaults) | ☑️ (`anthropic`) | ➖ | ➖ | ➖ |
| Telegram: task finished | ✅ (plugin) ² | ✅ (hooks) | ✅ (hooks) | ➖ | ➖ | ➖ |
| Telegram: waiting for input | ✅ (plugin) ² | ☑️ (hooks) ² | ☑️ (hooks) ² | ➖ | ➖ | ➖ |
| **JEV** · workflow selection | ✅ | ✅ | ✅ | ➖ | ➖ | ➖ |
| **JEV** · subagent model routing | ✅ | ✅ | ✅ | ➖ | ➖ | ➖ |
| **JEV** · permission decisions | ☑️ | ☑️ | ☑️ | ➖ | ➖ | ➖ |
| **JEV** · reviewer evidence packet | ☑️ | ✅ | ✅ | ➖ | ➖ | ➖ |
| Real-CLI blackbox target | `make blackbox-opencode` | `make blackbox-codex` | `make blackbox-claude` | ➖ | ➖ | ➖ |

¹ Through the shared `.agent/` directory that `AGENTS.md` tells the agent to read, not a native discovery path.
² Real CLI, real Telegram bot, outside the blackbox target (2026-10-16). OpenCode V2 delivered both events;
the Claude/Codex waiting messages were sent through the same script with recorded hook payloads.

Real runs:

- **Claude Code 2.1.301, Agentic 1.4.0, 2026-10-16:** all ten checks passed (`.agentic-blackbox/20261016-165654`).
  JEV permission evaluations fell back below confidence 0.9 in that run.
- **Claude Code 2.1.302, Agentic 1.4.0, 2026-10-17, `opus` session:** all ten checks passed (`.agentic-blackbox/20261017-232709`)
  after the hand-back and profile-fallback fixes. JEV routed exploration to `haiku`; the other spawns fell back to
  the Claude profile role models (`developer`/`qa` → `sonnet`, `team-lead` → `opus`, reviewers → `haiku`) instead of
  inheriting `opus`. See [verification](jev-integration/verification.md).
- **OpenCode 2.0.29 (`openai/gpt-6-luna`), Agentic 1.4.0, 2026-10-16** (`.agentic-blackbox/20261016-233233`): JEV
  selected the workflow, and the agent ran PO → `pm` → `team-lead` → `developer` → `qa` → `instruction-reviewer` +
  `memory-curator` with the new role names. An independent probe verified the calculator. JEV answered `no_decision`
  for all ten spawns, so subagent model routing was not re-confirmed (it was in the 1.3.0 run).
- **Codex 0.163.0, Agentic 1.4.0, 2026-10-17** (`.agentic-blackbox/20261016-232317`): all six checks passed. JEV selected
  the workflow and applied `gpt-6-luna` to 8 of 9 spawns (PO, `pm`, `team-lead`, `developer`, `qa`, both reviewers);
  the calculator was verified independently, and the Telegram `Stop` hook delivered. The run used
  `BLACKBOX_CODEX_SANDBOX=danger-full-access`, because this host (`kernel.apparmor_restrict_unprivileged_userns=1`)
  blocks the bubblewrap `workspace-write` sandbox.
- **Codex 0.161.0 and OpenCode V2, Agentic 1.3.0, 2026-10-14:** model routing and calculator checks passed.

Details: [JEV verification](jev-integration/verification.md).

---

## What gets installed where

`agentic` installs shared guidance into `.agent/` and selected IDE files into directories like `.claude/`,
`.opencode/`, and `.codex/`. Generated runtime guidance goes to `AGENTS.md`; OpenCode also gets `.opencode/AGENTS.md`.
With `--agents-md keep`, root `AGENTS.md` belongs to the project and the generated guidance goes to other files
(see [below](#root-agentsmd-generate-or-keep)).

```text
project/.agent/
├── rules/       ← constraints active for every task in this project
├── company/     ← company rules (only with settings.company_rules)
├── skill-packs/ ← <id>/LICENSE of each skill pack (only with settings.skill_packs)
├── skills/      ← capabilities loaded on demand (pack, company, and skill pack skills)
└── workflows/   ← processes triggered by slash commands

project/.claude/                 ← with --agent-os claude
├── CLAUDE.md    ← @AGENTS.md / @MEMORY.md imports
├── agents/      ← 9 role subagents (tools + model per profile)
├── rules/       ← auto-loaded rules; company-<area>-<name>.md copies of company rules
├── skills/      ← native skills
├── commands/    ← one /<workflow> wrapper per .agent/workflows/*.md
└── settings.json← agent: product-owner, MCP approvals, JEV/Telegram hooks (ownership-tracked)
```

---

### GitHub Copilot

`--agent-os copilot` writes these files. Status: configs only; no real Copilot run is recorded.

| File | Copilot feature | Source |
|:--|:--|:--|
| `AGENTS.md` (root) | Agent instructions: cloud agent, code review, Copilot CLI, VS Code chat | generated |
| `.github/copilot-instructions.md` | Repository instructions for every surface; points to `AGENTS.md` | `extensions/copilot/` |
| `.github/instructions/<rule>.instructions.md` | Path-specific instructions; `applyTo` is the rule's `paths:` joined with commas | pack rules |
| `.agents/skills/<name>/SKILL.md` | Agent skills (shared with Codex) | pack, company, and skill pack skills |
| `.github/agents/explorer.agent.md` | Custom agent `explorer` (`tools: ['read', 'search']`, `user-invocable: false`) | `extensions/copilot/` |
| `.github/hooks/agentic-gate.json` | `agentStop` hook that runs the Stop gate | generated |
| `.mcp.json` | MCP servers (`mcpServers`; shared with Claude Code) | generated |

- Rules with `trigger: manual` stay in `.agent/rules/`; Copilot reads them on demand, as on other hosts.
- Workflows stay in `.agent/workflows/`. agentic writes no `.github/prompts/*.prompt.md`: VS Code runs prompt files
  only in its deprecated Local harness and recommends skills instead.
- A `team` profile installs no role agents for Copilot: Copilot has only the `explorer` helper.
- Before the first install, an existing `.github/copilot-instructions.md` or other Copilot file without the agentic
  marker belongs to the project: agentic keeps it and prints a warning. Later runs follow the manifest rules.
- The cloud agent and code review read the files from the repository, so commit them. The cloud agent takes MCP
  servers from the repository settings on GitHub.com, not from `.mcp.json`.
- `--agents-md keep`: the pointer in `.github/copilot-instructions.md` names `.agent/AGENTS.md`.
- Copilot reads `.github/` files only at the repository root. Install with `--project-dir` set to the repository
  root; an install into a subdirectory of a repository is not seen by Copilot.
- `paths:` in a block list, an inline list, or one scalar becomes `applyTo`. Copilot splits `applyTo` at commas, so a
  brace glob such as `**/*.{ts,tsx}` becomes `**/*.ts,**/*.tsx`. A glob that still cannot be written (an unbalanced
  brace, a quote) makes the rule apply to every file (`**`), and the install prints a warning.
- Claude Code and Copilot together: VS Code Copilot also runs the hooks in `.claude/settings.json`
  ([VS Code hooks](https://code.visualstudio.com/docs/copilot/customization/hooks)), so one stop can call the gate
  twice. The gate runs one stop at a time per project (`.agentic/gate/stop.lock`). A second stop within 10 seconds of
  the last one, on the same tree, gets the same answer without new checks and without a new count. Only one stop
  is reused in a row, so `max_blocks` still ends a loop. A lock of a killed stop (its owner PID is gone) does not
  delay the next stop, and a stop never waits more than 300 s for a live owner. The Claude hook command uses `${CLAUDE_PROJECT_DIR:-.}`: when
  Copilot does not set the variable, the hook runs from its own directory, the repository root. The Claude guard and
  start hooks may also run in VS Code Copilot; no real run checked their output there.

Sources (checked 2026-12-03):
[repository instructions](https://docs.github.com/en/copilot/how-tos/configure-custom-instructions/add-repository-instructions),
[support matrix](https://docs.github.com/en/copilot/reference/custom-instructions-support),
[agent skills](https://docs.github.com/en/copilot/concepts/agents/about-agent-skills),
[custom agents](https://docs.github.com/en/copilot/reference/custom-agents-configuration),
[hooks](https://docs.github.com/en/copilot/reference/hooks-configuration),
[Copilot CLI MCP](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-mcp-servers),
[VS Code MCP configuration](https://code.visualstudio.com/docs/agents/reference/mcp-configuration),
[VS Code prompt files](https://code.visualstudio.com/docs/copilot/customization/prompt-files).

### Company rules in the manifest

`settings.company_rules` is optional; without it the feature is off.

| Field | Meaning |
|---|---|
| `sources[]` | `{"path": "<dir>"}` or `{"git": "<url>", "ref": "<ref>", "subdir": "<dir>"}`, in order; the first source wins on equal paths. |
| `exclude[]` | Pack rule ids `<area>/<spec>/<rule>` that install skips; `replaces:` in a company rule adds to it. |

A source may also hold `skills/<name>/**` and `workflows/<id>.md`. Install places them on every selected host
next to the pack skills and workflows; a company one replaces the pack one with the same name, and `AGENTS.md` lists
them.

Company files in `managed_files` have `marker: company` and `source: company:<source-id>/<relpath>` (skills and
workflows: `company:<source-id>/skills/<relpath>` and `company:<source-id>/workflows/<relpath>`). Install flags:
`--company-rules-path <dir>`, `--company-rules-git <url>[#ref][:subdir]`, `--company-rules-exclude <id>`. See
[company rules](company-rules.md).

### Skill packs in the manifest

`settings.skill_packs` is optional; without it the feature is off. Each entry has `id`, `git` (with `ref`) or
`path`, `skills_root` (default `skills`), `select`, `exclude`, and, for a git pack, the locked `commit`.

Install writes every skill (any directory with `SKILL.md` below `skills_root`, flattened to `<name>/`) into the
skills directory of each selected host and `.agent/skills/`, and the pack license to
`.agent/skill-packs/<id>/LICENSE`. Files in `managed_files` have `marker: skill-pack` and
`source: skill-pack:<id>/<name>/<path>`. A skill name that clashes with a pack, company, or other skill pack skill
is an error. Install flag: `--skill-pack <url>[#ref][:skills_root]|<dir>`. Commands: `agentic skills
add|list|remove|update`. See [skill packs](skill-packs.md).

### Root AGENTS.md: generate or keep

`agentic install --agents-md <generate|keep>` selects who owns root `AGENTS.md`. `--agents-md=keep` also works.

| Mode | Root `AGENTS.md` | Generated guidance |
|---|---|---|
| `generate` (default) | agentic writes it and tracks it in `managed_files`. | `AGENTS.md`; `.opencode/AGENTS.md` for OpenCode. |
| `keep` | The project owns it. agentic never writes, overwrites, moves, or deletes it. If it is missing, agentic does not create it and prints a note. | `.agent/AGENTS.md` (always) and `AGENTS.override.md` at the project root for Codex. OpenCode gets `.agent/AGENTS.md` from the plugin `.opencode/plugins/agentic-agents-md.ts`; `.opencode/AGENTS.md` is not written. |

In `keep` mode each generated file holds the text of root `AGENTS.md`, a `---` separator, and then the usual
generated content: header, company rules lines, shared guidance, and specialization sections. Both files carry
the agentic marker and a `managed_files` entry, so `upgrade` updates them and removes them when they become
obsolete. A changed root `AGENTS.md` reaches the generated files on the next `install` or `upgrade`.

How each host reads the guidance in `keep` mode:

- **Claude Code.** The installed `.claude/CLAUDE.md` imports `@../.agent/AGENTS.md` instead of `@../AGENTS.md`.
- **Codex.** In each directory Codex checks `AGENTS.override.md` before `AGENTS.md` and includes at most one file
  per directory, so the root `AGENTS.override.md` replaces root `AGENTS.md` for Codex. Source:
  [Codex: AGENTS.md](https://learn.chatgpt.com/docs/agent-configuration/agents-md) (checked
  2026-10-28). The `team` profile file `.codex/AGENTS.override.md` is a different file and does not change.
- **OpenCode.** OpenCode 2.0.x loads only the global and the project `AGENTS.md` (from the current directory up
  to the project root). In a local check (OpenCode 2.0.29, 2026-10-28) it ignored `instructions` from every config
  source and did not read `.opencode/AGENTS.md`, although the [rules page](https://opencode.ai/docs/rules/)
  documents `instructions`. So in `keep` mode agentic installs the plugin `.opencode/plugins/agentic-agents-md.ts`
  and does not write `.opencode/AGENTS.md`. The plugin uses the session `context` hook, the same hook that the
  gate plugin uses: it adds the text of `.agent/AGENTS.md` (without the agentic metadata block) as one system part
  to every request. It reads the file again when the file changes. The plugin is a managed file: `generate` mode
  does not install it and removes an unchanged copy. Root `AGENTS.md` also reaches OpenCode natively, so the
  short root text is in context twice. The check above with a code word in `.agent/AGENTS.md` returned the code
  word with the plugin installed.
- **GitHub Copilot.** It reads root `AGENTS.md` (the project text); `.github/copilot-instructions.md` tells it to
  read `.agent/AGENTS.md`.
- **Other hosts** (`default`, Cursor, Kilo Code) read root `AGENTS.md` only.

`.agentic.json` stores `settings.agents_md: "keep"`; `generate` writes no key. `install` without `--agents-md`,
the TUI, and `upgrade` use the saved mode. The TUI does not ask for the mode.

Switching modes:

- **`generate` → `keep`.** The generated root `AGENTS.md` stays in place, and the manifest stops tracking it. The
  file now belongs to the project. While it still carries the agentic marker, agentic does not copy its text into
  the generated files and prints a warning: replace it with the short project `AGENTS.md`.
- **`keep` → `generate`.** agentic removes `.agent/AGENTS.md` and the root `AGENTS.override.md` that it generated,
  if they are unchanged; otherwise it keeps them and prints a warning. The same applies to the OpenCode plugin
  `.opencode/plugins/agentic-agents-md.ts`. A root `AGENTS.md` that the project owns
  is not overwritten (`Skipping unmanaged target on rerun`); delete or move it to get the generated file again.

After a `keep` install, agentic prints the generated paths that the project usually adds to `.gitignore`:
`.agent/*` (except files the project commits, such as `.agent/company`), `.agents/`, `.claude/` (except
`rules/company-*` with company rules), `.codex/`, `.opencode/`, `AGENTS.override.md`, `.agentic.json`,
`MEMORY.md`, `REVIEW_PIPELINE.md`, `CLAUDE.md`. See
[committing only a short AGENTS.md](company-rules.md#commit-only-a-short-agentsmd).

---

## Agent IDE options (interactive install)

### MCP

- `opencode-docs` (safe): adds OpenCode documentation through a local MCP server.
- `playwright` (sensitive): adds browser automation through Playwright MCP.
- `kubernetes` (dangerous): adds Kubernetes cluster access through Kubernetes MCP.
- `youtube-transcript` (safe): adds YouTube transcript lookup through a local MCP server.
- `docker-mcp` (dangerous): adds Docker MCP Gateway as the generated `docker` MCP server.
- `context7` (safe): adds a remote MCP server for up-to-date framework, library, SDK, and API documentation.
- `anydb` (dangerous): adds database access through AnyDB MCP.

### Telegram notifications (OpenCode, Claude Code, Codex)

- Every host sends through the shared `.agent/notify/telegram.py`: OpenCode through its V2 plugin, Claude Code and
  Codex through native hooks. Messages arrive when the agent finishes and when it waits for input (permission or
  question).
- Agent Markdown is rendered as Telegram formatting: bold, code, links, lists, tables as monospace blocks. Long answers
  arrive as a `.md` attachment with a preview.
- The header names the agent and the model (`🤖 product-owner · claude-opus-5-5`). Only the coordinator's final turn,
  with no background work left, says `✅ Задача завершена`; other turns say `💬 Промежуточный ответ`.
- Enable with `--enable-telegram` or the interactive prompt; credentials stay in `~/.config/agentic/config.json`.
  See [Telegram notifications](notifications/README.md).

### OpenCode Plugins

- `Agent Model Mapping`: maps `.opencode/agents/*.md` roles to main and fallback OpenCode models during interactive
  `agentic install`/`agentic tui`. Stored internally as `agent-model-mapper`; OpenCode startup never prompts or writes
  project files.

### Role profiles (all hosts)

A profile has two axes: the role set and an optional model profile. Each host has its own store:

```text
~/.config/agentic/<host>/profiles/<id>/profile.json     # host = claude | codex | opencode
{"name": "my", "base": "team", "agents": ["developer", "qa"], "models": "anthropic"}
```

- `base` (`lean` or `team`) drives host behavior: Codex memories and `AGENTS.override.md`, the Claude main agent
  (`product-owner`, only when the profile lists it), and the Claude workflow command wording.
- `agents` is a subset of `explorer`, `reviewer` and the 9 team roles. Only these agent files are installed; the
  OpenCode config declares only these roles. Unknown names, bases, or ids fail the install before any write.
- `models` names a model profile: `anthropic`/`none` for Claude Code, an OpenCode model profile id for OpenCode.
  Codex has no model profiles and ignores it with a warning. `null` keeps the current model profile.
- `lean/` and `team/` are seeded the first time `agentic profile` or the TUI runs. Existing files are not
  overwritten; an edited `lean/profile.json` is used instead of the built-in definition. One exception: an
  unedited `lean` seed of an older release (`"agents": ["explorer", "reviewer"]`, `"models": null`) follows the
  built-in `lean` (`explorer` only) and is rewritten on the next seed. To keep the reviewer, use a custom profile.
- A directory with only `opencode.json` stays an OpenCode model profile and is not listed as a role profile.
- `.agentic.json` stores `settings.profile_ids` (host → id) and `settings.profile`, the base for JEV: `team` only
  when every selected host has a `team` base. `settings.profile_defs` keeps a copy of each custom profile, so a
  sync or upgrade without the user file (for example on a teammate's machine) installs the same roles.
- Install: `--profile <id>` for every host, or `--profile claude=team,codex=lean` per host. The TUI asks once per
  selected host, after the Agent OS step.
- CLI: `agentic profile list|show <id>|use <id> [--project DIR]|create <id> --from lean|team`, each with an optional
  `--host`. `use` reinstalls through the upgrade path: it removes unmodified role files of the old profile, keeps
  edited ones, and saves the new choice. Restart the agent session afterward.
- Host commands: `/profile <id>` in Claude Code (`.claude/commands/profile.md`) and OpenCode
  (`.opencode/commands/profile.md`); the Codex skill `.agents/skills/agentic-profile/`, or `! agentic profile use team`
  in the Codex prompt.

### OpenCode Model Profiles

- `models: OpenAI (openai) · role→model`: applies the bundled OpenAI model mapping from
  `extensions/opencode/profiles/openai/`.
- `models: GitHub Copilot (githubcopilot) · role→model`: applies the bundled GitHub Copilot model mapping from
  `extensions/opencode/profiles/githubcopilot/`.
- User profiles: place `opencode.json` files under `$HOME/.config/agentic/opencode/profiles/<profile-id>/`. For
  example, `$HOME/.config/agentic/opencode/profiles/DT/opencode.json` appears in the optional OpenCode plugin menu as
  `models: DT · role→model`.
- `none`: applies no model profile and does not copy the baseline `extensions/opencode/opencode.json` just for profile
  selection. OpenCode MCPs, Telegram notifications, and model mapping may still create or update `.opencode/opencode.json`
  when those options are selected.

### Claude Code Model Profiles

- The interactive menu labels read `models: Anthropic (anthropic) · role→model alias (opus, sonnet, haiku)` and
  `models: none · every agent inherits the session model`.
- `anthropic` (default): `opus` for product-owner and team-lead, `sonnet` for developer, qa, devops-engineer and
  analyst, `haiku` for pm and both reviewers. Written as `model:` in `.claude/agents/*.md`.
- `none` (`--claude-profile none`): every role inherits the session model.
- With JEV enabled, models stay open so JEV hooks route each Agent call to an alias.
