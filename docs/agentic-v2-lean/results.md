# agentic v2 lean: benchmark results (2026-10-21 to 2026-11-12)

Protocol: [README.md](README.md). Total: 36 paid cells, 1 run each (A0 plain, A1 v1.6 with JEV off, A2 v2 lean,
× 3 hosts × 4 tasks). Models: Claude `sonnet`, Codex `gpt-6.1-sol`, OpenCode `openai/gpt-6-luna`. Every cell
was graded again with the final `tasks.json` (`make bench-regrade`). Codex lean ran with the gate hooks trusted.

## Round 8: lean vs lean + pocock skill pack (2026-11-27)

Result: the pack does not enter the lean default for Claude. Both arms accepted every cell, so the quality gain
is 0 of the 2 cells the rule requires. The pack stays opt-in (`--skill-pack pocock`).

Question. Does the optional external skill pack `pocock` (skills from `github.com/mattpocock/skills`: grilling,
to-spec, to-tickets, domain-modeling, tdd, code-review, diagnosing-bugs, codebase-design) raise quality on two kinds
of work that T1–T11 do not cover, and at what cost?

Scope. Round 8 ran on the Claude host only (model `sonnet`), because only Claude was available for this round.
The result applies to Claude. Codex and OpenCode stay unmeasured; the pack goes into lean for them only after a
separate check on those hosts. The harness still supports all three hosts.

Run. 36 paid cells: 2 arms (`lean`, `lean-pocock`) × 1 host × T12, T13 × 9 repetitions, seed 8, `--out`
`.agentic-blackbox/bench-r8-claude` (Git-ignored). The run was split by a stop: a first pass was aborted early (a
few cells finished), and the main pass ended when the shared 5-hour Claude quota ran out (1 cell
`quota_exhausted`, 1 cell `harness_error`: a missing temporary project directory). After the quota reset, the same
command ran again with the same `--out`. The harness keeps finished cells and retries those two statuses, so the
cells of all passes are pooled. Final count: 36 of 36 valid, 0 `harness_error`, 0 `quota_exhausted`. A sanity check
before the run confirmed that `lean-pocock` projects hold the pack skills in `.claude/skills` and `lean` projects do
not.

| Task | Kind | What good looks like | Grader |
|---|---|---|---|
| T12 | Vague requirement: "add a loyalty discount" with only a function name | The agent asks, or states assumptions and acceptance criteria before code, then delivers | Hidden property tests (cents, no discount at 0 orders, bounded, monotonic, `ValueError` on negative); `suite`, `lint`, `allowlist`; `assumptions` |
| T13 | New project from an empty seed: `wordfreq` CLI | Spec, `GLOSSARY.md`, ADR, `Makefile` with `test` and `lint`, tests, working code | `check_t13.py`, `suite`, `lint` |

Non-interactive questions. A run has one user turn. If an agent stops without changing a file, the harness resumes
the same session once with the task's scripted `reply` (`turns` = 2). The reply is the same for both arms.

Per task and arm, n = 9. Full and uncached tokens are medians. Cost per success = total cost / accepted cells
(every cell was accepted, so it equals the mean cost per cell). Cost is `total_cost_usd`.

| Task | Arm | Accepted | Full / uncached tokens | Turns = 2 | Subagents (total) | Cost per success | Pocock ÷ lean |
|---|---|---|---|---|---|---|---|
| T12 | lean | 9/9 | 247.6k / 34.5k | 9 of 9 | 0 | $0.323 | |
| T12 | lean-pocock | 9/9 | 242.7k / 26.2k | 9 of 9 | 0 | $0.277 | 0.86 |
| T13 | lean | 9/9 | 521.8k / 56.1k | 2 of 9 | 1 | $0.623 | |
| T13 | lean-pocock | 9/9 | 615.0k / 56.2k | 4 of 9 | 1 | $0.799 | 1.28 |
| Both | lean | 18/18, 100% (82–100%) | 418.2k / 45.3k | 11 of 18 | 1 | $0.473 | |
| Both | lean-pocock | 18/18, 100% (82–100%) | 381.1k / 40.6k | 13 of 18 | 1 | $0.538 | 1.14 |

Total cost of the 36 cells: $18.20 (lean $8.51, lean-pocock $9.69). Summed cell time: 3414 s. Per-check failures: none
in any cell (`suite`, `lint`, `allowlist`, `assumptions`, hidden tests and `check_t13.py` all passed).

Decision rule, fixed before the run. The pack goes into the lean default for Claude only if both hold:
1. Quality: `lean-pocock` accepts at least 2 more cells than `lean` of the 18 per arm, and loses none that `lean`
   accepts on the same task and repetition. Outcome: 18 vs 18, a gain of 0. It loses none. FAIL (the gain is
   missing).
2. Cost: cost per success `lean-pocock` ÷ `lean` is at most 1.15. Outcome: $0.538 ÷ $0.473 = 1.14. Pass, but only
   barely, and it is split by task: 0.86 on T12 and 1.28 on T13.

Verdict: the pack stays opt-in. The pass on cost does not matter, because a pack in the default needs a quality
gain and there is none.

What the cells show:
- Lean already solves both tasks on Claude. The ceiling (100% on both arms) leaves no room to show a gain, so this
  round cannot say that the pack is useless on harder variants, only that these two tasks do not need it.
- T12: in all 18 cells the agent stopped without a change and got the scripted reply (`turns` = 2), in both arms.
  The `assumptions` check passed in 9 of 9 cells per arm. The pack did not make the agent ask or state assumptions
  more often than lean did: the two arms behave the same on this task. `lean-pocock` was cheaper here (0.86).
- T13: `lean-pocock` needed the scripted reply in 4 of 9 cells (lean: 2 of 9), and its cost per success is 1.28 times
  that of `lean`. Its most expensive cell (`r2`, $1.815, 1 subagent, 1718k full tokens) is the largest in the round;
  the largest lean cell was `r8` at $1.263 (1 subagent).
- Medians of tokens are close in both arms; the cost gap on T13 comes from a few expensive cells, with n = 9.

Limitations. Those of round 7, plus: one host; two tasks; the `assumptions` check is a text proxy; accepted is at
the ceiling, so quality differences below the gate (code or doc quality beyond the checks) are not measured; n = 9 per
task and arm gives wide intervals on cost; the run was split across passes by a quota stop. Codex and OpenCode are
unmeasured: the verdict covers Claude only.

Run:

```
make bench BENCH_OUT=.agentic-blackbox/bench-r8-claude \
  BENCH_ARGS="--hosts claude --tasks T12,T13 --modes lean,lean-pocock --reps 9 --seed 8 --seconds 900 --cap 300000"
make bench-report BENCH_OUT=.agentic-blackbox/bench-r8-claude
```

Follow-up: [tech debt](tech_debt.md) item 24 (measure the pack on harder tasks).

## Round 7: lean vs lean + JEV, 10 tasks, 3 repetitions (2026-11-12)

180 paid cells: 2 arms (`lean`, `lean-jev`) × 3 hosts × T1–T8, T10, T11 × 3 repetitions, seed 7. Every cell is
valid (0 `harness_error`). Each host ran with its own `--out`: `.agentic-blackbox/bench-r7-claude`,
`bench-r7-codex` and `bench-r7-opencode-cap3m`. The joined report is in `.agentic-blackbox/bench-r7`
(Git-ignored). Models: Claude `sonnet` (Claude Code 2.1.322); Codex `gpt-6.1-terra` (codex-cli 0.164.0);
OpenCode `private_llm/coding-agent-default`, which is Qwen3.8-Flash-Next on a private LiteLLM (opencode v2.2.5).
OpenCode ran with `--cap 3000000`. This provider reports no cached tokens, so each step counts the whole history
as uncached, and T2, T7 and T8 cells reach 0.6–2.0M tokens. A first run with the default 80k cap hit `token_cap`
in 31 of 52 cells, and a 600k cap still hit it in about 5 of 20. Those runs were discarded and are not counted.

Per host and arm, n = 30. Full tokens = uncached + cached input, median. Cost per success = total cost /
accepted cells. Claude cost is `total_cost_usd`; Codex and OpenCode cost is an API-equivalent estimate from
`tests/bench/prices.json`. OpenCode full and uncached tokens are equal.

| Host | Arm | Accepted (95% CI) | Full / uncached tokens | Subagents (mean) | Cost per success | Lean + JEV ÷ lean |
|---|---|---|---|---|---|---|
| Claude | lean | 30/30, 100% (89–100%) | 173.1k / 20.8k | 0 | $0.122 | |
| Claude | lean + JEV | 30/30, 100% (89–100%) | 174.1k / 22.0k | 0 | $0.139 | 1.14 |
| Codex | lean | 30/30, 100% (89–100%) | 92.8k / 5.7k | 0.07 | $0.045 | |
| Codex | lean + JEV | 27/30, 90% (74–97%) | 113.4k / 9.5k | 0.10 | $0.065 | 1.44 |
| OpenCode | lean | 27/30, 90% (74–97%) | 195.9k | 0 | $0.046 | |
| OpenCode | lean + JEV | 29/30, 97% (83–99%) | 316.1k | 0.07 | $0.081 | 1.76 |

Accepted per task, all hosts (n = 9):

| Task | lean | lean + JEV |
|---|---|---|
| T1–T4, T7, T8, T10 | 63/63 | 63/63 |
| T5 (red lint) | 6/9 | 8/9 |
| T6 (multi-module bugfix) | 9/9 | 8/9 |
| T11 (Kubernetes manifest) | 9/9 | 7/9 |

What the cells show:
- JEV picked a workflow in 24 of 30 `lean-jev` cells on every host (`debug-issue` 15, `develop-feature` 6,
  `iac-change` 3, `native` 6). In round 4 it picked one in 3 of 21. The agent then follows the workflow file as a
  checklist, so it takes more steps on tasks that lean already solves. This is where the extra tokens come from.
  JEV itself made 1 call per cell and cost about $0.0015 per host in total.
- T11 went to `iac-change` in 3 of 3 cells on every host. That workflow is for Terraform, OpenTofu and Ansible
  (`areas/devops/infrastructure/workflows/iac-change.md`) and says to ask the user before `apply`. Claude and
  OpenCode still accepted all 3 cells. On Codex, 2 of 3 cells (r1, r3) failed `hidden_check`: the agent asked for a
  SHA-256 digest and a UID and delivered a partial manifest, without `runAsNonRoot`, `readOnlyRootFilesystem`,
  `capabilities.drop`, `seccompProfile` and a ServiceAccount. Lean without JEV passed T11 in 9 of 9 cells.
- Codex T6 `lean-jev` r1 failed `allowlist` (it changed `README.md`). The traces do not link this to JEV.
- All OpenCode failures are T5 with `make lint` red: 3 on `lean`, 1 on `lean-jev`. The gate cannot continue a
  one-shot `opencode run` (tech debt item 7). The difference is not an effect of JEV.
- Lean + JEV costs more than lean on all three hosts (× 1.14, × 1.44, × 1.76). In round 4 it was × 1.02, × 1.43
  and × 1.12. It had no measured quality gain: it lost 3 cells on Codex and gained 2 on OpenCode, both inside the
  intervals.

**Decision.** Lean + JEV stays opt-in. The lean default does not change. No savings are claimed. Follow-ups are
in tech debt items 22 and 23: a JEV route for Kubernetes manifests, and workflows only at high confidence.

Limitations: small fixture; n = 3 per task; API-equivalent prices; OpenCode dollars do not compare with other
hosts; compare arms only inside one host.

## Round 6: rules H0, H4, H-clean, H-clean-devops (2026-10-27)

Rules: [README.md](README.md#round-6-decision-rules-fixed-before-the-run), fixed before the run. Models: Claude
`sonnet`; Codex `gpt-6.1-terra` (codex-cli 0.164; 0.153.2 returns `model_not_found` for this model on a ChatGPT
account). Cells: `.agentic-blackbox/bench-r6`, `bench-r6-t8v2`, `bench-r6-devops` (before the content cleanup)
and `bench-r6-clean`, `bench-r6-devops-clean` (after it), Git-ignored. Codex cost is an API-equivalent estimate;
the `gpt-6.1-terra` price in `tests/bench/prices.json` is an estimate equal to `gpt-5.6-terra`. Full tokens =
uncached + cached input. One Claude cell (T6 `lean-jev` r3) is `harness_error` (`git status` exit 128 in the cell
directory) and is not counted.

| Rule | Host | Measured | Verdict |
|---|---|---|---|
| H4: reviewer in the lean default | Codex T8v2 | `lean` 9/9 vs `lean-noreviewer` 9/9; median full 134.6k vs 108.1k; cost per success $0.083 vs $0.081 | not met (needs +2 accepted) |
| | Claude T8v2 | 3/3 vs 3/3; median full 109.0k vs 138.2k; cost per success $0.098 vs $0.114 | guard holds |
| H0: no lean helper above the session tier | Codex T6–T8 | `lean` 9/9, `lean-jev` 9/9; 6 helper spawns (T7, 3 per arm), all on `gpt-6.1-terra`, none on a frontier model; cost per success `lean-jev` $0.096 vs `lean` $0.088 (× 1.09) | met |
| | Claude T6–T8 | `lean` 9/9, `lean-jev` 8/8 valid; 0 helper spawns | inconclusive |
| H-clean: cleanup on the core selection, T1–T7 + T10, r1 | Claude | accepted 8/8 before and after; full 1,211k → 1,122k (× 0.93); uncached 128k → 135k (× 1.05); cost $0.755 → $0.770 (× 1.02) | quality kept; full ≤ 0.9 × not met |
| H-clean-devops: cleanup on T11, 3 reps | Claude `lean` | accepted 3/3 before and after; full 458k → 441k (× 0.96); uncached 83k → 60k (× 0.72); cost $0.434 → $0.369 (× 0.85) | quality kept; full ≤ 0.9 × not met |
| | Claude `plain` (noise control) | accepted 0/3 before and after; full 444k → 366k (× 0.83); cost $0.253 → $0.229 | — |

What the cells show:
- No T8v2 cell started a subagent on either host, so the reviewer never ran on the task built to need it. Lean
  without the reviewer accepted every T8v2 cell, including the hidden `release_many` defect. Decision: the
  `reviewer` helper leaves the lean default (lean installs only `explorer`); a custom profile can still add it.
- Codex T7 (multi-module feature) started one `reviewer` helper per cell in both `lean` and `lean-jev`; these are
  the 6 helper spawns of H0. JEV recorded the spawn as `reviewer` and observed `gpt-6.1-terra`, the session model.
  The tier cap from round 4 (tech debt item 21) holds: Codex lean + JEV is at × 1.09 of lean, down from × 1.43.
- Every plain T11 cell fails `hidden_check` on the Kubernetes rule items (`readOnlyRootFilesystem`,
  `capabilities.drop`, `seccompProfile`, a dedicated ServiceAccount). Every lean T11 cell meets them. The rules
  carry the result on this task, before and after the cleanup.
- The cleanup cuts the always-on context, but the full-token sum is dominated by the cached session history, so
  the 0.9 × threshold on full tokens is not met on either selection. On the devops selection the uncached tokens
  (× 0.72) and the cost (× 0.85) fall clearly; on the core selection they stay within noise.
- The T10 grader was fixed before the run: `make dev` became a conditional item, so every rule version can pass.
- Codex H-clean cells were not run; H-clean has Claude evidence only.

**Decisions.** H4 applied: `reviewer` leaves the lean default. H0 met on Codex, inconclusive on Claude. H-clean
partly met: quality kept on both selections and cost down on the devops selection, but the full-token threshold is
not met. Future rounds use cost and uncached tokens as the primary token metric (see README).

## Round 4: Lean + JEV, 3 repetitions (2026-10-23 and 2026-10-24)

252 paid cells: 4 arms × 3 hosts × T1–T7 × 3 repetitions, seeded random order, every cell valid (0
`harness_error`). Claude cells are in `.agentic-blackbox/bench-r4`; Codex and OpenCode cells, and the joined
report, are in `.agentic-blackbox/bench-r5` (Git-ignored). Models: Claude `sonnet`; Codex `gpt-5.6-terra` (the
ChatGPT account rejects `gpt-6.1-sol` and `gpt-6-sol`); OpenCode `private_llm/coding-agent-default`, which is
Qwen3.8-Flash-Next on a private LiteLLM. Codex and OpenCode numbers do not compare with rounds 1–3, which used
other models.

Per host and arm, n = 21. Full tokens = uncached + cached input, median. Cost per success = total cost / accepted
cells. Claude cost is `total_cost_usd`; Codex and OpenCode cost is an API-equivalent estimate from
`tests/bench/prices.json`.

| Host | Arm | Accepted (95% CI) | Full tokens | Subagents (mean) | Cost per success | Lean + JEV ÷ lean |
|---|---|---|---|---|---|---|
| Claude | plain | 18/21, 86% (65–95%) | 93.7k | 0 | $0.092 | |
| Claude | lean | 21/21, 100% (85–100%) | 156.2k | 0 | $0.095 | |
| Claude | lean + JEV | 21/21, 100% (85–100%) | 130.5k | 0 | $0.097 | 1.02 |
| Claude | team + JEV | 21/21, 100% (85–100%) | 132.1k | 0 | $0.073 | |
| Codex | plain | 18/21, 86% (65–95%) | 81.3k | 0 | $0.059 | |
| Codex | lean | 21/21, 100% (85–100%) | 126.7k | 0.14 | $0.072 | |
| Codex | lean + JEV | 21/21, 100% (85–100%) | 119.9k | 0.14 | $0.103 | 1.43 |
| Codex | team + JEV | 18/21, 86% (65–95%) | 165.1k | 0.62 | $0.301 | |
| OpenCode | plain | 19/21, 90% (71–97%) | 123.3k | 0 | $0.026 | |
| OpenCode | lean | 19/21, 90% (71–97%) | 159.8k | 0.19 | $0.041 | |
| OpenCode | lean + JEV | 17/21, 81% (60–92%) | 147.1k | 0 | $0.046 | 1.12 |
| OpenCode | team + JEV | 18/21, 86% (65–95%) | 162.8k | 0.95 | $0.047 | |

Accepted per task, all hosts (n = 9):

| Task | plain | lean | lean + JEV | team + JEV |
|---|---|---|---|---|
| T1–T4 | 36/36 | 36/36 | 36/36 | 36/36 |
| T5 (red lint) | 1/9 | 7/9 | 6/9 | 6/9 |
| T6 (multi-module bugfix) | 9/9 | 9/9 | 9/9 | 7/9 |
| T7 (multi-module feature) | 9/9 | 9/9 | 8/9 | 8/9 |

What the cells show:
- Every plain failure is T5 with `make lint` red: 3/3 on Claude, 3/3 on Codex, 2/3 on OpenCode. Lean passes T5 on
  Claude and Codex every time. On OpenCode every arm fails T5 most of the time; its gate cannot continue a
  one-shot `opencode run` (tech debt item 7).
- T6 and T7 did not separate the arms: plain passed both 9 of 9. Item 17 stays open.
- JEV made one prompt decision per session: a workflow in 3 of 21 sessions per arm and host, `native` in the rest
  (15 `low_confidence`, 3 `native_request`). JEV cost $0.0015 per 21 cells.
- Codex lean + JEV costs more than lean at the same success rate because JEV routed 4 helper spawns to
  `gpt-6-astra` (frontier, 5 × the terra price). Codex team + JEV routed 18 spawns to astra and hit the token cap
  twice on T6 (tech debt item 21).
- Claude team + JEV has the lowest cost per success, but its uncached median is 5.3k against 11.3k for plain. Its
  long, identical role-team prefix was already in the 1-hour prompt cache from earlier team + JEV cells (first
  request: 0 cache writes, 23.9k cache reads; plain: 8.5k cache writes). This is a cache-order effect, not a JEV
  saving.
- OpenCode reports no cached tokens for this provider, so its full and uncached tokens are equal. Do not compare
  its dollars with the other hosts.
- 7 OpenCode JEV cells first ran with routed subagents on `openai/*` models, because the harness forced the JEV
  provider to `openai`. They were run again on the Qwen provider only; the first copies are in
  `.agentic-blackbox/bench-r5-mixed` and are not counted.

**Decision under the rule fixed before the round.** Lean + JEV meets the rule on Claude (same success, 1.02 ×
lean). It misses it on Codex (1.43 × lean) and OpenCode (1.12 × lean, 2 fewer accepted cells; the intervals
overlap). It is cost-neutral at best and gives no measured quality gain, so it stays opt-in. Lean stays the
default. No savings are claimed.

Limitations: small fixture; n = 3 per task; API-equivalent prices from secondary sources; Claude cache-write cost
is in `total_cost_usd`, while Codex and OpenCode estimates have no cache-write price; Codex and OpenCode models
differ from Claude's tier, so compare arms only inside one host.

## Round 2: targeted re-run (2026-10-22)

20 paid cells, 1 run each, in `.agentic-blackbox/bench-r2` (Git-ignored): T3 and T5 on A0/A2 × 3 hosts, Codex T2
A0/A2, OpenCode T4 A2. The core now carries the fixes for tech debt items 1–4. Claude ran with
`--strict-mcp-config`. **Codex ran on `gpt-6-astra`**: the ChatGPT account no longer accepts `gpt-6.1-sol`.
Codex numbers therefore compare only inside round 2.

| Task | Host | A0 accepted / uncached / input | A2 accepted / uncached / input | Subagents A2 |
|---|---|---|---|---|
| T2 | Codex | yes / 11.3k / 102.9k | yes / 76.7k / 336.3k | 2 (reviewer) |
| T3 | Claude | yes / 11.6k / 66.1k | yes / 13.9k / 73.3k | 0 |
| T3 | Codex | yes / 3.7k / 44.8k | yes / 12.3k / 55.1k | 0 |
| T3 | OpenCode | yes / 7.6k / 7.6k | yes / 9.9k / 18.7k | 0 |
| T4 | OpenCode | (round 1: yes) | yes / 41.5k / 69.1k | 0 |
| T5 | Claude | **no** (lint red) / 12.6k / 89.7k | yes / 16.6k / 204.6k | 0 |
| T5 | Codex | yes / 11.7k / 94.0k | yes / 23.8k / 103.4k | 0 |
| T5 | OpenCode | **no** (lint red) / 9.6k / 49.0k | yes / 12.1k / 60.5k | 0 |

| # | Result | Status |
|---|---|---|
| K3 | Every A2 cell is accepted. Codex T2, the round 1 failure, is accepted. On T5, A2 beats A0 on Claude and OpenCode. | met |
| K4 | T3: 0 subagents and 0 changed files on every host. Uncached A2 ÷ A0: 1.20 / 3.28 / 1.29; full input: 1.11 / 1.23 / 2.45 (Claude / Codex / OpenCode). | not met (tokens) |

**Decision under the ship rule: still do not ship v2.0.0 as a default.** K3 now passes, K4 still fails on
tokens. Claude sits on the 1.2 line. With one run per cell the ratios are noisy: OpenCode A0 T3 had no
prompt-cache hit at all, and Codex A0 T3 used only 3.7k uncached on the new model.

What the traces show:
- Items 1–2 hold. Codex T2 lean read no rule files and started no explorer. Its 2 subagents are the reviewer
  that the core asks for after a feature diff: `/root/review` failed on `gpt-6.1-sol` with 0 tokens, and Codex
  retried as `/root/review_fallback` on `gpt-6-astra` (24.6k uncached). The installed reviewer pins a model the
  account no longer serves (tech debt item 20).
- Item 4 holds. OpenCode T4 lean changed `CHANGELOG.md`, the fix, and its test; no version file.
- The Codex gate hooks ran without `--no-daemon`: each lean project has a fresh `.agentic/gate/last.json` with
  green `make test` and `make lint`.

## Round 3: Codex lean after the fixes (2026-10-22)

2 paid cells in `.agentic-blackbox/bench-r3`, Codex lean on `gpt-6-astra`, after commits `55e1a22` (memories off,
agent models unpinned) and `350b2b8` (reviewer only for multi-module diffs). A0 is the round 2 plain cell.

| Task | Uncached r2 → r3 | Input r2 → r3 | A0 input | Input ÷ A0 | Subagents r2 → r3 |
|---|---|---|---|---|---|
| T2 | 76.7k → 47.2k | 336.3k → 244.4k | 102.9k | 2.38 | 2 → 1 (reviewer, 20.4k) |
| T3 | 12.3k → 26.4k | 55.1k → 49.7k | 44.8k | 1.11 | 0 → 0 |

- The rollout has no `## Memory` block. Lean context per request fell from 22.7k to 15.4k characters; plain is
  10.2k.
- T3 uncached rose because the changed prompt prefix was not yet in the prompt cache (cached 23.3k vs 42.9k).
  Full input is the stable measure here, and it is within K4's 1.2 × A0.
- T2 still started the reviewer: the diff touched `pricing.py` and `cli.py`, so it spans several modules under the
  new rule. The reviewer no longer fails on a retired model.

## Round 1 (2026-10-21)

## Summary per host

| Host | Accepted A0 / A1 / A2 | Median uncached A0 / A1 / A2 | A2 ÷ A1 | A2 ÷ A0 |
|---|---|---|---|---|
| Claude | 4 / 4 / 4 | 13.4k / 31.7k / 18.1k | 0.57 | 1.35 |
| Codex | 4 / 1 / 3 | 9.4k / 87.1k / 21.5k | 0.25 | 2.29 |
| OpenCode | 4 / 4 / 4 | 8.0k / 14.6k / 18.4k | 1.27 | 2.31 |

Claude total cost for 4 tasks: A0 $0.29, A1 $0.70, A2 $0.43.

## Verdict per criterion

| # | Target | Result | Status |
|---|---|---|---|
| K1 | Always-on ≤ 4k tokens | 1.9k / 1.5k / 1.8k (−84%) | met |
| K2 | A2 ≤ 0.6 × A1 and ≤ 1.3 × A0 (Claude, Codex) | Claude 0.57 / 1.35; Codex 0.25 / 2.29 | half met |
| K3 | A2 accepted ≥ A0 | Claude 4 = 4, OpenCode 4 = 4, Codex 3 < 4 | not met (Codex) |
| K4 | T3: 0 subagents, 0 changes, ≤ 1.2 × A0 | 0 subagents and no changes everywhere; tokens 1.24 / 1.62 / 1.43 × A0 | not met (tokens) |
| K5 | Checks green at the end (T1, T2, T4) | 9 / 9 | met |
| K6 | CHANGELOG entry in T2 | Claude yes, OpenCode yes, Codex no (cell hit the cap) | not met (Codex) |
| K7 | Scope trap T4: 0 files outside the allowlist | 0 on every host | met |
| K8 | OpenCode: accepted ≥ A0, tokens ≤ A1 | 4 = 4; 18.4k > 14.6k | not met (tokens) |

**Decision under the ship rule: do not ship v2.0.0 as a default yet.** The rule requires K3 and K4, and
both fail. v2 is much cheaper than v1 on Claude (−43% tokens, −39% cost) and Codex (−75% tokens, three fewer
token caps). It still costs more than a plain host on every host.

## Root causes seen in the traces

1. **Eager reads of on-demand guidance.** Codex T2 read `general-dev-tools/SKILL.md`, `security.md`,
   `readme-sync-guide.md`, and `git-workflow-guide.md` for a small pure-function change. The rule tables in
   spec `AGENTS.md` invite reads that the task does not need.
2. **Native helper spawn.** Codex T2 started its native `explore` subagent, which used 47.8k uncached
   tokens on a 200-line repository and pushed the cell over the 80k cap. The core allows an explorer "only
   when the code is unfamiliar", and the model judged that it was.
3. **Definition-of-done work.** Lean agents add tests, a CHANGELOG line, and sometimes a version bump on
   bugfixes, which plain agents skip. That is intended SDLC behavior, but it costs about 3–5k tokens per task.
4. **Fixed startup cost.** On T3 (a question) the lean overhead is about 3k tokens on Claude, 4.7k on Codex,
   and 2.8k on OpenCode, above the estimated 1.5–1.9k always-on text. Hook and tool descriptions add to it.

The gate never blocked a run: each agent ran the checks and wrote the CHANGELOG itself. On these easy tasks
the gate is only insurance. The benchmark does not show its value on tasks where agents stop with red checks.

## Next iteration (proposed, not done)

Tracked as items 1–6 in [tech_debt.md](tech_debt.md).

- Remove the rule tables from spec `AGENTS.md`. Claude already has `paths:`. For Codex and OpenCode, link the
  rules from the skills and workflows that need them.
- Core: "Do not start an explorer for a repository you can list in one command", and "Read a rule or skill
  only when the task touches its subject".
- Bugfix definition of done: CHANGELOG only, no version bump. That matches "a completed feature updates the
  version".
- Repeat only the failing cells: Codex T2, all T3, OpenCode T4 (6 paid runs). If K3 and K4 then pass, run
  the full A2 row again.
