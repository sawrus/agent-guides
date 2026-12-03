---
covers:
  - src/report.rs
---

# Team report

`agentic report` answers one question for a team lead: does the work of the agents pass the quality gate? It reads
gate records, counts them, and prints a summary. It reads local files only. It does not use the network and it
changes no file.

A record is the JSON file that the [quality gate](gate-ci.md#record-schema) writes. The gate writes one record
for each CI run and one for each local stop of an agent.

## Collect the records

The report works on a folder of record files. You can put records from many runs in one folder. The command
searches the folder and its subfolders for `*.json` files.

### GitHub

The GitHub Action uploads the record as the artifact `agentic-gate-record`. Download the artifacts of the latest
runs with the GitHub CLI:

```bash
mkdir -p records
for id in $(gh run list --workflow gate.yml --limit 50 --json databaseId --jq '.[].databaseId'); do
  gh run download "$id" --name agentic-gate-record --dir "records/run-$id" || true
done
agentic report records
```

Use the file name of your own workflow in `--workflow`. Runs without an artifact (for example expired ones) fail
the download. The `|| true` skips them.

### GitLab

The GitLab template saves the record as `agentic-gate.json` in the artifacts of the job `agentic-gate`. Download
the artifacts of the latest pipelines with the API. Use a token with the `read_api` scope.

```bash
mkdir -p records
curl --silent --fail --location --header "PRIVATE-TOKEN: $GITLAB_TOKEN" \
  --output records/main.zip \
  "https://gitlab.example.com/api/v4/projects/group%2Fservice/jobs/artifacts/main/download?job=agentic-gate"
unzip -o records/main.zip -d records/main
agentic report records
```

This call returns the artifacts of the latest successful pipeline of one branch. To cover more runs, list the
jobs with `GET /projects/:id/jobs` and download `GET /projects/:id/jobs/:job_id/artifacts` for each one.
Artifacts expire after 30 days by default.

### Local stops

The Stop hook of each developer writes `.agentic/gate/last.json`. It keeps only the last record of a project.
Collect these files from the developers if you want local data. Rename them, so that they do not overwrite each
other.

## Run the report

```bash
agentic report [<path>...] [--format markdown|json] [--since <date>] [--newest <n>]
```

| Option | Meaning |
|---|---|
| `<path>` | A record file or a folder. Repeat it for more. Default: `.agentic/gate/` of the current project. |
| `--format` | `markdown` (default) or `json`. |
| `--since <date>` | Keep records that are not older than the date: `YYYY-MM-DD` or `YYYY-MM-DDTHH:MM:SS`. The report compares it with `time_utc`, or with `time` in older records. Records without a time are dropped. |
| `--newest <n>` | Number of not accepted records to list. Default: `10`. |

Rules for the input:

- A file that is not JSON, or is JSON but not a gate record (for example `baseline.json`), is skipped with a
  warning on standard error.
- A record with an unknown `schema_version` is skipped with a warning.
- A record without `schema_version` is an older Stop record. The report reads it as well as it can.
- A path that does not exist is an error.

Exit codes: `0` for a report (also an empty one), `2` for a bad option or a missing path. The exit code does not
depend on the acceptance rate.

## What the report shows

- Totals: records, accepted, not accepted, and the acceptance rate.
- Counts by `reason_code`, by `mode` (`stop` or `ci`), by `host`, and by CI provider.
- The most frequent finding codes.
- The newest not accepted records, with the repository, the pull or merge request number, and the run URL.

A CI record has no `host`, because the gate does not know which agent made the change. These records count as
`unknown` in the host table. Only Stop records name the host.

## Example

```bash
agentic report records --since 2026-11-01 --newest 2
```

```text
# Agentic gate report

- Records: 4
- Accepted: 2
- Not accepted: 2
- Acceptance rate: 50.0%
- Skipped files: 1

## By reason

| Reason code | Records |
|---|---:|
| `checks_passed` | 2 |
| `checks_failed` | 1 |
| `secret_added` | 1 |

## By mode

| Mode | Records |
|---|---:|
| `ci` | 3 |
| `stop` | 1 |

## By host

| Host | Records |
|---|---:|
| `unknown` | 3 |
| `claude` | 1 |

## By CI provider

| Provider | Records |
|---|---:|
| `github` | 2 |
| `gitlab` | 1 |

## Top findings

| Finding code | Count |
|---|---:|
| `check_failed` | 1 |
| `secret_added` | 1 |

## Newest not accepted (up to 2)

| Time (UTC) | Reason | Mode | Where | Change | Link |
|---|---|---|---|---|---|
| 2026-11-04T09:15:00Z | `secret_added` | ci | group/service | #7 | https://gitlab.example.com/group/service/-/pipelines/55 |
| 2026-11-03T08:30:00Z | `checks_failed` | ci | acme/shop | #42 | https://example.com/acme/shop/actions/runs/102 |
```

`--format json` prints the same data as one JSON object with the keys `records`, `accepted`, `not_accepted`,
`acceptance_rate`, `skipped`, `filtered_by_since`, `by_reason_code`, `by_mode`, `by_host`, `by_ci_provider`,
`top_findings`, and `newest_not_accepted`.

## Limits

- The report counts records. A change with several CI runs counts once for each run.
- It does not remove duplicates. Do not download the same artifact twice into one folder tree.
- It does not name the author of a change. See the limits in [gate in CI](gate-ci.md#limits).
