---
covers:
  - .github/workflows/release.yml
  - .github/workflows/ci.yml
  - bin/agentic.js
  - .github/workflows/verify-release.yml
  - .github/workflows/release-watch.yml
  - Cargo.toml
  - package.json
  - Makefile
  - plugins/agentic-gate/.claude-plugin/plugin.json
---

# Release policy

agentic uses [semantic versioning](https://semver.org): `MAJOR.MINOR.PATCH`. The version lives in `Cargo.toml`
and `package.json`. Both must match (`make check-version-sync`). The Claude Code plugin version in
`plugins/agentic-gate/.claude-plugin/plugin.json` follows it (`make check-plugin`).

Every PR bumps the version. `CHANGELOG.md` has no `## Unreleased` section. Not every version gets a tag: see
Release batching.

## Which number to bump

| Bump | When | Examples |
|---|---|---|
| MAJOR | A change that breaks existing installs or habits. Users must act or migrate. | A removed or renamed CLI flag or command. A changed default. A changed installed file layout or `.agentic.json` format that needs a migration. |
| MINOR | A new feature that is backward compatible. | A new command, flag, profile kind, tool, or opt-in hook. |
| PATCH | A fix. Also a change that does not change what agentic does: documentation, CI, tests, refactoring. | A broken hook path, a wrong default model id, a failing doctor check. A doc error, a CI job fix. |

If one PR mixes kinds, the largest kind wins. A feature with fixes is MINOR. A feature with a breaking change is
MAJOR.

## Rules

- Every PR that changes the repository bumps the version itself and adds its entries under `## vX.Y.Z` at the
  top of `CHANGELOG.md`. Do not write `## Unreleased`.
- The new version is the next one after the version on `main`. If `main` moves before the merge, rebase and take
  the next free version again.
- A breaking change adds a migration section to `UPGRADE.md`, and its CHANGELOG entry starts with `Breaking:`.

## Release batching

- Tag and publish at most one release per day.
- When several PRs merged since the last tag, tag only the newest version.
- The release notes contain all CHANGELOG sections since the last tag, newest first.
- Untagged intermediate versions are normal. Their CHANGELOG sections still ship in the next tagged release notes.
- If a release was already tagged today, tag the next batch on a later day.

## Release steps

1. In the PR: set the version in `Cargo.toml` and `package.json`, refresh `Cargo.lock` (`cargo build`), run `make plugin-sync` (sets the Claude Code plugin version and copies
   the gate runtime; `make check-plugin` fails otherwise), and add
   the `## vX.Y.Z` section to `CHANGELOG.md`.
2. Run `make test` and `make lint`. All must pass.
3. Open the PR. CI must pass on Linux, macOS, and Windows.
4. After the merge, check the batching rules. If a tag is due, tag the merge commit of the newest version
   `vX.Y.Z` and push the tag. `release.yml` builds the binaries, creates the GitHub release and starts
   `publish-npm.yml`, which publishes the npm package (it skips a version that is already on npm), then calls
   `verify-release.yml` (see Release verification). Replace the generated release notes with the CHANGELOG
   sections since the previous tag.

## npm publishing

`publish-npm.yml` publishes with npm trusted publishing (OIDC); there is no npm token to renew. The trusted
publisher of `@jetrabbits/agentic` on npmjs.com is GitHub Actions, `sawrus/agent-guides`, workflow
`publish-npm.yml`. To publish a tag again: `gh workflow run publish-npm.yml --ref vX.Y.Z -f tag=vX.Y.Z`.

## Release verification

Past failures went unnoticed: npm publishing failed for five releases, and the x86_64 binary crashed on CPUs
without AVX. After each release, `release.yml` calls `verify-release.yml` (after the `release` and `npm` jobs).
It checks what users get:

- Each asset is downloaded from the public URL `https://github.com/sawrus/agent-guides/releases/download/<tag>/`
  (not from workflow artifacts), with retries for CDN lag, and compared with `SHA256SUMS`.
- `agentic --version` must print the tag. It runs on Linux x86_64 (natively, and under `qemu-x86_64 -cpu
  Nehalem` with `agentic upgrade`), Linux aarch64 (QEMU), macOS arm64, macOS x86_64 (Rosetta; a file check when
  Rosetta is missing), and Windows.
- A job polls the npm registry (every 30 s, up to 20 min) until the `latest` tag of `@jetrabbits/agentic` equals
  the tag version. Then `npx --yes @jetrabbits/agentic@<version> --version` runs on Linux, macOS, and Windows and
  must print the tag. This tests the real npm launcher, which downloads the archive and checks it against
  `SHA256SUMS`.

Every job has `timeout-minutes` (verify 15, npm latest 25, npm launcher 10, report 5), so a hung runner ends as a
failure and not as a silent 6-hour wait.

`verify` runs whenever the release exists, even if the npm job failed; the npm check then reports that failure.
When a build, release, or npm job fails, the `report-release` job in `release.yml` opens the issue
`Release <tag> failed` with the run URL and the failed or cancelled jobs (no second issue while one is open). Both report jobs run when any needed job failed
or was cancelled (`always()` with a check of `needs.*.result`), and they do nothing when all jobs succeeded.

### Release watcher

An in-run reporter is not enough. When a build job waits for a runner and is cancelled, `report-release` can be
skipped and no issue opens. `release-watch.yml` runs after every `Release` run (`workflow_run`, completed) and
works from outside:

- For a tag run (`vX.Y.Z`) whose conclusion is not `success` (failure, cancelled, timed_out, startup_failure, and
  so on), it opens the issue `Release <tag> failed`. This is the title that `report-release` uses, so the two
  never duplicate each other. If an issue with that title is open, the watcher adds a comment instead.
- The issue body has the conclusion, the run URL, the attempt number, the failed, cancelled, or timed out jobs, and
  their failure-level annotations.
- When a run of the same tag later succeeds, the watcher comments `Re-run succeeded` and closes the open issue.
- `workflow_run` uses the file on the default branch, so a change to the watcher works only after it is merged.

Common cause: GitHub runner capacity. A job that shows "The job was not acquired by Runner of type hosted" (or
"Due to capacity constraints, jobs targeting macOS arm64 runners may experience longer queue times") has no steps and
is not a code bug. Re-run only the failed jobs: `gh run rerun <run-id> --failed`.

To need fewer scarce runners, `release.yml` builds both macOS targets (`x86_64-apple-darwin` and
`aarch64-apple-darwin`) in one `macos-latest` job. It packs both archives, and the artifact is named `apple-darwin`.
Asset names, `.sha256` files, `SHA256SUMS`, and attestation do not change. Build jobs have `timeout-minutes: 60`.

When any check fails or is cancelled, the `report` job opens the issue `Release <tag> verification failed` with
the run URL and the failed or cancelled jobs. It does not open a second issue while one with the same title is open. Close the issue after the
fix.

### Launcher check on every PR

The `npm-launcher` job in `ci.yml` (Linux and Windows) runs the current `bin/agentic.js` against the latest
published release, so a launcher bug (for example archive extraction on Windows) shows up in the PR and not after
a release. It reads the latest tag from the `releases/latest` redirect, sets the test-only variable
`AGENTIC_NPM_VERSION=<tag>` (it replaces the package version for the download URL and the cache directory), uses a
fresh `XDG_CACHE_HOME`, and requires `--version` to print the tag. On Windows the launcher extracts the zip with
`%SystemRoot%\System32\tar.exe` (bsdtar), because the first `tar` in Git Bash is GNU tar; it falls back to
PowerShell `Expand-Archive`.

To verify an existing tag again, without a rebuild:
`gh workflow run verify-release.yml --ref main -f tag=vX.Y.Z`. (`workflow_dispatch` works only for a workflow
file that is on the default branch.)
