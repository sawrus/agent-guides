---
covers:
  - actions/gate/**
  - ci/gitlab/**
  - src/gate.rs
  - extensions/codex/hooks/gate/gate.py
  - install
---

# Quality gate in CI

The [quality gate](agentic-v2-lean/README.md#quality-gate) runs from local host hooks when an agent stops. Some
changes never pass through those hooks: pull requests from background agents (Copilot coding agent, Codex cloud,
the Claude GitHub Action) and from people. CI mode runs the same gate on a pull request (GitHub) or merge request
(GitLab), so a team can make it a required check.

## What it does

`agentic gate --ci` runs the gate runtime that is embedded in the binary. It is the same file that the hooks run
(`.agent/gate/gate.py`), so the local gate and the CI gate use the same settings and rules. The command:

1. Finds the base ref and computes the merge base of the base ref and `HEAD`.
2. Takes the changed files of the diff from the merge base to `HEAD` (committed changes only; a rename counts as a
   delete and an add; `.agentic/`, `.git/`, `.reviews/` paths are ignored). When the project is a subdirectory of
   the repository (`--project-dir`, `working-directory`), the diff holds only the files in that directory, and all
   paths in the record are relative to it.
3. Checks the diff for secrets (see [Secret checks](#secret-checks)).
4. Runs the check commands when the diff has changes.
5. Applies the CHANGELOG rule: when source files changed and `CHANGELOG.md` exists, the diff must add a non-empty
   line to it. Source files are all files except `tests/`, `test/`, `docs/`, `doc/`, `test_*`, `*_test.*`, `*.md`,
   and `CHANGELOG*`, the same rule as the Stop hook.
6. Applies docs coverage, when `.agent/gate.json` asks for it (see [Docs coverage](#docs-coverage)).
7. Writes the JSON record, prints a markdown summary, and exits.

Requirements on the runner: `git`, and Python 3.9 or newer as `python3` (`python` on Windows). The checkout needs
the base branch and enough history for the merge base.

```bash
agentic gate --ci [--base <ref>] [--format markdown|json] [--out <path>] [--command <cmd>]... [--project-dir <dir>]
```

| Option | Meaning |
|---|---|
| `--ci` | Required. Runs CI mode. |
| `--base <ref>` | Base ref of the diff. Default: from the CI environment (below), then `origin/HEAD`. |
| `--format` | Standard output: `markdown` (default) or `json` (the record). |
| `--out <path>` | Record path. Default: `.agentic/gate/last.json` in the project. |
| `--command <cmd>` | A check command; repeat it for more. It replaces the commands from `.agent/gate.json`. |
| `--project-dir <dir>` | Project directory. Default: the current directory. |

Base ref from the environment:

| CI | Detected by | Base ref |
|---|---|---|
| GitHub Actions | `GITHUB_ACTIONS=true` | `origin/$GITHUB_BASE_REF` (pull request events) |
| GitLab CI | `GITLAB_CI=true` | `$CI_MERGE_REQUEST_DIFF_BASE_SHA`, then `origin/$CI_MERGE_REQUEST_TARGET_BRANCH_NAME` |

Other events, such as GitHub `push` or `workflow_dispatch` runs and GitLab branch pipelines, have no target
branch. There the gate falls back to `origin/HEAD`, which is usually the same commit as `HEAD` on the default
branch. Give an explicit base for those runs: `--base`, or the action input `base:` (for example
`base: ${{ github.event.before }}` on `push`).

When `GITHUB_STEP_SUMMARY` is set, the command also appends the markdown summary to the job summary. The check
commands get the merge base sha in `AGENTIC_GATE_BASE`, for example for `make check-docs-coverage
BASE=$AGENTIC_GATE_BASE`.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Accepted (`reason_code` is `checks_passed` or `no_changes`). |
| `1` | Not accepted. The record and the summary give the reason. |
| `2` | Setup error: not a git checkout, the base ref is missing, no merge base (shallow clone), Python is missing, or a bad option. No record is written. |

## Settings

CI mode reads the same `.agent/gate.json` as the hooks. Keys that CI mode uses:

| Key | Default | Meaning |
|---|---|---|
| `commands` | `make test`, `make lint` when the Makefile has them | Check commands, shared with the Stop hook. |
| `changelog` | `true` | The CHANGELOG rule. |
| `ci.commands` | `commands` | Check commands for CI mode only. `[]` runs no checks, for example when other CI jobs run the tests. |
| `ci.secret_ignore` | `[]` | Globs of paths that the secret checks skip, for example `["tests/fixtures/**"]`. |
| `docs_coverage` | off | `"warn"` or `"block"` turns on [docs coverage](#docs-coverage). |
| `docs_exclude` | `[]` | Globs of paths that docs coverage does not count as code. |

Example:

```json
{"commands": ["make test", "make lint"], "changelog": true,
 "ci": {"commands": ["make lint"], "secret_ignore": ["tests/fixtures/**"]},
 "docs_coverage": "block", "docs_exclude": ["README.md", "Cargo.lock"]}
```

`--command` replaces `ci.commands` and `commands`.

## Secret checks

The gate checks the diff, not the whole repository:

- An added file whose name usually holds secrets: `.env` and `.env.*` (except `.env.example`, `.env.sample`,
  `.env.template`), `id_rsa`, `id_ed25519`, and `*.pem`. This is the rule of the local guard.
- An added line that looks like a private key block header, an AWS access key id, a GitHub token (classic or
  fine-grained), a GitLab personal access token, or a Slack token.

A finding names the file and the line. It never copies the value into the record or the summary. A secret in a
commit stays in the git history: rotate it, then remove it from the branch.

## Docs coverage

With `"docs_coverage": "warn"` or `"block"`, the gate applies DOC-4 of the [regulation](regulation.md#3-docs-layout-and-coverage):
every changed code path must match a `covers:` glob of a docs page under `docs/` that changed in the same diff.
Code paths are all changed files except `docs/`, tests, CI config, `CHANGELOG.md`, and `docs_exclude`. A file is
exempt when every commit of the range that touches it has the trailer `Docs-Not-Needed: <reason>`. `warn` adds
findings and keeps the change accepted. `block` makes the change not accepted (`docs_missing`).

## GitHub Actions

The composite action `actions/gate` installs agentic with the npm launcher (`npx @jetrabbits/agentic@<version>`).
The launcher downloads the release binary and checks it against the release `SHA256SUMS`. Then the action runs
`agentic gate --ci` and uploads the record as an artifact.

```yaml
name: Agentic gate
on:
  pull_request:

jobs:
  agentic-gate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      # Set up the project toolchain here, so that the check commands can run.
      - uses: sawrus/agent-guides/actions/gate@v17.2.0
        with:
          version: 17.2.0
```

| Input | Default | Meaning |
|---|---|---|
| `version` | `latest` | npm version of `@jetrabbits/agentic`. Pin it to the action tag. |
| `agentic-bin` | empty | Path to an agentic binary on the runner. When set, the action installs nothing. |
| `base` | empty | `--base`. Empty: `origin/<base branch>`. |
| `commands` | empty | Check commands, one per line (`--command`). Empty: the project config. |
| `working-directory` | `.` | Project directory. |
| `artifact-name` | `agentic-gate-record` | Artifact name of the record. Empty skips the upload. |
| `fail` | `true` | `false` keeps the step green when the change is not accepted. A setup error always fails. |

Outputs: `accepted` (`true` or `false`), `reason-code`, `record` (path of the JSON file), `exit-code`.

The action fetches the base branch and the full history when the checkout is shallow, but `fetch-depth: 0` is
faster and clearer. It needs Node.js for the launcher (the action sets up Node 22 when `agentic-bin` is empty) and
Python 3.

Make it a required check: in the repository settings, open **Rules** (or **Branches**, branch protection), add a
rule for the default branch, turn on **Require status checks to pass**, and add the job name (`agentic-gate`).

## GitLab CI

The template `ci/gitlab/agentic-gate.yml` adds the job `agentic-gate` to merge request pipelines. The job installs
agentic with the [install script](../install), which checks the archive against the release `SHA256SUMS`. It runs
`agentic gate --ci` and saves the record as the artifact `agentic-gate.json` (also when the job fails).

```yaml
include:
  - remote: https://raw.githubusercontent.com/sawrus/agent-guides/v17.2.0/ci/gitlab/agentic-gate.yml

agentic-gate:
  image: registry.gitlab.example.com/group/service/ci:latest
  variables:
    AGENTIC_VERSION: v17.2.0
    AGENTIC_GATE_ARGS: --command "make test"
```

| Variable | Default | Meaning |
|---|---|---|
| `AGENTIC_VERSION` | `latest` | Release to install (`v17.2.0` or newer; the install script reads it). The job fails when another version is installed. |
| `AGENTIC_GATE_ARGS` | empty | Extra arguments of `agentic gate --ci`, as shell words. |
| `AGENTIC_INSTALL_URL` | the install script on `main` | URL of the install script. Pin it to a tag, or point it to a mirror. |
| `GIT_DEPTH` | `0` | Full history, for the merge base. |

The job uses `CI_MERGE_REQUEST_DIFF_BASE_SHA` as the base. It fetches the target branch only when that commit is
missing, and a failed fetch (for example in a fork pipeline) does not fail the job.

The default image is `python:3.12` (it has `bash`, `curl`, `git`, `make`, and Python). Set `image:` to an image
with the project toolchain, plus `git`, `curl` or `wget`, `bash`, and `python3`. The job uses the `test` stage.

Make it a required check: in **Settings > Merge requests**, turn on **Pipelines must succeed**. The job is part of
the merge request pipeline, so a failed gate blocks the merge.

## Record schema

The record is one JSON object. CI mode and the Stop hook write the same schema; `mode` tells them apart. Every key
is always present (an unknown value is `null`). Version 1 adds keys to the earlier `last.json` and keeps all old
keys with their meaning. [`agentic report`](team-report.md) aggregates these records, so a change that renames or
removes a key, or changes its meaning, needs a new `schema_version`.

| Key | Type | Meaning |
|---|---|---|
| `schema_version` | integer | `1`. Records without this key are the older Stop records (version 0). |
| `record_id` | string | Random UUID of the record, new in each record. `agentic report` uses it to count a record once. Older records have none. |
| `mode` | string | `ci` or `stop`. |
| `time` | string | Local time of the runner, `YYYY-MM-DDTHH:MM:SS`, no zone (kept for compatibility). |
| `time_utc` | string | UTC time, `YYYY-MM-DDTHH:MM:SSZ`. |
| `session` | string or null | Host session id (`stop`); `null` in CI. |
| `host` | string or null | The host whose hook ran: `claude`, `codex`, `opencode`, or `copilot` (`stop`). Always `null` in CI; the guess lives in `agent` and `agent_evidence`. |
| `agent` | string or null | The agent that made the change. `stop`: the host. `ci`: a guess from evidence (see [Agent attribution](#agent-attribution-in-ci)): `claude`, `copilot`, `codex`, `cursor`, or `gemini`. `null` when nothing matches. The gate never writes `human`. |
| `agent_evidence` | array of strings | Which rules matched, for example `hook:claude`, `bot:copilot-swe-agent[bot]`, `trailer:co-authored-by:claude`, `branch:codex/`. Empty when `agent` is `null`. |
| `agentic_version` | string or null | Version of the agentic binary that ran CI mode (for example `v17.2.0`); `null` when the hook runs the installed runtime. |
| `pack_version` | string or null | `.agentic.json` `_agentic.updated_by` (the installer version of the project), or `null`. |
| `profile` | string or null | `.agentic.json` `settings.profile`, or `null`. |
| `head` | string or null | `git rev-parse HEAD`. |
| `changed` | array of strings | Changed files, first 50. |
| `changed_count` | integer | Number of changed files. |
| `checks` | array | `{command, exit, seconds, tail}` per check command; `tail` is the last 40 output lines. |
| `findings` | array | `{code, severity, message, path, line}` per problem; `severity` is `block` or `warn`; `path` and `line` may be `null`. Up to 50 per kind. |
| `passed` | boolean | No blocking finding (kept for compatibility). |
| `accepted` | boolean | `true` only for `checks_passed` and `no_changes`. |
| `reason_code` | string | See below. |
| `released` | string | `stop` only, present only when `max_blocks` let the agent stop with an open failure. |
| `ci` | object or null | CI fields below; `null` in `stop` records. |

`ci` object:

| Key | Type | Meaning |
|---|---|---|
| `provider` | string or null | `github`, `gitlab`, or `null` (another CI or a local run). |
| `base_ref` | string | The base ref that the gate used, for example `origin/main`. |
| `base_sha` | string | Merge base of `base_ref` and `HEAD`. |
| `head_sha` | string | Same as `head`. On GitHub `pull_request` events, `actions/checkout` checks out the test merge commit (`refs/pull/<n>/merge`), so this is that merge commit, not the head commit of the PR branch. |
| `change_id` | integer or null | Pull request number (GitHub) or merge request IID (GitLab). |
| `target_branch` | string or null | `GITHUB_BASE_REF` or `CI_MERGE_REQUEST_TARGET_BRANCH_NAME`. |
| `repository` | string or null | `GITHUB_REPOSITORY` or `CI_PROJECT_PATH`. |
| `run_url` | string or null | Link to the workflow run or the pipeline. |
| `actor` | string or null | `GITHUB_ACTOR` or `GITLAB_USER_LOGIN`: the account that started the run, not always the author. |

`reason_code` values. When a change has several blocking findings, the first code in this list wins:

| Code | Mode | Accepted | Meaning |
|---|---|---|---|
| `secret_added` | ci | no | A secret file or a secret-like line was added. |
| `checks_failed` | both | no | A check command exited non-zero. |
| `changelog_missing` | both | no | Source files changed without a new CHANGELOG line. |
| `docs_missing` | ci | no | Docs coverage is `block` and a changed code path has no changed docs page. |
| `max_blocks` | stop | no | The Stop hook let the agent stop with an open failure. |
| `checks_passed` | both | yes | Changes, and no blocking finding. |
| `no_changes` | both | yes | No changed files. |

### Agent attribution in CI

The CI gate cannot know who wrote a change. It looks for evidence in the pull or merge request and records it in
`agent_evidence`, so you can audit the guess. The rules, in order of priority:

1. The bot login of the pull request author (`pull_request.user.login` in the GitHub event): `Copilot` and
   `copilot-swe-agent[bot]`, `claude[bot]`, `chatgpt-codex-connector[bot]`, `cursoragent`.
2. Commit trailers in `base..HEAD`. A `Co-authored-by:` trailer counts only when it names a known agent: by email
   (`noreply@anthropic.com`, `...+Copilot@users.noreply.github.com`, `noreply@openai.com`, the Codex bot,
   `cursoragent@cursor.com`) or by an exact name (`Claude`, `Claude Opus 4.5`, `Copilot`, `Codex`, `Cursor Agent`,
   `Gemini`). A person with such a word in the name (`Claude Dupont`, `Jean-Claude`) or an address at one of
   these companies does not count. The line `Generated with [Claude Code]` also counts.
3. The source branch prefix (`GITHUB_HEAD_REF`, `CI_MERGE_REQUEST_SOURCE_BRANCH_NAME`): `copilot/`, `codex/`,
   `claude/`, `cursor/`, `gemini/`.
4. The bot login of the run actor (`GITHUB_ACTOR`, `GITLAB_USER_LOGIN`), only when the pull request author is
   unknown (no event file, or a run that is not a pull request). Evidence: `actor:<login>`. The actor pushed
   once; it is not the author, so this rule ranks last.

The first rule that matches picks `agent`. When another rule names a different agent, `agent_evidence` ends with
`conflict:<names>`. If no rule matches, `agent` stays `null`. A person is never guessed: a change without a
match is "unknown", not "human". An agent that works under a human account and leaves no trailer or branch prefix
is not found.

### Stop history

Each Stop also appends its record as one JSON line to `.agentic/gate/history.jsonl`. The file keeps the newest
1000 records and at most 1 MB. `last.json` keeps only the latest record. A line over 64 KB loses the long check
output first.

The history is best effort. A line can be lost when the file is locked (Windows) or when the stop lock was not
taken. The next write removes a leftover `history.jsonl.tmp`.

## Limits

- The gate sees committed changes only. In CI the author is a guess from evidence (see above), and `actor` is the
  account that started the run.
- The secret checks are pattern checks on added lines. They do not replace a secret scanner.
- The gate runs the check commands in the CI job. The job image needs the project toolchain.
- The Windows runner path of the action is not tested in this repository's CI.
