# Changelog

## v17.6.0

- `agentic bench`: a small A/B of the agentic install on your own repository. It runs your tasks on a clean copy
  of `HEAD` without agentic files (`plain`) and with the project's agentic install (`agentic`), grades each result
  with your acceptance commands, diff checks and `agentic gate --ci`, and writes `report.md` and `report.json`
  with pass rates, gate acceptance, 95% intervals, tokens and cost. `--init` writes three starter tasks,
  `--dry-run` prints the plan and the number of agent runs, a real run asks for confirmation unless `--yes`.
  Runs work in clones without a remote; the user's checkout is only read. The command reuses the SDLC benchmark
  harness (`scripts/bench_sdlc.py`), which the binary now embeds. See `docs/user-bench.md`.
- `agentic bench` safety and fairness: the plain variant removes only paths inside the copy (never a global
  config from the manifest) and keeps the user's content of merged configs minus agentic's keys and hooks; the
  install step runs with an isolated `HOME`; both variants read `.agentic.json` from `HEAD` (an uncommitted one is
  refused) and get a fresh one-commit history; the tasks file is in neither copy. Patterns are checked with Python
  `re` before any run; a grading failure keeps the paid run's record; harness errors are counted per variant. The
  out directory needs the bench marker before anything in it is removed. The resume key covers the manifest,
  agentic version, install, setup, and caps. `--init --dry-run` writes nothing.
- Docs coverage treats a version-only change of the Claude Code plugin manifest as a release bump.

## v17.5.0

- New Claude Code plugin `agentic-gate`. A Claude Code user gets the quality gate and guardrails (Stop gate,
  PreToolUse guard, SessionStart notice) with no CLI install: `/plugin marketplace add sawrus/agent-guides`, then
  `/plugin install agentic-gate@agentic`. The plugin has no rules or skills. It adds `/agentic-gate:status`.
  When a project has both the plugin and `agentic install`, the gate runs its checks once (a test covers it).
  `plugins/agentic-gate/hooks/gate.py` is a copy of the gate runtime: `make plugin-sync` refreshes it and the
  plugin version, `make check-plugin` (part of `make lint`) fails when they drift. New root directory
  `.claude-plugin/` holds the marketplace manifest. The hook commands pick `python3` or `python` once, so the
  plugin also works in Git Bash on Windows. See `docs/claude-code/plugin.md`.

## v17.4.0

- New command `agentic report [<path>...] [--format markdown|json] [--since <date>] [--newest <n>]`. A team lead
  can now see whether agent work passes the gate across the team. The command reads gate records (CI artifacts of
  `agentic gate --ci` and `.agentic/gate/last.json` files) and prints totals, the acceptance rate, counts by
  reason code, mode, host, and CI provider, the top finding codes, and the newest not accepted records with the
  change id and run URL. It skips files that are not gate records and records with an unknown `schema_version`
  (with a warning). It is read-only and uses no network. See `docs/team-report.md`.
- The report shows which agent fails the gate: a `by_agent` table. The CI gate now fills `agent` (`host` stays
  `null` in CI) from the bot login of the pull request author, `Co-authored-by` trailers of known agent identities
  (not people with such a word in the name) and `Generated with Claude Code` in the changed commits, the source
  branch prefix, and, last, the run actor when the author is unknown. The prefixes are `copilot/`,
  `codex/`, `claude/`, `cursor/`, `gemini/`. The new key `agent_evidence` lists the rules that matched. With no
  match `agent` stays `null`; the gate never guesses a person. Stop records set `agent` to the host.
- Every record has a new `record_id` (UUID). Each Stop also appends its record to `.agentic/gate/history.jsonl`
  (newest 1000 records, at most 1 MB), so a lead can see more than the last stop. `agentic report` reads `.jsonl`
  files and counts a record once by `record_id`. All new keys are optional; `schema_version` stays `1`.

## v17.3.0

- New host GitHub Copilot: `agentic install --agent-os copilot` (also in the TUI host list). Copilot is the agent
  that many teams already use, so the shared rules and the gate now reach it too. Status: configs only, no recorded
  real run. It writes `.github/copilot-instructions.md` (a pointer to `AGENTS.md`), one
  `.github/instructions/<rule>.instructions.md` per path-scoped rule with `applyTo` from the rule's `paths:`, the
  read-only `explorer` custom agent in `.github/agents/explorer.agent.md`, skills in the shared `.agents/skills/`,
  MCP servers in `.mcp.json`, and the Stop gate as an `agentStop` hook in `.github/hooks/agentic-gate.json`.
  Workflows stay in `.agent/workflows/`; agentic writes no prompt files. Before the first install, an existing
  `.github/copilot-instructions.md` without the agentic marker stays as it is. `upgrade` keeps local edits, and
  removing `copilot` from the hosts removes its unchanged files. See `docs/agentic-reference.md#github-copilot`.
- The gate runtime accepts `--host copilot` and reads the Copilot `sessionId`. VS Code Copilot also runs the
  `.claude/settings.json` hooks, so with Claude Code and Copilot one stop can reach the gate twice: stops now run one
  at a time per project, and a second stop within 10 seconds on the same tree reuses the last answer without new
  checks or a new block count. The lock records its owner PID, so a killed stop does not delay the next one, and a
  stop waits at most 300 s for a live owner. The Claude gate hook command falls back to `.` when `CLAUDE_PROJECT_DIR` is unset.
- With OpenCode and Copilot selected, pack skills go only to the shared `.agents/skills`, as with Codex.
- `scripts/context_budget.py` measures Copilot too.

## v17.2.0

- The quality gate now runs in CI on pull and merge requests. Changes from background agents (Copilot coding
  agent, Codex cloud, the Claude GitHub Action) and from people never pass through local hooks, so a team could not
  require the gate. `agentic gate --ci [--base <ref>] [--format markdown|json]` runs the embedded gate runtime on
  the diff from the merge base to `HEAD`: the configured checks, the CHANGELOG rule, secret checks on the diff
  (added `.env*`, key files, private key blocks, common tokens), and DOC-4 docs coverage when `.agent/gate.json`
  sets `docs_coverage`. It writes a JSON record, prints a markdown summary (also to `$GITHUB_STEP_SUMMARY`), and
  exits `0` (accepted), `1` (not accepted), or `2` (setup error). It detects GitHub Actions and GitLab CI.
- New GitHub composite action `sawrus/agent-guides/actions/gate` and GitLab CI template
  `ci/gitlab/agentic-gate.yml`. Both install a checksum-verified release binary, run the CI gate, and keep the
  record as an artifact.
- The gate record has `schema_version: 1` with new keys `mode`, `time_utc`, `host`, `agent`, `agentic_version`,
  `changed_count`, `findings`, and `ci`. Old keys keep their meaning. Stop records get the same keys.
- The install script installs one release when `AGENTIC_VERSION=vX.Y.Z` is set.
- New settings in `.agent/gate.json` for CI mode: `ci.commands`, `ci.secret_ignore`, `docs_coverage`,
  `docs_exclude`. See `docs/gate-ci.md`.

## v17.1.3

- Docs only; the binary is unchanged. The README now makes one point: a quality gate and guardrails for teams that
  use several coding agents. It shows three values (one "done" for every agent, guardrails, one shared rule set with
  company rules), a quick start, the host table, and one honest result (devops T11: plain 0/3, lean 3/3, 3 runs
  each). JEV, MCP, Telegram, plain answers, the role team, skill packs, and smart upgrade moved into a short
  "Options" list with links. The README has 4 badges and no scorecard image. No docs page lost content: each
  option already has its own page.

## v17.1.2

- The release policy (`docs/release-policy.md`) now uses normal semantic versioning. MAJOR is only for a breaking
  change. A new backward-compatible feature is MINOR. A fix, or a change that does not change what agentic does, is
  PATCH. Releases are batched: at most one tag per day, and the release notes list every CHANGELOG section since the
  last tag.

## v17.1.1

- CI only; the binary is unchanged. A macOS build job waited 15 minutes for a runner and was cancelled ("The job was
  not acquired by Runner of type hosted"; GitHub macOS arm64 capacity), and the in-run `report-release` job was
  skipped, so no issue opened. The new `release-watch.yml` workflow starts after every `Release` run. For a tag run
  that did not succeed, it opens the issue `Release <tag> failed` (or comments on the open one) with the failed jobs,
  their failure annotations, and the re-run hint `gh run rerun <id> --failed`. When a later run of the same tag
  succeeds, it comments and closes the issue.
- `release.yml` now builds both macOS targets in one `macos-latest` job, so a release needs one scarce macOS runner
  and not two. The asset names, `.sha256` files, `SHA256SUMS`, and attestation are unchanged. Build jobs have a
  60-minute timeout. See `docs/release-policy.md`.

## v17.1.0

- The npm package now installs on Windows from Git Bash, MSYS, and Cygwin. The launcher extracted the release zip
  with the first `tar` on `PATH`. In those shells that is GNU tar, which reads `C:` as a remote host and cannot read
  zip, so the first run failed with `tar: Cannot connect to C: resolve failed`. On Windows the launcher now uses
  `%SystemRoot%\System32\tar.exe` (bsdtar), or PowerShell `Expand-Archive` when that file is missing. Linux and
  macOS are unchanged. The test-only variable `AGENTIC_NPM_VERSION` makes the launcher download another release;
  normal use never sets it.
- CI runs the launcher on Linux and Windows in every PR (`npm-launcher` job in `ci.yml`) against the latest
  published release.
- Release verification jobs have timeouts, so a hung runner ends as a failure. The `report` and `report-release`
  jobs now also run when a job was cancelled, and the issue lists failed and cancelled jobs. Before, a cancelled
  job left the release run without an issue. See `docs/release-policy.md`.

## v17.0.0

- `agentic upgrade --version vX.Y.Z` (also `X.Y.Z` and `--version=vX.Y.Z`) installs that exact release, also an
  older one, so you can roll back. The release archive is still checked against `SHA256SUMS`, and the project is
  then synchronized with that binary. The command rejects a value that is not `X.Y.Z` and any release before
  `v1.2.0` (they cannot synchronize the project) before it uses the network. A missing release or asset is an
  error, not a skipped upgrade. See `docs/agentic-reference.md` (Upgrade behavior).

## v16.6.1

- After each release, CI now checks what users get. The new `verify-release.yml` downloads every asset from the
  public release URL (with retries for CDN lag), compares it with `SHA256SUMS`, and runs the binary: Linux x86_64
  natively and under `qemu-x86_64 -cpu Nehalem` (no AVX, with `agentic upgrade`), Linux aarch64 under QEMU, macOS
  arm64, macOS x86_64 under Rosetta (a file check when Rosetta is missing), and Windows. `--version` must equal
  the tag. A second job waits up to 20 minutes until npm `latest` of `@jetrabbits/agentic` equals the tag. Then `npx @jetrabbits/agentic@<version> --version` runs on Linux, macOS, and Windows, so
  the real npm launcher is tested. On
  failure, a `report` job opens the GitHub issue `Release <tag> verification failed`. `release.yml` calls it after
  the `release` and `npm` jobs, even when the npm job failed. When a build, release, or npm job fails, a
  `report-release` job opens the issue `Release <tag> failed`. To check a tag again: `gh workflow run verify-release.yml -f tag=vX.Y.Z`. See
  `docs/release-policy.md` (Release verification).

## v16.6.0

- `agentic upgrade`, the npm launcher, and the `install` script now check every downloaded release archive
  against the `SHA256SUMS` file of the same release before extraction. Before, a corrupted or replaced download
  was installed if it only looked like an executable. The check fails closed: a missing `SHA256SUMS`, a missing
  line for the asset, or another hash stops the install, and `upgrade` keeps the installed binary.
- Releases now have signed build provenance (GitHub artifact attestations) for each archive. Check a download
  with `gh attestation verify <archive> -R sawrus/agent-guides`. See `docs/agentic-reference.md` (Verify a
  release binary).

## v16.5.1

- The npm package is published with npm trusted publishing (OIDC) instead of the `NPM_TOKEN` secret. The token
  had expired, so npm stayed at 15.0.0 while GitHub had v16.0.0 to v16.5.0. `release.yml` now starts
  `publish-npm.yml` as a separate run, and the workflow uses Node 24 with npm 11.5.1 or later. See
  `docs/release-policy.md` (npm publishing).

## v16.5.0

- The Linux x86_64 release binary (`agentic-x86_64-unknown-linux-musl`) no longer dies with `Illegal instruction`
  on CPUs without AVX (older servers, QEMU/KVM VMs with a basic CPU model). Ubuntu's `musl-gcc` compiled the CPU
  detection of `ring` with an AVX instruction, so the first HTTPS request (`agentic upgrade`, the upgrade reminder)
  crashed. The release now builds this target with `cargo zigbuild`. CI builds it the same way for every pull
  request and runs `agentic upgrade` under `qemu-x86_64 -cpu Nehalem`, a CPU model without AVX.

## v16.4.0

- `agentic upgrade` and the upgrade reminder now take the latest release from the redirect of
  `https://github.com/sawrus/agent-guides/releases/latest` first. This page has no GitHub API rate limit, so
  machines behind one shared IP no longer use up the 60 API requests per hour. The GitHub API (with
  `GITHUB_TOKEN` or `GH_TOKEN`, if set) is now the fallback, and `upgrade` prints a warning when it is used.

## v16.3.0

- `agentic upgrade` no longer stops with `Failed to query GitHub releases: ... 403 rate limit exceeded`. The GitHub
  API allows 60 requests per hour per IP without a token. `upgrade` now sends `GITHUB_TOKEN` or `GH_TOKEN` (only to
  github.com, as the upgrade reminder does). When the API fails, it takes the latest tag from the redirect of
  `https://github.com/sawrus/agent-guides/releases/latest`, which has no API rate limit, and prints a warning. The
  binary comes from the direct `releases/download/<tag>/<asset>` link. The upgrade reminder uses the same lookup.

## v16.2.0

- `agentic doctor`: the Claude Code smoke no longer fails with "reported integration errors" when the smoke
  succeeded. The `system`/`init` line of `stream-json` output lists tools, skills, plugins, and capabilities, and
  the capability `mcp_call_soft_error_result_v1` matched the text pattern for an MCP error. The doctor now parses
  `stream-json` lines: for `init` only a failed `mcp_servers[]` entry counts, for `result` only `is_error: true`
  or an `error*` subtype counts. Other output (Codex, OpenCode, Gemini) keeps the text patterns, which now match
  `MCP` and `plugin` as whole words, so identifiers such as `mcp_call_soft_error_result_v1` do not match.

## v16.1.0

- `agentic upgrade` accepts `--no-doctor`; before, it stopped with `Unknown option: --no-doctor`. The flag (and
  `AGENTIC_DOCTOR=0`) also reaches the project synchronization that the new binary runs after a binary upgrade.
  The GitHub release check stays; `AGENTIC_SKIP_BINARY_UPGRADE=1` skips it. Every `agentic skills` subcommand
  accepts `--no-doctor` and `AGENTIC_DOCTOR=0`, as before; a test covers them now.
- Skill packs: OpenCode no longer lists a pack skill up to three times. OpenCode also reads `.claude/skills` and
  `.agents/skills`, so with Claude Code or Codex selected, agentic writes no `.opencode/skills/<name>/` copy. The
  OpenCode command of a user-invoked skill stays. `agentic install`, `agentic upgrade`, and `agentic skills`
  remove the copy of an earlier release (unedited files only) and its empty directory; `agentic upgrade` now
  removes the empty directories of every removed skill pack file. `OPENCODE_DISABLE_CLAUDE_CODE_SKILLS=1` and
  `OPENCODE_DISABLE_EXTERNAL_SKILLS=1` hide the shared copy from OpenCode. Agentic's own skills keep their
  OpenCode copy. See `docs/skill-packs.md` (OpenCode copy).
- A repeated `agentic install` with an OpenCode profile or plugin no longer prints `Skipping user-modified managed
  file: .opencode/opencode.json` for an unedited file. The role profile step rewrote the file after the manifest
  recorded its hash; the manifest now keeps the hash of the final file, and a file that an earlier step of the same
  run wrote is not a user edit. The stale hash of an earlier release is recognized (the base config, any OpenCode
  profile, also one that changed since, and the agent model mapper output), so the next install updates the file
  silently. A file that you edited still stays, with the message, and the role profile step no longer changes its
  agent list either. An own `.opencode/opencode.json` that no agentic step wrote stays as it is on a repeated
  install.

## v16.0.2

- Recorded tech debt item 24 in `docs/agentic-v2-lean/tech_debt.md`: the skill pack has no measured gain on hard
  tasks (round 8 hit the ceiling), so a harder round for `lean` vs `lean-pocock` is planned. Docs only.

## v16.0.1

- Recorded benchmark round 8 (Claude host, T12 and T13, `lean` vs `lean-pocock`, 9 repetitions): both arms accepted
  18 of 18, cost per success ratio 1.14, so the `pocock` pack stays opt-in and does not enter the lean default.
  Docs only; see `docs/agentic-v2-lean/results.md`.

## v16.0.0

- Upgrade reminder. At most once per interval (default 7 days, per machine), a session start in Claude Code, Codex,
  or OpenCode tells you that a newer agentic release exists and offers `agentic upgrade`. Claude Code and Codex
  show it to you (`systemMessage` of the `SessionStart` hook); OpenCode has no user-visible channel for a server
  plugin, so its gate plugin asks the agent to say it in the first reply. The agent runs the upgrade only after you
  agree. The gate session-start runtime calls the new hidden command `agentic __update-check`; the lookup has a 2 s
  limit, and any error stays silent. Set `update_check.interval_days` in `~/.config/agentic/config.json` (`0` =
  off) or `AGENTIC_UPDATE_CHECK=0`. State: `~/.cache/agentic/update-check.json`. See `docs/upgrade-reminder.md`.

## v15.0.0

- TUI: a new "Skills" step right after the integrations step (where you choose JEV) replaces the free-text
  "Skill pack" step. It is a single select: `None`, the presets mattpocock/skills, obra/superpowers, and
  anthropics/skills, or `Custom source…` (the text input for `<url>[#ref][:skills_root]` or a directory). Each
  preset row shows the skill count, the license, and the GitHub stars, for example
  `mattpocock/skills · 21 skills · MIT · ★ 333.8k`, and fits 80 columns; the footer line describes the row
  under the cursor. The cursor starts on the
  saved pack, so Enter keeps it; another choice replaces the saved packs, and `None` removes them. The install
  removes the files of the old pack. The issue tracker step follows only for `pocock`.
- GitHub stars in the TUI: one background request per preset to the GitHub REST API (unauthenticated;
  `GITHUB_TOKEN` or `GH_TOKEN` only when `GH_HOST` is unset or `github.com`, and a retry without the token on
  401/403), one 2-second deadline, 24-hour cache in
  `~/.cache/agentic/github-stars.json`. Offline or rate-limited, the row shows the cached or snapshot count with
  its date. `AGENTIC_NO_GITHUB_STARS=1` turns the requests off. Non-interactive commands never ask GitHub.
- Preset `superpowers`: 13 skills of [obra/superpowers](https://github.com/obra/superpowers) (MIT, Jesse
  Vincent), pinned to a commit. It leaves out `using-superpowers` (loaded by the upstream plugin hook) and
  `diagnosing-superpowers`.
- Preset `anthropic`: 8 developer skills of [anthropics/skills](https://github.com/anthropics/skills)
  (Apache-2.0 per skill, Anthropic), pinned to a commit: `skill-creator`, `mcp-builder`, `webapp-testing`,
  `frontend-design`, `docx`, `pdf`, `pptx`, `xlsx` (not `claude-api`: Claude Code has a built-in skill with
  that name). Each skill keeps its own `LICENSE.txt`; the
  pack needs no root license.
- Skill pack files with an execute bit upstream (scripts that a skill runs by path) get exactly the upstream
  execute bits, within the umask (Unix), on install, `agentic skills add|update|remove`, and `agentic upgrade`.
- Fix: `agentic skills` and `agentic upgrade` created new project files with mode `0600` and dropped execute
  bits. New files now get the normal umask mode (for example `0644`), and the staging transaction carries the
  execute bits.

## v14.0.1

- Added benchmark round 8 tasks and an arm for the optional `pocock` skill pack (`make bench`; no change to
  installed files). T12 is a vague requirement: it is graded by hidden property tests and by written assumptions
  and acceptance criteria. T13 starts a new project from an empty seed. A task may carry a scripted user `reply`
  for the follow-up turn. The `lean-pocock` arm installs with `--skill-pack pocock` and is skipped with a message
  when `agentic install` has no such flag. The plan is in `docs/agentic-v2-lean/results.md`; it has no results yet.

## v14.0.0

- Skill packs work the same on Claude Code, Codex, and OpenCode. A user-invoked skill (`disable-model-invocation:
  true` in its `SKILL.md`, for example `grill-me` or `to-spec` of mattpocock/skills) gets a user entry point on
  every host: on OpenCode a command `.opencode/commands/<name>.md` (`/<name>`) that loads the skill; on Codex
  `.agents/skills/<name>/agents/openai.yaml` with `allow_implicit_invocation: false`, so Codex starts the skill
  only for `$<name>` or `/skills`. Claude Code and current OpenCode read the frontmatter key themselves. The
  upstream skill files stay unchanged; the manifest records the new files, and `skills remove|update` and
  `agentic upgrade` remove them with the skill. A skill that ships its own `agents/openai.yaml` keeps it.
- The agentic skill `setup-matt-pocock-skills` of the `pocock` preset gets the same entry points: the OpenCode
  command and the Codex `agents/openai.yaml`.

## v13.0.0

- Preset `pocock`: `agentic skills add pocock` and `agentic install --skill-pack pocock` install 21 skills of
  [mattpocock/skills](https://github.com/mattpocock/skills) (MIT, Matt Pocock), pinned to a commit. The preset
  leaves out `setup-matt-pocock-skills`, `triage`, and the experimental skills.
- Project setup for the preset replaces the upstream skill `setup-matt-pocock-skills`. New option
  `--issue-tracker local|github|gitlab` (default `local`; also on `agentic skills add`; TUI step) writes
  `docs/agents/issue-tracker.md`, `docs/agents/triage-labels.md`, and `docs/agents/domain.md`, and adds an
  `## Agent skills` section to the generated AGENTS.md. `settings.issue_tracker` keeps the choice. See
  [docs/skill-packs.md](docs/skill-packs.md#preset-pocock). agentic also installs its own short skill
  `setup-matt-pocock-skills`, which points to these files and to the agentic command.
- `agentic skills add <preset>` keeps the `select` list of the preset unless `--select` is given. Adding a pack
  again keeps its saved `select`, `exclude`, and own `ref` unless the command sets them, so
  `agentic skills add pocock --issue-tracker github` changes only the tracker.
- `.agentic.json` keeps a preset pack as `{"preset": "pocock", "id": ..., "commit": ...}` plus only the user
  overrides (`ref` via `pocock#<ref>`, `select`, `exclude`). A newer agentic with a new pin moves the lock to it
  on install or upgrade, unless the user set `ref`.
- The setup follows the preset, not the id `pocock`. The upstream `setup-matt-pocock-skills` is never installed,
  and another skill with that name is an error with advice that works.
- The `## Agent skills` section is a block between `<!-- agentic:agent-skills:begin -->` and
  `<!-- agentic:agent-skills:end -->` right after the AGENTS.md header, so edits at the end of AGENTS.md merge
  on upgrade. A project `## Agent skills` section of its own stays, and agentic does not add a second one.
- A user file in `docs/agents/` stays unchanged and is reported; install, `agentic skills`, and upgrade no longer
  stop with "Project changed while preparing upgrade". The TUI tracker step starts on the saved choice.

## v12.0.0

- The workflows `develop-feature`, `debug-issue`, and `code-review-workflow` now delegate steps to skills from an
  optional external pack when the host has them installed: `grilling` or `to-spec` (criteria), `tdd` (tests and
  implementation), `diagnosing-bugs` (root cause), and `code-review` (review). Without those skills the steps
  work as before. `uses-skills` is unchanged, because it lists only skills of this repository.

## v11.0.0

- Skill packs: agentic installs ready-made skills from an external git repository or a directory, for example
  [mattpocock/skills](https://github.com/mattpocock/skills), into the skills directory of every selected host
  (`.claude/skills`, `.agents/skills`, `.opencode/skills`, ...) and `.agent/skills`. agentic does not rewrite the
  skills. New commands `agentic skills add|list|remove|update` and the install flag `--skill-pack <spec>`; new
  optional TUI step "Skill pack". `settings.skill_packs` in `.agentic.json` holds `id`, the source, `ref`,
  `skills_root`, `select`, `exclude`, and the locked `commit`. Nested layouts (`skills/<category>/<name>/`) are
  flattened to `<name>/`. A duplicate skill name in a pack, or a name of an agentic, company, or other pack skill,
  stops the install with an error. `skills update` moves the lock; `skills remove` removes only the pack's own
  files. The pack license goes to `.agent/skill-packs/<id>/LICENSE`. Company rules and skill packs now share
  the source, git cache, and file walk code (`src/source.rs`); company rules behave as before. See
  [docs/skill-packs.md](docs/skill-packs.md).
- Security: git `ref` and locked `commit` values from `.agentic.json` (company rules and skill packs) could reach
  `git fetch` as options, for example `--upload-pack=<command>`. agentic now refuses a ref that starts with `-`
  or holds whitespace or control characters, accepts only full hex commit ids as a lock, and passes `--` before
  the remote and the ref. A symlinked company `subdir` is no longer followed. Git runs with
  `core.autocrlf=false`, and a Markdown frontmatter with CRLF line endings gets the agentic block inside it.
- `agentic skills` and `agentic upgrade` keep a user skill in `.agents/skills` that has the name of a pack skill.
  Before, they stopped with "Project changed while preparing upgrade", because `.agents/` was not in the project
  inventory.

## v10.0.0

- New workflow `/new-project` (`software.general`): requirements interview, spec, domain model, minimal skeleton,
  tickets, and `agentic install`. It uses `grilling`, `to-spec`, `domain-modeling`, and `to-tickets` if installed
  and has a fallback for each.
- ART-S5 now allows a minimal new-project skeleton (`Makefile` with `test` and `lint`, CI config, docs layout).
  Framework and language app templates stay forbidden.

## v9.0.1

- Tests: the MemPalace upgrade e2e test no longer queries GitHub releases (rate-limit flake on macOS CI).

## v9.0.0

- Breaking: removed the MemPalace integration. agentic no longer offers the `mempalace` MCP server, does not run
  `pip install mempalace`, `mempalace init`, or `mempalace mine` on install and upgrade, and ignores
  `AGENTIC_ENABLE_MEMPALACE`, `AGENTIC_MEMPALACE_SETUP`, and `AGENTIC_MEMPALACE_TIMEOUT_SECONDS`. `MEMORY.md`
  keeps only Context7 and the fallback order; the `memory-curator` reviewer no longer calls `mempalace_search`.
  `agentic install` and `agentic upgrade` remove the `mempalace` server entries that `.agentic.json` records as
  agentic-owned and an unedited `.mempalaceignore`; a manifest that still selects `mempalace` gets a warning.
  Context7 and the other MCP servers are unchanged. See [UPGRADE.md](UPGRADE.md#migrating-to-v900).

## v8.6.0

- OpenCode plugins now act only on sessions of their own project. One background OpenCode service serves every
  directory, and before, `agentic-gate`, `agentic-telegram`, `agentic-agents-md`, and `agentic-jev` handled
  every session of that service. A session in another directory got "Agentic gate" prompts with the checks of
  an unrelated project (for example a failed `make test`), its shell calls went through that project's guard,
  and it got that project's notices and guidance. Now each plugin reads the session directory and skips the
  session unless the plugin is the nearest copy for that directory. Run `agentic upgrade` in each project.
  See [docs/opencode_setup.md](docs/opencode_setup.md#plugins-in-parent-directories).

## v8.5.1

- Docs: benchmark round 7 (lean vs lean + JEV, 180 cells, 3 hosts) in
  [docs/agentic-v2-lean/results.md](docs/agentic-v2-lean/results.md). Lean + JEV cost 1.14 ×, 1.44 × and 1.76 × lean
  on Claude, Codex and OpenCode, and JEV picked a workflow in 24 of 30 sessions. It stays opt-in. New tech debt
  items 22 and 23 (JEV route for Kubernetes manifests; workflows only at high confidence).
- `scripts/bench_sdlc.py`: a comment about the quota stop now says it is per host. No logic change.

## v8.5.0

- OpenCode plugins no longer fail with "Duplicate plugin ID" when a parent directory has its own agentic install.
  OpenCode loads `.opencode/plugins` from the project and from every parent directory. Before, the parent copy of
  `agentic-gate`, `agentic-telegram`, `agentic-agents-md`, or `agentic-jev` stayed active, and the project copy
  failed, so the TUI showed "2 plugins failed" and an older plugin ran for the project. Now each plugin id carries
  a hash of its file path, and a plugin does nothing when a copy nearer to the project exists. A parent install
  still serves directories that have no copy of their own. Run `agentic upgrade` in both the parent and the
  project: a parent copy from an older version keeps the old id and still runs next to the project copy.
  See [docs/opencode_setup.md](docs/opencode_setup.md#plugins-in-parent-directories).

## v8.4.0

- New install option `--agents-md <generate|keep>` (default `generate`, the old behaviour). With `keep`, root
  `AGENTS.md` belongs to the project: agentic never writes, overwrites, moves, or deletes it, also on
  `agentic upgrade --force`. The generated guidance (root `AGENTS.md` text, a separator, then the usual generated
  content) goes to `.agent/AGENTS.md`, to a root `AGENTS.override.md` for Codex (Codex reads it instead of
  `AGENTS.md`). `.claude/CLAUDE.md` imports `@../.agent/AGENTS.md`. OpenCode 2.0.x ignores config `instructions`
  and `.opencode/AGENTS.md`, so a new plugin `.opencode/plugins/agentic-agents-md.ts` adds `.agent/AGENTS.md` to
  every request through the session `context` hook; keep mode installs it instead of `.opencode/AGENTS.md`, and
  `generate` removes it.
  `.agentic.json` saves `settings.agents_md`, so `install`, the TUI, and `upgrade` replay it. A `keep` install
  prints the generated paths to add to `.gitignore`. Teams can now commit only a short hand-written `AGENTS.md`.
  See [docs/agentic-reference.md](docs/agentic-reference.md#root-agentsmd-generate-or-keep) and
  [docs/company-rules.md](docs/company-rules.md#commit-only-a-short-agentsmd).

- `AGENTIC_SKIP_BINARY_UPGRADE=1`: `agentic upgrade` refreshes the project without querying GitHub releases.

## v8.3.0

- Company rules sources can hold company skills (`skills/<name>/**`) and workflows (`workflows/<id>.md`).
  `agentic install` and `agentic upgrade` write them where pack skills and workflows go on every selected host:
  `.agent/skills`, `.claude/skills`, `.agents/skills`, `.opencode/skills`, `.agent/workflows`,
  `.opencode/commands`, and a `.claude/commands/<id>.md` wrapper. A company skill or workflow replaces the pack
  one with the same name. `AGENTS.md` lists them with their `description:`. Before, install read every `*.md` of a source as a rule, so a `SKILL.md` or a workflow
  became a company rule. See [docs/company-rules.md](docs/company-rules.md#company-skills-and-workflows).

## v8.2.0

- `agentic upgrade` no longer fails with `Symlink project path` when the current directory holds a host directory
  with internal symlinks, for example `~/.codex/packages/app-server-daemon/current` in the home directory. The
  project inventory now skips nested symlinks. A symlinked top-level agentic path, such as `.agent`, is still
  rejected.

## v8.1.2

- A pushed `vX.Y.Z` tag now also publishes the npm package: `release.yml` calls `publish-npm.yml` after it creates
  the GitHub release. Before, a release created with `GITHUB_TOKEN` did not start the `release` trigger, so npm
  stayed at 2.1.0 while GitHub had v2.1.1–v8.1.1. The publish step skips a version that is already on npm.

## v8.1.1

- README: describes the current product. Rules are the base, the quality gate checks and records acceptance, and
  lean (main session + `explorer`) is the default; `--profile team` is optional. New sections on guardrails,
  company rules, the artifact standard and the review regulation. "Honest numbers" shows benchmark round 6.
  Catalog numbers come from the tree: 16 specializations, 64 rules, 14 skills, 10 workflows.
- `images/coverage_scorecard.png`: rendered again from the current catalog, `reports/area-quality.json`, the
  always-on budget and benchmark round 6 (`reports/bench-round6.json`). `scripts/render_coverage_scorecard.py`
  reads these sources and no longer counts the specialization template.
- `images/how_to_use_agentic.gif`: recorded again with the current TUI (lean profile per host, "Company rules"
  step). `scripts/generate_how_to_use_agentic_gif.py` follows the new TUI steps and asks the native main session
  of each host instead of the `product-owner` role.
- `docs/agentic-reference.md` explains how to regenerate both README images. `reports/area-quality.*` is
  refreshed for the 16 current specializations.

## v8.1.0

- Docs site: the menu groups each specialization into Rules, Workflows and Skills. Workflow pages show use when /
  avoid when, inputs and outputs, numbered steps (Do / Done when), checks, artifacts, and links to rules and
  skills. Rule pages show where the rule applies (`paths:` or manual). The site no longer prints empty sections
  such as "Quality gates —", which appeared after the content cleanup.
- Docs site search covers rules, skills and workflows. The Mermaid diagram code and its CDN are removed; `marked`
  and `lunr` are pinned.
- `docs/site/catalog.json` 1.4.0 adds rules, skills and the specialization summary, and per workflow
  `avoid_when`, `checks`, `artifacts`, `steps`, `rule_refs` and `body`; it drops `roles`, `quality_gates` and
  `workflow_diagram`. `build_docs_catalog.py --validate` checks steps, rule scope and links to unknown rules or
  skills.
- `check-docs-coverage` no longer asks for a docs change when `Cargo.toml` or `package.json` changes only its
  version line (`version_files`; regulation DOC-5).

## v8.0.0

- Company rules: `agentic install --company-rules-path <dir>` and `--company-rules-git <url>[#ref][:subdir]`
  (repeatable; TUI step "Company rules") install rule files into `.agent/company/` for every host and
  `.claude/rules/company-*.md` for Claude Code. `.agentic.json` `settings.company_rules` stores the sources and
  `agentic upgrade` replays them (`docs/company-rules.md`).
- `--company-rules-exclude <area>/<spec>/<rule>` and `replaces:` in a company rule drop the pack rule; a later
  install or upgrade removes the copy it wrote if you did not edit it.
- Git sources are fetched shallowly into `~/.cache/agentic/company/` without credential prompts. Offline, agentic
  uses the cached copy, or keeps the installed files, with a warning. Credentials in URLs are hidden in output.
- With company rules, `AGENTS.md` gets one line: company rules in `.agent/company/` override agent-guides rules on
  conflict.
- After install and upgrade, agentic prints the pack rules that company rules duplicate (ART-K1/K2, needs
  `python3` 3.11+) with a `--company-rules-exclude` suggestion. It never fails the install.

## v7.0.0

- Breaking: the `lean` profile installs only the `explorer` helper. Benchmark round 6 rule H4: without `reviewer`
  lean accepted the same cells (T8v2: Codex 9/9 vs 9/9, Claude 3/3 vs 3/3) and the reviewer never ran there.
  `agentic upgrade` removes unchanged reviewer files and keeps edited ones; an unedited old `lean/profile.json`
  seed follows the new default. To keep the reviewer, add `"reviewer"` to a custom profile (`UPGRADE.md`).
- The core `AGENTS.md` asks for a reviewer subagent after a multi-module diff only when one is available
  (host-native or installed); the Claude lean command wrapper no longer starts `reviewer`.
- Benchmark round 6 (`docs/agentic-v2-lean/results.md`): H0 met on Codex (every lean helper ran on the session
  model; lean + JEV costs 1.09 × lean), H4 applied, H-clean partly met (quality kept; on the devops task T11 plain
  0/3 vs lean 3/3, lean uncached tokens ×0.72 and cost ×0.85 after the content cleanup).
- Benchmark: harder T8 (two code paths), new devops task T11 with its own install selection (`areas`,
  `specializations`, `fixture` per task), T10 graded on the Makefile targets every rule version requires, selftest
  negatives (`tests/bench/negative/`), `Accepted by gate` and `Released` report columns, mode `lean-noreviewer`
  (now an alias of `lean`).
- Codex `gpt-6.1-terra` is the `balanced` tier, the team role default and the benchmark coordinator default; it
  needs codex-cli 0.164 or later (0.153 rejects it with `model_not_found`). `tests/bench/prices.json` lists it at an
  estimated price.

## v6.0.0

- Breaking: the pack follows `docs/artifact-standard.md`; `make check-artifacts` runs with an empty baseline.
  86 rules, 98 skills, 73 workflows and 73 prompts became 64 rules, 14 skills, 10 workflows and no prompts.
  Installed content for `devops.infrastructure,devops.observability,software.backend,software.general` fell from
  about 69k to 14k tokens; every selection's always-on context is under 4,000 tokens on every host (Claude:
  infrastructure + kubernetes + sre 9,273 → 1,872).
- Breaking: removed the specializations `software.full-stack` and `software.platform`. `install` and `upgrade`
  map them to `software.backend` + `software.frontend` + `software.general` and to `devops.kubernetes` +
  `devops.infrastructure` + `devops.ci-cd`, with a warning. An unknown specialization now stops with the list of
  available ones.
- Breaking: ten role-neutral workflows remain: `develop-feature` (general), `debug-issue`, `refactor-module`,
  `code-review-workflow`, `add-migration`, `incident-response`, `debug-workload`, `iac-change`,
  `release-pipeline`, `security-scan`. Each has 4–5 steps with **Do** / **Done when** and an `Example request:`.
  Lean runs the steps itself; team sends each step to the installed role agent that fits it.
- Breaking: `agentic` no longer installs `prompts/`; an upgrade removes unchanged prompt files. The docs site takes
  examples from workflow `Example request:` lines (catalog 1.3.0).
- Breaking: `agentic upgrade` in a project with agentic files but no `.agentic.json` stops and asks for
  `agentic install` (or `agentic tui`); `--force` keeps the old default rebuild.
- Every rule has `paths:` or `trigger: manual` and lists checkable items. New backend rules `api-contracts`,
  `configuration`, `service-telemetry`; infrastructure rule `ansible-standards`; the image-digest item moved to the
  Kubernetes `workload-security` rule. Renamed and merged rules are listed in `UPGRADE.md`.
- `check-docs-coverage` counts a deleted file as covered by a changed page that covered it before.
- `scripts/sync_workflow_diagrams.py` and `make sync-diagrams` are removed.

## v5.0.0

- `make check-artifacts` (`scripts/check_artifacts.py`) checks rules, skills and workflows against every
  automatic requirement of `docs/artifact-standard.md`. It runs in `make lint-content` and CI with a committed
  baseline: only new findings fail (`--write-baseline`, `--strict-baseline`). Company terms for the leak check
  come from outside the repository (`AGENTIC_DENY_TERMS_FILE`). `--project <dir>` checks an installed project
  with its company rules (`--json`).
- `make check-docs-coverage BASE=<ref>` (`scripts/check_docs_coverage.py`) and a CI job on pull requests: changed
  code must be covered by a changed docs page (`covers:`), or every commit that touches it carries
  `Docs-Not-Needed: <reason>`. `--report-uncovered` lists code without a docs page.
- `scripts/context_budget.py --all-selections` measures the always-on budget for every specialization and the
  common multi-spec selections.
- Docs pages declare `covers:`. The authoring templates, `CONTRIBUTING.md` and `assess_area_quality.py` no longer
  require roles, quality gates or report files.
- The backend `database-safety` rule now lists only checkable items and no longer repeats the core line.

## v4.0.0

- `agentic install` and `agentic upgrade` warn when the checkout is older than origin's default branch: a branch
  with no own commits that is behind `origin/<default>`, or the default branch 20 or more commits behind. The
  check uses local refs only, never fetches or blocks, and suggests `git switch <default> && git pull`.
- The quality gate adds `--event start`: one line of session context for a stale checkout. Claude Code and Codex
  call it from a `SessionStart` hook; the OpenCode gate plugin uses the session `context` hook. Upgrades add the
  new hook group to existing installs; on Codex, trust it in `/hooks` (it needs codex-cli 0.153 or later).

## v3.0.0

- Quality gate: `.agentic/gate/last.json` records acceptance: `accepted`, `reason_code` (`checks_passed`,
  `checks_failed`, `max_blocks`, `no_changes`, `changelog_missing`), `head`, `pack_version`, `profile`. Old fields
  stay. A `max_blocks` release writes `last_release` to `state.json`; on Claude Code it shows
  `Agentic gate: NOT ACCEPTED (max_blocks)`.
- Production guard: before `kubectl`, `helm` or `oc` on a context that matches `guard.prod_context_pattern`
  (default `prod`, by flag or the current kubectl context), and before database clients on hosts in
  `guard.prod_hosts`, the gate asks the user. Custom `guard.confirm` rules (`{pattern, reason}`) add to the
  defaults; `guard.defaults: false` turns the defaults off. Claude Code and OpenCode ask; Codex hooks cannot ask,
  so on Codex the command is denied and the agent asks the user to run it.
- Database guard: the gate reads the Bash command, its heredocs, and the script files it runs. Write or
  maintenance SQL (`VACUUM`, standalone `ANALYZE`, DDL, DML, `GRANT`, `pg_terminate_backend`, …) against a
  non-local database is denied on every host; a connection that takes credentials from `.env` or the environment
  asks first; host plan mode denies any non-local database connection. Configure with `guard.db`
  (`mode: ask|deny|off`, `write: deny|ask`).
- The OpenCode gate plugin passes the agent, so the `plan` agent is treated as read-only.
- Breaking: gate hooks pass `--host`, so their commands change. After `agentic upgrade`, review and trust the
  changed Codex hooks in `/hooks`; until then Codex does not run them.
- Breaking: the production and database guards can ask for or block Bash commands that ran before (see
  `UPGRADE.md`).
- New backend rule `database-safety.md`; the core `AGENTS.md` adds one line: never run write or maintenance SQL
  on a non-local database, and ask before using database credentials from `.env`.

## v2.4.0

- JEV: in host plan mode (Claude Code `permission_mode: plan`, the OpenCode `plan` agent) the workflow hint is
  read-only: do only the diagnosis and analysis steps, present the rest as a plan, do not edit files. Codex is
  unchanged (its payload has no mode). The hint text lives only in the Python runtime.
- JEV (OpenCode): a code-mode MCP call that the host reports both as `execute` and as `<server>_<tool>` now gives
  one tool record under the concrete tool name, and the permission hook keeps that call's input.
- JEV (lean): `explorer` and `reviewer` spawns never route above the session model's tier (`balanced` when the
  session tier is unknown). When every candidate is above the cap, the result is `fallback/tier_above_session`
  and the helper runs on the session model.

## v2.3.1

- New `docs/artifact-standard.md`: the acceptance contract for rules, skills, workflows and company rules, with
  requirement ids (`ART-*`) and removal criteria. `CONTRIBUTING.md` links it.
- New `docs/regulation.md`: a vendor-neutral Definition of Done for code review (`CR-*`) and design review
  (`DR-*`, `IR-*`, `RD-*`), and the docs layout and code-to-docs coverage rule (`DOC-*`) for AI auditors.
- New rule `software/general/rules/docs-layout.md` (scoped to `docs/**`).
- The orchestration research adds anonymized field findings and the plan status; `docs/repo-scan-design.md` is
  now tracked.

## v2.3.0

- The benchmark price table and the docs no longer name a private OpenCode provider; they use the placeholder
  `private_llm`. The benchmark report matches a provider-prefixed model id to its price by the model part after
  `/`, and repo-scan `--provider litellm` strips any `<provider>/` prefix instead of one hardcoded name.
- repo-scan fixtures, tests and docs use neutral project names (`shared-lib`, `order-service`, `catalog-lib`,
  `example-group`).

## v2.2.0

- Release policy: every PR ships its own version, and `CHANGELOG.md` has no `Unreleased` section. A feature
  bumps MAJOR, a fix bumps MINOR, and docs, CI, or test-only changes bump PATCH (`docs/release-policy.md`). The
  installed `AGENTS.md` now tells agents to follow the project's release policy when it has one.
- The OpenCode doctor smoke check no longer fails with `missing required Authorization header`. OpenCode V2 keeps
  provider credentials in `opencode.db`, not in `auth.json`, so the isolated doctor home had none. The doctor now
  copies the credential tables (without sessions).
- The OpenCode doctor passes `--model`: `AGENTIC_DOCTOR_OPENCODE_MODEL` if set, else `model` from the project or
  global OpenCode config, else the model you used last (`recent[0]` in `state/opencode/model.json`). Without it,
  `opencode run` took the first model of whichever provider loaded first, so the check hit a
  different provider from run to run and sometimes failed on its quota (`HTTP 429`) or hung. The doctor also
  sets `OPENCODE_DISABLE_MODELS_FETCH=1` when `models.json` is cached, so startup does not wait for models.dev.
- The OpenCode doctor run is lighter and fits the default 10s timeout: it reuses your npm cache (`~/.npm`), so
  `npx` MCP servers are not downloaded again into the empty isolated HOME on every run, and it turns off the file
  watcher.
- Before each doctor run, `agentic install` and `agentic upgrade` remove leftover `$TMPDIR/agentic-*` directories.
  They first stop the processes still running there and delete the Codex, OpenCode, and Claude Code sessions that
  ran in those directories, so temp runs no longer pile up in the agents' session lists. The directory of the
  target project is kept.
- After the smoke checks, the doctor stops processes left in its temp root. MCP servers such as `anydb-mcp`
  outlived OpenCode and kept writing logs there.

## v2.1.2

- `agentic upgrade` adopts a gate hook group that is identical to the one it writes when the ownership record is
  missing. Upgrades with v2.1.0 lost `.agentic/codex-gate-hook-entries.json` and
  `.agentic/claude-gate-hook-entries.json`, so later upgrades warned `Preserving conflicting Gate hook entry`.
  A user-edited group is still left alone.

## v2.1.1

- OpenCode model profiles saved by older releases no longer bring back `telegram-notification` and
  `agent-model-mapper` in the `opencode.json` `plugin` array. OpenCode V2 tried to install them from npm and
  reported `Plugin failed: telegram-notification`.
- `agentic upgrade` skips `node_modules` in agent directories. OpenCode installs plugin dependencies there, and
  their `.bin` symlinks stopped the upgrade with `Symlink project path`.
- OpenCode model profiles saved by older releases no longer bring back the pre-1.4 role names (`designer`,
  `instruction_reviewer`, `memory_curator`); under `lean` they appeared as extra OpenCode agents.
- Quality gate: install and upgrade record `.agentic/gate/baseline.json`, the hashes of the files uncommitted at
  that moment. The Stop gate ignores files that still match, so the uncommitted installed artifacts no longer
  make it run `make test` after a session that only read code.
- `agentic upgrade` keeps the gate hook ownership records (`.agentic/claude-gate-hook-entries.json`,
  `.agentic/codex-gate-hook-entries.json`) in its staging copy, so it no longer warns
  `Preserving conflicting Gate hook entry` about its own hooks.
- A first install into a project without `.agentic.json` moves the agentic-marked files it no longer installs
  (for example the role team of an older install) into `.agentic-backups/<stamp>-legacy/`. Configurations stay.
- Claude Code doctor passes `--verbose`, which `--print` with `stream-json` output requires. The doctor's error
  patterns match within one phrase, so long JSON event lines no longer count as integration errors.
- OpenCode doctor works with OpenCode V2: it runs `opencode run --standalone --auto` in the project copy instead of
  the removed `--pure` and `--dir` flags.

## v2.1.0

- repo-scan `run`: scan and LLM assessment in one command. Focus mode (`--focus`, or a repository given as the
  root) scans context roots (`--context-root`, `REPO_SCAN_CONTEXT_ROOTS`, `~/.config/agentic/repo-scan.json`, else
  the `<host>/<group>` above the repository) so the links of one repository resolve, and reports only its view.
- repo-scan skill: `tools/repo-scan/skill/repo-scan` (`SKILL.md` and `scripts/repo-scan.sh`) runs both stages or
  one, for one repository or many; `make repo-scan-skill` installs it into `~/.claude/skills`.
- repo-scan requirements: `make repo-scan-check` (plain `sh`) checks `python3` >= 3.11 and `git`, prints the install
  command for the OS, and on a terminal offers to install a missing `scc`; `make repo-scan` runs it first.
  `make repo-scan-tools` installs `scc` (pinned release, checksum verified) and, on request, `semgrep`.
- Release policy: docs/release-policy.md says when to bump MAJOR, MINOR, and PATCH.
- Removed the stale `error.txt` CI log.
- Role profiles per host: `~/.config/agentic/<claude|codex|opencode>/profiles/<id>/profile.json` with `base`
  (`lean`/`team`), `agents` (the role files to install), and `models` (a model profile id). `lean/` and `team/`
  are seeded and never overwritten. The TUI asks for a role profile per selected host. New
  `agentic profile list|show|use|create`; `use` reinstalls through the upgrade path, removes unmodified old role
  files, and saves `settings.profile_ids` in `.agentic.json`. Custom profiles are also copied to
  `settings.profile_defs`, so a sync or upgrade keeps the same roles when the user file is missing. `--profile` accepts custom ids and
  `claude=team,codex=lean`. New `/profile` command for Claude Code and OpenCode and the Codex skill
  `agentic-profile`. Model profile menus now read `models: <provider> · role→model`.
- `tools/repo-scan`: offline analysis of many local Git repositories (Python standard library; `scc` when present).
  Repositories are identified by GitLab URL in every output, inferred from `~/work/<host>/<path>` or set per root
  with `--root-url <dir>=<url>`; the local path stays only in `repositories.json` for later stages.
  `scan` writes `repositories.json` (URL checked against `origin`, activity class
  active/stale/docs/archived/junk, languages, Makefile, CI, manifests, env keys and hosts only), `relationships.json`
  (`library`, `http`, `kafka`, `grpc`, `ci`, `deploy` edges with evidence, confidence and a `trusted` flag at
  `--trusted-min`, default 0.8; unresolved links are listed, not guessed), `guide-applicability.json` (declarative rules in `tools/repo-scan/applicability.json` with
  real workflow and rule ids, separate task routing hints) and `graph.mmd`. `--write-repo-artifacts` writes
  `.agentic/` files into each repository and git-excludes them. `gate-propose` builds `.agent/gate.json` candidates
  without running code; `gate-verify` runs them only in named repositories. `llm` adds an assessment through
  `claude -p` or an OpenAI-compatible LiteLLM endpoint, cached by HEAD sha. New targets `make repo-scan` and
  `make test-repo-scan` (part of `make test`). See docs/repo-scan.md.
- Lean + JEV: JEV no longer forces the `team` profile. With `--profile lean` (the default), JEV makes one
  workflow call per session and adds a short checklist hint for the chosen workflow. The native main session
  performs the steps and starts subagents only where the core rules ask; spawn hooks still route the models of
  `explorer`, `reviewer`, and native agents. A `native` answer adds no context. Lean keeps the Codex thread
  default and the helpers' reasoning effort. `team` + JEV is unchanged, and projects that saved `team`, or
  that have JEV but no saved profile, stay on `team`. A new `--enable-jev` install without `--profile` is now `lean`.
- SDLC benchmark: arms `lean-jev`, `team`, and `team-jev`; `--reps` with a seeded random order; one stable
  project per host and arm (Codex trusts hooks per path), with a copy per cell for regrading; host crashes
  and missing JEV records count as `harness_error`, not as failures; output tokens, API-equivalent cost from
  `tests/bench/prices.json`, cost per accepted task, Wilson intervals, and `summary.json`. New tasks T6
  (multi-module bugfix) and T7 (multi-module feature with an all-or-nothing edge case). `--effort codex=<level>`
  sets the Codex coordinator effort. OpenCode JEV routing stays on the coordinator's provider, so one cell never
  mixes providers. A routed model without a price leaves the cost empty instead of borrowing the coordinator's price.
- Benchmark round 4 (252 cells, 3 reps, docs/agentic-v2-lean/results.md): Lean + JEV matches lean on success,
  costs 1.02 × lean per accepted task on Claude, 1.12 × on OpenCode, and 1.43 × on Codex, where JEV routed helper
  spawns to a frontier model. It stays opt-in; no savings are claimed.
- README tagline: native agents by default; workflows, helper agents and model routing only when the task needs them.
- Docs: orchestration research (docs/agentic-orchestration-research/): mechanism map, measured loss sources from
  round 4 raw cells, host constraints, target architecture, prioritized plan, and comparison designs.

## v2.0.0

Breaking: the default install is now the `lean` profile. See UPGRADE.md, "Migrating to v2.0.0".

- Always-on context drops by about 84% per host (backend + general: Claude 12.2k → 1.9k, Codex 9.4k → 1.5k, OpenCode 10.8k → 1.8k estimated tokens). The root `AGENTS.md` becomes a short core: load on demand, scale the process to the task, an evidence-based definition of done, and git basics. The core reads a rule or skill only when the task touches its subject, forbids an explorer subagent (ours or the host's native one) for code you can list with one command, and bumps the version only for a completed feature; a bugfix updates `CHANGELOG.md` only.
- General and backend rules are path-scoped (`paths:`) or `trigger: manual`. `.claude/rules/` gets only always-on and scoped rules. Spec `AGENTS.md` files no longer list rules; the workflows and skills that need a rule link it.
- New `--profile lean|team`. `lean` (default) installs only the `explorer` and `reviewer` subagents and keeps the native main session. `team` keeps the v1 role team; JEV always uses `team`.
- New quality gate, on by default (`--disable-gate` to remove): a Stop hook runs `make test`/`make lint` when files changed and asks once for a CHANGELOG entry; a PreToolUse guard denies secret files, force pushes, and recursive deletes outside the project. One runtime (`.agent/gate/gate.py`) serves Claude Code, Codex, and OpenCode (plugin).
- Codex skills install to `.agents/skills`, where Codex discovers them. The Codex "always use a subagent" override installs only in `team`.
- Installed workflows drop the generated mermaid diagram. `develop-feature` and Claude command wrappers delegate per role only in `team`.
- New measurement tools: `make context-budget` (offline always-on estimate) and an SDLC benchmark (`make bench*`: plain vs v1 vs lean, five graded tasks including the red-lint trap T5, self-tested graders; the report shows full input tokens next to uncached). Results: docs/agentic-v2-lean/.
- Install on Windows: rule front matter and workflow diagrams parse from CRLF checkouts, so manual rules no longer land in `.claude/rules/`.
- Upgrade on Windows: manifest-owned files in nested folders (for example `.agent/workflows/*.md`) are no longer treated as user files, so a sync no longer removes and recreates them.
- Operational: Codex requires `/hooks` trust for the new gate hooks in each project.
- Benchmark, pilot, and blackbox scripts no longer pass `--no-daemon` to Codex; Codex CLI 0.153 rejects the flag.
- Codex in `lean`: Codex memories stay off (they added about 1.8k tokens of cross-project memory to every request; `team` keeps them), and the `explorer` and `reviewer` agents inherit the session model instead of pinning models the account may not serve.
- The core asks for a reviewer subagent only after a diff that spans several modules; a feature in one module needs none.

## v1.6.0

- Shell permission operands resolve from the actual cwd; unknown cwd retains native approval. Preserve secret, symlink and allowed-root boundaries.
- Capability tiers come from explicit maps and candidate-validated overrides, never price rank; unknown costs remain unknown. Pins, provider filters and role-default fallback stay in force.
- Existing `jev on` is an explicit new-task boundary. Task generations isolate cached decisions, approval history, prepared spawns and review packets; late answers cannot restore a reset task. Cached allow rechecks path boundaries.
- Codex gains a local `--prepare-spawn` interface using open goal/scope/complexity before encryption, with idempotent expiring decisions and separate recommended/submitted/observed evidence. The response has one callable `spawn` object (`agent_type`, `jev_<hex>` task name, model unless pinned, `fork_turns=none`), so restricted profiles keep their policy and still correlate. A denied ticket falls back once to native role defaults and is logged as `recommendation_discarded`. Child observations bind through the host transcript of the exact thread. List-valued metadata is joined; wrong types return `prepared_metadata_invalid`. Live native proof: recommended, submitted and observed model matched.
- REVIEW_PIPELINE adds per-agent/model token tables, provenance, partial totals and separate JEV usage; manual acceptance remains last. No savings are inferred.
- Comparative pilot (39 cells, 3 hosts): plain agents were cheapest on small tasks; see docs/jev-integration/epic/pilot_results.md. New tools: `scripts/pilot_jev.py`, `scripts/render_coverage_scorecard.py`, a real-TUI `scripts/generate_how_to_use_agentic_gif.py`.
- README rewritten for a non-specialist audience; technical details moved to docs/agentic-reference.md.
- Candidate release: not yet published. Re-run upgrade to install the updated runtime; coordinators must start a new task after upgrade so the new spawn contract is injected. See docs/jev-integration/epic/.

## v1.5.0

JEV now decides once per session and spends fewer calls; review reports end with manual acceptance commands. Requirements: `docs/jev-integration/session-gate/README.md`.

- JEV session gate (all hosts). Only the first root prompt of a session asks the workflow question. A selected workflow keeps JEV on; `native`, low confidence or an error turns JEV off for the rest of the session (`session_off`); `clarify` asks again on the next prompt. Later prompts make no call and stay bound to the first task (`session_follow_up`), so answers such as «да» or «как отработал JEV» no longer open a new task or move spawns and review packets to it. A later prompt that names a workflow (`/develop-feature`) starts a new task without a call. In an off session, spawns still get the role default without a call.
- Manual switch: `/jev off`, `/jev on`, `/jev status` per session, with no JEV call. Install adds `.claude/commands/jev.md` and `.opencode/commands/jev.md`; in Codex type `jev off` if the TUI rejects the slash command. Claude Code and Codex hooks block the switch prompt, so it costs no model turn; OpenCode answers with one line. `/jev on` restarts workflow selection.
- Model threshold default is now 0.6 (workflow and permission stay 0.9). Below it, the role default from the installed profile applies.
- Claude in an install with Codex: `model-defaults.json` gains `hosts.claude` with the Claude profile roles and tiers. Before, the Codex ids gave Claude no alias, and low-confidence spawns inherited the coordinator's model (often opus).
- Removed fields that were always empty: `usage.cost_usd` (records now keep `input_tokens` and `output_tokens`), observation `requested_model`, and the `AGENTIC_JEV_BUDGET_FILE` ledger that booked a fixed $0.02 guess per call.
- Blackbox: the prompt is «разработай простой калькулятор на Python в одном файле», at most three prompts and 8 minutes per host (was 20 minutes), and a new `follow_up_without_jev_call` check. `results.json` reports `jev_calls`, `jev_input_tokens` and `follow_up_prompts` instead of `jev_reported_cost_usd`.
- Post-task review: `summary.md` and the final response end with a `Manual acceptance` section: copy-paste commands from the project root, the expected result of each, manual steps and cleanup. Commands not run during delivery are marked `not run`.
- Migration: reinstall the target project to get the new runtime, `hosts.claude` and the `jev.md` commands. Hook entries are unchanged, so Codex needs no new `/hooks` review. Remove `AGENTIC_JEV_BUDGET_FILE` from local scripts. Custom `settings.jev.thresholds.model` values are kept; remove them to use the new 0.6 default. Old `context-*.json` files without `jev` count as on.

## v1.4.1

Bug-fix release for 1.4.0. It fixes the JEV questions, which caused most JEV fallbacks, and the Telegram "done" mark.

- JEV questions rework (all hosts). In the reference run only 2 of 11 answers were applied; the questions caused most fallbacks.
  - Workflow question: options come from `type: workflow` files and show description, inputs → outputs, roles and the new `selection.use-when`; the general workflow is marked `GENERAL.`. New options `native` (`fallback/native_request`) and `clarify` (`fallback/clarification_needed`) keep native behaviour. State has the original request, installed areas and a bounded repository snapshot instead of the catalog.
  - Model question: JEV picks a tier (`fast` / `balanced` / `frontier` / `clarify`) for the assignment; the hook maps it to a model (Claude haiku/sonnet/opus, Codex `extensions/codex/model-tiers.json`, OpenCode by catalog price). The session model is no longer sent or used. `clarify`, low confidence, an API error or `no_tier_routing` apply the role default on Codex, OpenCode and Claude (`model_source: role_default`, was `profile_default`).
  - Permission question: asked only for requests inside the automatic boundary; others are not sent to JEV (`not_auto_allow_eligible`, native host decision). State has path and command metadata only (no file content, no full command, no outside path: `[outside project]`, `secret_like`), the requesting role when it is installed, and the last 10 applied decisions.
  - Redaction no longer corrupts identifiers such as `tests_and_review_evidence`, `parts_inventory_service` or `task-ask-me`: token patterns match only at a token start. `ts_` tokens need a digit; `sk-` (including `sk-proj-`, `sk-ant-`) and `jv_live_` tokens need a digit or 20+ characters. GitHub (`ghp_`…), AWS access key ids (`AKIA`…) and Slack (`xox?-`) tokens are now redacted too.
  - Spawn records label agents like observations: an installed role in `agent`, otherwise `agent: null` and `native_agent_type`. `scripts/blackbox_jev.py` pairs spawns and observations by either label, so native helpers such as `Explore` count.
  - Instructions no longer contain test-case wording. Requests are sent as UTF-8; a Cyrillic prompt no longer inflates the 32 KiB budget about six times.
  - New `settings.jev.thresholds.{workflow,model,permission}` (valid range 0.5–1, default 0.9). Reinstall keeps `thresholds`, `lightweight_model` and `tiers`.
  - Audit records gain `decision`, `threshold`, `applied`, `outcome`, and for spawns `tier` and `model_source`. Observations of non-role subagents (for example `Explore`) have `agent: null`.
  - The runtime is split into `hook.py`, `questions.py`, `routing.py`, `adapters.py` and `api.py`; all are installed to `.agent/jev/`. A partial runtime (including a missing `api.py`) falls back with `runtime_incomplete` and writes an identifier-only record.
  - OpenCode model routing now works without catalog prices (OpenAI oauth reports `cost: []`). A shipped tier map, installed as `.agent/jev/opencode-model-tiers.json`, gives `openai/gpt-6-luna` / `openai/gpt-6.1-sol` / `openai/gpt-6-astra`, filtered to the host catalog and to one provider (`cost_source: tier_map`); a role default on a provider without a map entry gets no map tiers. Complete, distinct prices still win (`catalog_price`). The plugin adds the map models to the spawn pool.
  - OpenCode role defaults are resolved in the hook: a profile model in the catalog wins (`role_default_source: profile`); otherwise the role's tier from the map applies (`role_tier`; `balanced` for product-owner, team-lead, developer, devops-engineer; `fast` for qa, analyst, pm and the reviewers). A default install therefore gets a role default for every installed role. Spawn records gain `cost_source` and `role_default_source`.
  - `instruction-reviewer` without prices or a lightweight model gets the `fast` tier (`tier_fast_price_unknown`).
  - Codex: a spawn with an encrypted assignment is no longer sent to JEV; it gets `fallback/assignment_unavailable` and the role default (every such call had answered `clarify`). The Codex `qa` default is now `gpt-6-luna` (`fast`; `gpt-6-terra` is not in the Codex catalog).
  - The OpenCode `openai` profile now uses only catalog ids with the `openai/` prefix: `developer` → `openai/gpt-6.1-sol`, fallbacks `openai/gpt-6-astra`, `small_model` → `openai/gpt-6-luna`. A content test checks shipped ids against frozen host catalogs.
  - `scripts/blackbox_jev.py` resolves `--run-dir` to an absolute path.
- Migration: `.agent/jev/model-defaults.json` is now `{"version": 2, "roles": {...}, "tiers": {...}}`; reinstall rewrites it, and the hook still reads the old flat file (roles only, no tier routing). Every `areas/**/workflows/*.md` needs a `selection` block (`make lint-content` enforces it); see `CONTRIBUTING.md`. Old `event-*.json` records stay valid; new records use a versioned identity, so an event is not served from a pre-rework record.
- Operational (OpenCode JEV): reinstall to get `.agent/jev/opencode-model-tiers.json`; without it the hook keeps the price-only behaviour. Users with a custom OpenCode profile keep their explicit catalog models as role defaults; a profile model that is not in the catalog is replaced by the role's tier model. Restart OpenCode after the reinstall: the plugin reads the tier map once, at setup.
- Telegram header (all hosts): a second line `🤖 <agent> · <model>` names the main-session agent and the model of the last answer, from local host data. `✅ Задача завершена` is now sent once, on the final turn: the coordinator's turns that leave subagents or background tasks running become `💬 Промежуточный ответ`. When the evidence is unclear, the turn is interim. The new helper `.agent/notify/telegram_turn.py` is installed and removed with `telegram.py`; reinstall to get it (without it, every message is interim). The transcript scan runs only in the detached sender. See `docs/notifications`.

## v1.4.0

- Claude Code now matches OpenCode and Codex. Install writes `.claude/rules`, `.claude/skills`, one `.claude/commands/<workflow>.md` wrapper per workflow, `.claude/CLAUDE.md` with `@AGENTS.md` and `@MEMORY.md` imports, and an ownership-tracked `.claude/settings.json` (`agent: product-owner`, approved `.mcp.json` servers, hooks).
- Claude model profiles: the default `anthropic` profile pins `opus`, `sonnet` or `haiku` per role. Use `--claude-profile none` to inherit the session model. Role agents now declare `tools:`, and both post-task reviewers are read-only.
- JEV native hooks for Claude Code: workflow context, alias-only model routing through the Agent tool, permission decisions, and the reviewer packet. See `docs/jev-integration`.
- Fixed Claude JEV model routing: subagent hand-backs and task notifications no longer replace the original request (before, most spawns after the first fell back to the session model). `AskUserQuestion` and `ExitPlanMode` are no longer sent to JEV as permissions. The session model is now read from the transcript and settings instead of an assumed `sonnet`. Without a confident JEV answer, a Claude subagent now gets its role's model from the Claude profile (for example `developer` → `sonnet`) instead of inheriting the session model, which was often `opus`.
- Telegram notifications for Claude Code and Codex through native hooks (`Stop`, plus waiting-for-input events), using one shared runtime, `.agent/notify/telegram.py`. New flags: `--enable-telegram` and `--disable-telegram`. Credentials stay in `~/.config/agentic/config.json`. See `docs/notifications`.
- OpenCode Telegram plugin rewritten for the OpenCode V2 plugin API (V2 did not load the old plugin). It now also reports waiting for input (`permission.asked`, `question.asked`), skips subagent sessions, and sends through the shared runtime.
- Telegram messages on all hosts render agent Markdown as Telegram HTML (code, bold, links, lists, tables as monospace blocks) and fall back to plain text when Telegram rejects the markup. The header names the project and host; the `📊 +0 -0` line is gone.
- Upgrade removes `telegram-notification` and `agent-model-mapper` from the `opencode.json` `plugin` array: they are local plugins, and OpenCode V2 tried to install them from npm (404).
- SDLC roster on all hosts: product-owner → team-lead → developer → qa → optional devops-engineer → post-task review. `pm` and `analyst` are optional. OpenCode `permission.task` now allows devops-engineer, and allows the reviewers from every coordinator. The reviewers are denied edit and bash.
- **Role renames (migration):** `designer` → `analyst` (system analyst), `instruction_reviewer` → `instruction-reviewer`, `memory_curator` → `memory-curator`. Install and upgrade remove unmodified old role files and old OpenCode role keys. Edited files are kept, with a warning. The JEV runtime accepts both spellings.
- All 98 skills now carry valid `name` and `description` frontmatter, and `lint_prompts.py --strict` enforces it. Added `make blackbox-claude`, which runs a real Claude CLI with JEV, a fake Telegram API, and checks that agents, commands, skills and rules load. Added `make test-notify`.
- Blackbox: one bounded approval follow-up on every host, Telegram check on every host, `BLACKBOX_CODEX_SANDBOX` for hosts that block bubblewrap, OpenCode default model `openai/gpt-6-luna`, and operator-spelling dialects in the calculator probe.
- Operational: Python 3.10+ is required when JEV or Telegram is enabled (the OpenCode plugin now calls Python too). Codex Telegram hooks need a `/hooks` trust review.

## v1.3.0

- Added opt-in JEV native hooks for Codex and OpenCode V2 (2.0.28+), replacing the shared skill and workflow-specific checkpoints. Hooks select an installed workflow and an available subagent model; explicit user selections remain authoritative.
- Preserved TUI activation and masked key entry. The official TypeSafe AI server remains the default, with CLI/environment overrides for the paid test gateway.
- Permission hooks retain sandbox restrictions and native denials. Sensitive or unbounded operations require normal user approval; failures and low-confidence responses fall back to native behavior.
- Local cleansed JEV Q/A and routing evidence are retained for 30 days and included in the existing advisory review pipeline. Unknown prices or application evidence are reported explicitly.
- Added opt-in `make blackbox` checks with real local Codex/OpenCode and the calculator prompt; ordinary tests and CI do not make paid requests. Codex requires native hook trust review.
- Install/upgrade now ignore `.agentic*/` and `.review*/` directories without ignoring `.agentic.json`. Existing local review artifacts are no longer tracked.
- Fixed Windows knowledge-base path normalization for Codex model routing; bundled model defaults remain open when JEV is enabled, while user pins and explicit agent limits are preserved.
- Limited JEV model candidates to project role defaults intersected with the host catalog. Hook sources now live under each environment's `extensions/<host>/hooks/` directory.
- Root guidance requires customer approval for new repository-root files and uses an approximate 80% simplified technical writing target, preserving precision for complex material.

## v1.2.0

- Upgrade now synchronizes using the newly installed executable and supports an explicit project directory.
- Smart project upgrades adopt recognizable legacy artifacts, merge local guidance edits using generated baselines, and back up conflicts before replacing them. Fully user-owned instructions are preserved with a manual-integration report.
- Added `upgrade --force` to rebuild recognized Agentic artifacts without prompts, replaying manifest settings or falling back to `default + software.general` with optional integrations off.
- Project updates are staged, backed up privately under `.agentic-backups/`, and restored on application failures. Shared configurations retain unrelated fields; global settings are preserved.
- Manifest v2 remains compatible with v1. The first upgrade of customized v1 instructions without a baseline replaces them with backup. Exclude backups from source control; they can contain project credentials.
- Fixed Windows release ZIP extraction and added executable validation before binary replacement.

## v1.1.0

- Added automatic, compact instruction and documentation/memory reviews after successful top-level delivery in six core SDLC workflows, across Claude, Codex, OpenCode, and existing Gemini profiles.
- Installed a shared on-demand REVIEW_PIPELINE.md protocol with read-only specialists, advisory recommendations, bounded evidence/searches, and non-blocking failure reporting.
- Preserved user-modified managed guidance on upgrades; review hooks or profiles skipped by managed-file protection must be reconciled manually. No memory migration or automatic recommendation application is performed.

## v1.0.0

- Persisted Context7 API-key mode in project manifests so upgrades do not repeat interactive prompts.
- Applied a 30-second default timeout to MemPalace operations, including upgrade graph refresh.
- Removed the obsolete `--install-fzf` option and its report output.
- Fixed the bootstrap installer cleanup trap so successful installs exit with status 0 under Bash `set -u`.

## v0.7.0

- Rewrote the `agentic` CLI from Bash (5598 lines) to Rust: a single self-contained cross-platform binary with the knowledge base (`areas/`, `extensions/`, root guidance files) embedded at build time.
- Removed all runtime dependencies: `git`, `curl`, `jq`, `python3` (for core flows), `fzf`, `sed`/`awk`, and `shasum` are no longer required. `python3`/`pip` are checked only when the optional MemPalace integration is enabled.
- Replaced the fzf-based TUI with a fullscreen ratatui wizard preserving the exact linear flow: theme → project directory → agent OS multi-select → MCP servers (with `[x]` detection of already-configured servers) → areas → per-area specializations → install.
- `agentic upgrade` now downloads the latest release binary from GitHub Releases and atomically self-replaces, then re-syncs the managed project in the current directory (replay install + MemPalace graph refresh).
- New `install` bootstrap script downloads platform binaries (linux x86_64/aarch64 musl, macOS Intel/ARM) from GitHub Releases; Windows x86_64 binaries are published as zip assets.
- Preserved 100% of the install pipeline semantics: manifest idempotency, managed-file protection (unmanaged/user-modified/config skips), marker injection with `created_by` preservation, MCP registry and per-agent config writers, OpenCode plugins/profiles/agent-model-mapper, codex TOML editing, doctor smoke checks with fatal-pattern classification.
- Fixed an upstream validation bug: the documented `default` agent OS is now accepted by `--agent-os` validation.
- Reworked the npm distribution: `@jetrabbits/agentic` is now a thin Node launcher that downloads the platform binary for the matching release tag from GitHub Releases on first run (per-version cache in `~/.cache/agentic-npm/`); publishing runs on GitHub Release publication with a Cargo/npm/tag version-sync gate. Removed the bash e2e suite; testing is now `cargo test` (unit + integration + real-run blackbox e2e with fake agent binaries) with an enforced 80% line-coverage gate (`make test-coverage`).
- Added CI (`ci.yml`: fmt/clippy/tests on linux+macos+windows + coverage gate) and release automation (`release.yml`: 5-target build matrix publishing `agentic-<arch>-<os>` assets with SHA256SUMS).

## v0.6.3

- Added a top-level `agent` field to every workflow frontmatter, matching `execution.initiator`, and updated the workflow template to preserve the contract for newly created workflows.

## v0.6.2

- Simplified the static docs site header by removing the install command block and shortened sidebar workflow labels by dropping the leading slash from triggers.

## v0.6.1

- Improved the static docs site navigation with compact expandable devops/software sections, nested area menus, active workflow state, independent sidebar/content scrolling, and a full-width search field under the install command.

## v0.6.0

- Added area-level `AGENTS.md` indices for `areas/devops/` and `areas/software/` with spec selection, cross-cutting constraints, and a global workflow trigger registry.
- Renamed colliding workflow triggers: full-stack `/develop-feature` → `/develop-feature-fullstack`, full-stack `/debug-issue` → `/debug-issue-fullstack`, platform `/incident-response` → `/service-incident` (devops/sre keeps `/incident-response`; backend keeps `/develop-feature` and `/debug-issue`). Update any saved prompts that used the old full-stack/platform commands.
- Extended the workflow template contract: `devops-engineer` is now a standard role; every loop/retry must state a maximum iteration count and an escalation path; cross-workflow trigger chains must be acyclic or carry a circuit breaker; every workflow Exit ends with an explicit `Next: /trigger` or `Next: terminal` handoff.
- Bounded all previously unbounded fix/retest, review, and mitigation loops across devops and software workflows, and added circuit breakers to the backup-verify ↔ db-incident, crash-triage ↔ store-submission, smoke-test ↔ deploy-production, and mlops incident→retrain→redeploy cycles.
- Added the missing rollback failure path to `/secret-rotation` (previous credential retained until the new one is verified).
- Standardized completion contracts: delivery workflows end with docs + CHANGELOG + version updates; incident workflows file root causes at `docs/incidents/<date>-<slug>-root-cause.md` (replacing wiki/ticket/`.data`/`.mlops`/`.security` destinations).
- Normalized workflow role hygiene repo-wide: initiators declared in their own roles list, no undeclared or unused step roles, no parenthetical role annotations, and named handoff artifacts in step Inputs.
- Regenerated workflow diagrams, the docs site catalog, and area quality reports (net −102 quality warnings).

## v0.5.3
- Isolated install-time OpenCode doctor runs into a temporary XDG home so doctor no longer reuses or pollutes the user's persistent OpenCode session database.
- Extended doctor e2e coverage to assert isolated OpenCode HOME/XDG paths and prevent `opencode.db` leaks into the caller home.

## v0.5.2
- Updated Codex MCP config generation so selected network-backed MCPs enable project sandbox network access, use non-interactive `npx -y` startup, and include startup/tool timeouts for reliable first-run startup.
- Extended deterministic MCP and doctor e2e coverage for all selected Codex MCP entries.

## v0.5.1
- Moved OpenCode Telegram notification credentials to `$HOME/.config/agentic/config.json` and added interactive reuse of saved credentials.
- Kept project `.agentic.json` limited to Telegram enablement so project manifests no longer store raw Telegram secrets.

## v0.5.0
- Fixed skill and rule dependencies within workflows

## v0.4.0

- Fixed OpenCode MCP config generation to use top-level `mcp` entries and migrate/remove legacy `mcpServers` from generated OpenCode configs.
- Added readable OpenCode menu labels for Telegram notifications and agent model mapping while preserving existing internal ids.
- Added committed OpenCode model profiles for OpenAI and GitHub Copilot under `extensions/opencode/profiles`.
- Added OpenCode profile choices to the optional OpenCode menu with manifest persistence and MCP-safe config merging.
- Renamed generated Docker MCP server entries from `MCP_DOCKER` to `docker`.
- Added non-fatal local prerequisite warnings for selected Kubernetes and Docker MCP integrations.
- Removed the macOS bash 3.2 warning and added compatibility handling for older bash empty-array behavior.
- Extended deterministic e2e coverage for all-MCP doctor setup, OpenCode MCP migration, OpenCode profiles, readable menu labels, and bash 3 compatibility.

## v0.3.4

- Enabled Codex project memories by generating `.codex/config.toml` with `[features] memories = true` whenever Codex is selected.

## v0.3.3

- Updated MemPalace project initialization to pipe explicit confirmation (`echo "Y" | mempalace init ...`) for non-interactive setup robustness.
- Removed `agent-model-mapper` from OpenCode plugin registration.
- Deleted obsolete OpenCode plugin source `extensions/opencode/plugins/agent-model-mapper.ts`.

## v0.3.2

- Added optional post-task specialist agents `instruction_reviewer` and `memory_curator` outside the mandatory SDLC role matrix.
- Added review pipeline guidance, `.reviews/<task-id>/` output conventions, and documented example instruction/memory review reports.
- Registered the new specialists in OpenCode role configuration and extended deterministic install/model-mapper coverage.

## v0.3.1

- Added project-level OpenCode plugin settings in `.agentic.json`, including Telegram `botToken` and `chatId` when `telegram-notification` is enabled.
- Renamed the OpenCode optional plugin menu entry to `telegram-notification` while preserving the old `telegram-opencode-notifier` alias for compatibility.
- Changed `telegram-notification` runtime credentials to read from the target project's `.agentic.json` instead of Telegram environment variables.
- Removed Telegram message formatting entirely: notifications are sent as plain text without `parse_mode`, MarkdownV2 escaping, or markdown-to-Telegram conversion.
- Added interactive Context7 key mode selection with English menu entries for keyless setup or entering `CONTEXT7_API_KEY`.
- Removed the post-install Context7 "add API key later" path/example guidance because key selection now happens during setup.
- Extended `agent-model-mapper` model discovery to include active providers from `~/.local/share/opencode/auth.json` and non-deprecated models from `~/.cache/opencode/models.json`.
- Added a Confirm/Cancel save step after OpenCode role model selection before writing `.opencode/opencode.json`.
- Preserved OpenCode plugin settings across manifest replay/re-install so automated sync does not prompt again or lose project-level credentials.
- Updated OpenCode, Context7, Telegram, and lifecycle docs plus deterministic e2e coverage for the new configuration flow.

## v0.3.0

- Added per-agent doctor timeouts with elapsed-time and exit-status logging while keeping install non-fatal.
- Replaced the OpenCode model checker with `agent-model-mapper` for explicit role-to-model mapping.
- Moved `agent-model-mapper` prompts to install time so OpenCode startup stays non-blocking.
- Removed the interactive Context7 API-key prompt and made OpenCode MemPalace project initialization optional/manual.
- Changed Telegram notifications to read credentials from environment variables only and avoid logging secrets.
- Added traced shell coverage tooling with a 90% `agentic` line coverage gate.
- Added deterministic OpenCode plugin, Telegram, and doctor timeout continuation tests.
- Added real Codex, OpenCode, and Telegram blackbox scenarios to normal `make test`.

## v0.2.0

- Added `agentic --version` and version display in CLI/TUI output.
- Added post-install doctor smoke checks for selected real agent targets.
- Added timestamped install logging with a mirrored `/tmp/agentic-*` file.
- Added install/TUI runtime requirements checks for Python, pip, and managed-file hashing tools.
- Changed generated MemPalace MCP configs to call `mempalace-mcp` without arguments.
- Added opt-in real-agent doctor E2E coverage.
- Added version metadata for generated Agentic markers while preserving the GitHub repository link.
- Kept schema-sensitive agent configuration files free of Agentic marker metadata.
