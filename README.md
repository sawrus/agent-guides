# agentic — a quality gate and guardrails for teams that use several coding agents

> One definition of "done" for Claude Code, Codex and OpenCode. A gate runs your checks and records acceptance. Guardrails block risky commands. One shared rule set, with your company rules on top.

![Codex · real runs](https://img.shields.io/badge/Codex-real%20runs%20✓-2ea44f?logo=openai&logoColor=white)
![Claude Code · real runs](https://img.shields.io/badge/Claude%20Code-real%20runs%20✓-2ea44f?logo=anthropic&logoColor=white)
![OpenCode · real runs](https://img.shields.io/badge/OpenCode-real%20runs%20✓-2ea44f)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue)](LICENSE)

[Website](https://sawrus.github.io/agent-guides/) ·
[Releases](https://github.com/sawrus/agent-guides/releases) ·
[npm](https://www.npmjs.com/package/@jetrabbits/agentic) ·
[Usage guide](docs/agentic-usage.md) ·
[Reference](docs/agentic-reference.md)

## Why a team lead needs it

Your team uses several coding agents. Each agent has its own prompts and its own idea of "done". One runs the
tests, another skips them. One asks before it touches production, another does not.

- **One "done" for every agent.** When an agent stops, the gate runs `make test` and `make lint` (or your own
  commands), asks for a CHANGELOG line, and records the result in `.agentic/gate/last.json`.
  [Details](docs/agentic-v2-lean/README.md#quality-gate). Run the same gate on every pull or merge request with the
  GitHub Action or the GitLab CI template: [gate in CI](docs/gate-ci.md). See the acceptance rate of a team with
  `agentic report`: [team report](docs/team-report.md).
- **Guardrails.** The gate asks before `kubectl`, `helm` or `oc` on a `prod` context. It blocks write SQL on a
  non-local database, access to `.env*` files and private keys, `git push --force`, and recursive deletes outside
  the project. [Details](docs/agentic-v2-lean/README.md#quality-gate).
- **One shared rule set.** 64 rules for 16 specializations (8 software, 8 DevOps), installed in the native format
  of each agent. Put your internal standards on top with [company rules](docs/company-rules.md). A company rule
  wins over a pack rule on the same topic.

## Quick start

Claude Code only, gate and guardrails only: `/plugin marketplace add sawrus/agent-guides` ([details](docs/claude-code/plugin.md)).

```bash
npx @jetrabbits/agentic@latest          # interactive installer
```

Or non-interactive, for all three verified agents:

```bash
npx @jetrabbits/agentic@latest install --project-dir . \
  --agent-os codex,claude,opencode --areas software \
  --specializations software.backend,software.general
```

Keep it current with `agentic upgrade`. It keeps your own edits. Other install ways (curl, release binary, build
from source): [usage guide](docs/agentic-usage.md#requirements).

![agentic in action](images/how_to_use_agentic.gif)

A real `agentic tui` session, recorded key by key: three agents, the lean profile, company rules, one request.

## Runs on the agents you already use

| | Agent | Status | Evidence |
|:-:|:--|:--|:--|
| ✅ | **Codex** | Real runs | codex-cli 0.164 · benchmark round 6, 2026-10-27 |
| ✅ | **Claude Code** | Real runs | `sonnet` · benchmark round 6, 2026-10-27 |
| ✅ | **OpenCode** | Real runs | 2.0.29 · benchmark round 4, 2026-10-24 |
| ☑️ | **Antigravity** | Configs ship | Agents, rules and workflows are installed; no recorded run yet |
| ☑️ | **Gemini** | Configs ship | Agents and workflows are installed; no recorded run yet |
| ☑️ | **Cursor · Kilocode** | Configs ship | Rules and MCP settings are installed; no recorded run yet |
| ☑️ | **GitHub Copilot** | Configs only | Instructions, path rules, skills, `explorer` agent, gate hook and MCP are installed; no recorded run yet |

"Real runs" means that the agent's own CLI ran the installed instructions and a separate grader checked the
result. Details per feature: [platform matrix](docs/agentic-reference.md#feature-support-by-platform).

## Honest numbers

Devops task T11 (Kubernetes rules), Claude Code with `sonnet`, round 6 (2026-10-27): the plain agent passed
**0/3** runs. The lean install passed **3/3**. Each cell is only 3 runs, so treat it as a strong signal and not as
a statistic. The rules carry the result: every plain run missed the Kubernetes security items.

Other results, including what did not help (helper agents and JEV routing gave no measured quality gain):
[round 6 results](docs/agentic-v2-lean/results.md#round-6-rules-h0-h4-h-clean-h-clean-devops-2026-10-27) ·
[comparison](docs/agentic-v2-lean/comparison.md).

Measure it on your repo: `agentic bench` ([how](docs/user-bench.md)).

## Options

Everything below is optional. Install defaults are in the [reference](docs/agentic-reference.md).

- **Skill packs.** Install ready-made skills from other repositories, or the presets `pocock`, `superpowers` and
  `anthropic`: [skill packs](docs/skill-packs.md).
- **Role team.** `--profile team` installs `product-owner`, `developer`, `qa` and more:
  [role profiles](docs/agentic-reference.md#role-profiles-all-hosts).
- **JEV.** Workflow suggestions and model routing through hooks: [JEV](docs/jev-integration/README.md).
- **MCP.** Context7 and Playwright servers: [MCP](docs/mcp/README.md).
- **Telegram.** Notifications when an agent stops or needs you: [notifications](docs/notifications/README.md).
- **Plain answers.** Agents write user-facing text in a style based on ASD-STE100:
  [response language](AGENTS.md#response-language).
- **Smart upgrade.** `agentic upgrade` refreshes the pack and keeps your edits:
  [smart upgrade](docs/agentic-upgrade/README.md).

## Learn more

- [Usage guide](docs/agentic-usage.md) and [installed CLI lifecycle](docs/agentic-lifecycle.md)
- [Reference: layout, platform matrix, install options](docs/agentic-reference.md)
- [Docs site: rules, skills and workflows per specialization](https://sawrus.github.io/agent-guides/)
- [Artifact standard](docs/artifact-standard.md) (`make check-artifacts`) ·
  [Review regulation](docs/regulation.md) (`make check-docs-coverage BASE=<ref>`) ·
  [Review pipeline](docs/review-pipeline.md) · [Claude Code integration](docs/claude-code/README.md)

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for authoring standards, templates and the pull request process.

## License

MIT. See [LICENSE](LICENSE).
