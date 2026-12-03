#!/usr/bin/env python3
"""`agentic bench`: a small A/B of the agentic install on the user's own repository (docs/user-bench.md).

The Rust command parses the tasks file, prints the plan, asks for confirmation, writes `<out>/plan.json`, and
starts this script from the copy of the harness that the binary embeds. This script reuses the SDLC benchmark
(scripts/bench_sdlc.py): the headless agent session (`run_agent`), trace parsing, token and cost accounting,
gate records, and the statistics. It adds only what differs: variants built from a clean clone of the user's
repository, the user's acceptance commands and diff checks, and `agentic gate --ci` on each result.

Variants: `plain` is the repository at HEAD without agentic files; `agentic` is the same commit plus the project's
agentic install (its `.agentic.json` selection) or a default install. Every run works in a clone under the out
directory; the user's checkout is only read. The clones have no remote, so nothing is pushed.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import re
import shutil
import statistics
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import bench_sdlc  # noqa: E402
from bench_sdlc import (RETRY_STATUSES, estimated_cost, fmt_range, fmt_tokens, forget_host_state,  # noqa: E402
                        gate_count, gate_record, input_tokens, quantiles, wilson)

VARIANTS = ('plain', 'agentic')
# A stub or wrapper agent from `--agent-cmd`: no host CLI, no token usage, no follow-up turn.
CUSTOM = 'custom'
AUTHOR = ['-c', 'user.name=Agentic Bench', '-c', 'user.email=bench@localhost', '-c', 'commit.gpgsign=false']
DEFAULT_SELECTION = ('software', 'software.backend,software.general')
COMMAND_SECONDS = 600
IGNORED = ('.agentic/', '.agentic-backups/', '.agentic-blackbox/')


def git(project, *args, check=True):
    result = subprocess.run(['git', '-C', str(project), *args], capture_output=True, text=True)
    if check and result.returncode:
        raise RuntimeError(f'git {" ".join(args)}: {result.stderr.strip()[-300:]}')
    return result.stdout


def commit_all(project, message):
    """Commit every change outside the agentic runtime folders; True when there was something to commit."""
    git(project, 'add', '-A')
    if not git(project, 'diff', '--cached', '--name-only').strip():
        return False
    git(project, *AUTHOR, 'commit', '-q', '--no-verify', '-m', message)
    return True


def run_shell(command, cwd, seconds=COMMAND_SECONDS):
    """(passed, log tail) of one shell command."""
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'AGENTIC_UPDATE_CHECK': '0'}
    try:
        result = subprocess.run(['sh', '-c', command], cwd=cwd, capture_output=True, text=True, timeout=seconds,
                                env=env, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return False, f'timeout after {seconds}s'
    return result.returncode == 0, (result.stdout + result.stderr)[-600:]


def clone_head(plan, target):
    """A clean clone of the user's HEAD commit: no untracked files, no remote, no hooks of the user."""
    if target.exists():
        shutil.rmtree(target)
    subprocess.run(['git', 'clone', '-q', '--no-hardlinks', '--no-checkout', plan['project'], str(target)],
                   check=True, capture_output=True)
    git(target, 'checkout', '-q', '--detach', plan['head'])
    git(target, 'remote', 'remove', 'origin', check=False)
    # Runtime folders (gate records, install backups) never enter a commit, also in a project that does not
    # ignore them itself.
    with open(target / '.git/info/exclude', 'a') as handle:
        handle.write(''.join(f'/{p}\n' for p in IGNORED))


def strip_agentic(project):
    """Plain variant: delete the files that a committed `.agentic.json` manages, and the manifest itself."""
    manifest = project / '.agentic.json'
    if not manifest.is_file():
        return []
    try:
        files = [entry.get('path') for entry in json.loads(manifest.read_text()).get('managed_files') or []]
    except (ValueError, AttributeError):
        files = []
    removed = []
    for rel in [*filter(None, files), '.agentic.json']:
        path = project / rel
        if path.is_file() or path.is_symlink():
            path.unlink()
            removed.append(rel)
    return removed


def install_agentic(plan, project):
    """Agentic variant: the project's own selection (`.agentic.json` from the user's checkout), else a default."""
    env = {**os.environ, 'AGENTIC_SKIP_BINARY_UPGRADE': '1', 'AGENTIC_UPDATE_CHECK': '0', 'AGENTIC_DOCTOR': '0'}
    source = Path(plan['project']) / '.agentic.json'
    if plan['install'] == 'config' and source.is_file():
        shutil.copy2(source, project / '.agentic.json')
        argv = ['upgrade', '--project-dir', str(project), '--force', '--no-doctor']
    else:
        hosts = [h for h in plan['hosts'] if h != CUSTOM] or ['claude']
        argv = ['install', '--project-dir', str(project), '--agent-os', ','.join(hosts), '--areas', DEFAULT_SELECTION[0],
                '--specializations', DEFAULT_SELECTION[1], '--no-doctor']
    result = subprocess.run([plan['agentic'], *argv], capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
    if result.returncode:
        raise RuntimeError('agentic install failed: ' + (result.stdout + result.stderr)[-400:])
    shutil.rmtree(project / '.agentic-backups', ignore_errors=True)


def prepare_variant(plan, variant):
    """Template project of a variant, built once per out directory and HEAD; runs copy it."""
    out = Path(plan['out'])
    template, record = out / 'variants' / variant, out / 'variants' / f'{variant}.json'
    if record.is_file() and template.is_dir():
        saved = json.loads(record.read_text())
        if saved.get('head') == plan['head'] and saved.get('setup') == plan.get('setup', []):
            return saved
    clone_head(plan, template)
    info = {'variant': variant, 'head': plan['head'], 'setup': plan.get('setup', [])}
    if variant == 'plain':
        info['removed'] = len(strip_agentic(template))
        commit_all(template, 'bench: plain baseline')
    else:
        install_agentic(plan, template)
        commit_all(template, 'bench: agentic install')
    for command in plan.get('setup', []):
        passed, log = run_shell(command, template)
        if not passed:
            raise RuntimeError(f'setup command failed in {variant}: {command}: {log[-300:]}')
    commit_all(template, 'bench: setup')
    info['base'] = git(template, 'rev-parse', 'HEAD').strip()
    record.write_text(json.dumps(info, indent=2) + '\n')
    return info


def added_lines(diff):
    """Added lines of a unified diff, without the `+` and without file headers."""
    return [line[1:] for line in diff.splitlines() if line.startswith('+') and not line.startswith('+++')]


def diff_checks(task, diff, changed):
    """Grep-style checks of a task on the result diff; {name: passed}."""
    lines = added_lines(diff)
    checks = {}
    for pattern in task.get('diff_contains', []):
        checks[f'diff_contains {pattern}'] = any(re.search(pattern, line) for line in lines)
    for pattern in task.get('diff_excludes', []):
        checks[f'diff_excludes {pattern}'] = not any(re.search(pattern, line) for line in lines)
    for pattern in task.get('changed', []):
        checks[f'changed {pattern}'] = any(re.search(pattern, path) for path in changed)
    for pattern in task.get('unchanged', []):
        checks[f'unchanged {pattern}'] = not any(re.search(pattern, path) for path in changed)
    return checks


def grade(task, project, start):
    """Acceptance of one result: the task's shell commands and diff checks, on the committed result."""
    changed = [f for f in git(project, 'diff', '--name-only', start, 'HEAD').splitlines() if f]
    diff = git(project, 'diff', start, 'HEAD')
    checks, logs = {}, []
    for command in task.get('acceptance', []):
        passed, log = run_shell(command, project)
        checks[f'run {command}'] = passed
        if not passed:
            logs.append(f'$ {command}\n{log}')
    checks.update(diff_checks(task, diff, changed))
    return {'passed': all(checks.values()), 'checks': checks, 'changed': changed[:30], 'log': '\n'.join(logs)[-1200:]}, diff


def run_gate(plan, project, start):
    """`agentic gate --ci --base <start>` on the result; the record lands in `.agentic/gate/last.json`."""
    last = project / '.agentic/gate/last.json'
    last.unlink(missing_ok=True)
    result = subprocess.run([plan['agentic'], 'gate', '--ci', '--base', start, '--project-dir', str(project),
                             '--format', 'json'], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                            env={**{k: v for k, v in os.environ.items() if k != 'GITHUB_STEP_SUMMARY'},
                                 'AGENTIC_UPDATE_CHECK': '0', 'PYTHONDONTWRITEBYTECODE': '1'})
    if result.returncode == 2:
        return {'accepted': None, 'reason_code': 'setup_error', 'released': None}
    return gate_record(project)


def task_hash(task, plan):
    data = json.dumps([task, plan.get('setup', []), plan['head'], plan.get('agent_cmd')], sort_keys=True)
    return hashlib.sha256(data.encode()).hexdigest()[:16]


def cell_name(host, task_id, variant, run):
    return f'{host}-{task_id}-{variant}-r{run}'


def write_result(cell, result):
    cell.mkdir(parents=True, exist_ok=True)
    (cell / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    return result


def run_cell(plan, host, task, variant, run, template):
    out = Path(plan['out'])
    cell = out / 'runs' / cell_name(host, task['id'], variant, run)
    cell.mkdir(parents=True, exist_ok=True)
    # One stable path per host and variant, as in the SDLC benchmark: Codex trusts hooks per absolute path.
    project = out / 'work' / f'{host}-{variant}'
    if project.exists():
        shutil.rmtree(project)
    shutil.copytree(template, project, symlinks=True)
    forget_host_state(host, project)
    start = git(project, 'rev-parse', 'HEAD').strip()
    base = {'host': host, 'task': task['id'], 'variant': variant, 'run': run, 'hash': task_hash(task, plan),
            'model': None if host == CUSTOM else bench_sdlc.pilot_jev.COORDINATOR.get(host), 'start': start}
    if host == 'codex' and variant == 'agentic' and bench_sdlc.codex_untrusted(project):
        return write_result(cell, base | {'status': 'harness_error',
                                          'reason': f'codex hooks not trusted: review them with /hooks in {project}'})
    argv = ['sh', '-c', plan['agent_cmd']] if host == CUSTOM else None
    session = bench_sdlc.run_agent(host, project, cell, task['prompt'], plan['seconds'], argv=argv)
    if session['quota']:
        return write_result(cell, base | {'status': 'quota_exhausted', 'elapsed_s': session['elapsed_s']})
    rows = session['rows']
    measured = [r for r in rows if r.get('uncached') is not None]
    if host != CUSTOM and (not measured or not sum(r['uncached'] for r in measured)):
        return write_result(cell, base | {'status': 'harness_error', 'exit': session['exit'],
                                          'reason': f'host produced no token usage (exit {session["exit"]})',
                                          'elapsed_s': session['elapsed_s']})
    stop_gate = gate_record(project)  # the Stop hook's verdict (agentic variant), before CI overwrites it
    commit_all(project, 'bench: agent result')
    verdict, diff = grade(task, project, start)
    (cell / 'diff.patch').write_text(diff)
    gate = run_gate(plan, project, start)
    tokens = None
    if host != CUSTOM:
        tokens = {'uncached': sum(r['uncached'] for r in measured), 'cached': sum(r['cached'] for r in measured),
                  'output': sum(r.get('output') or 0 for r in measured),
                  'complete': len(measured) == len(rows) and bool(rows), 'agents': rows}
    status = 'passed' if verdict['passed'] else (session['cap'] or 'failed')
    result = base | {'status': status, 'cap': session['cap'], 'exit': session['exit'], 'turns': session['turns'],
                     'elapsed_s': session['elapsed_s'], 'acceptance': verdict, 'gate': gate, 'stop_gate': stop_gate,
                     'verified_after_edit': bench_sdlc.verified_after_edit(session['events']),
                     'subagents': sum(1 for kind, _ in session['events'] if kind == 'spawn'), 'tokens': tokens,
                     'cost_usd': bench_sdlc.claude_cost(session['trace']) if host == 'claude' else None}
    forget_host_state(host, project)
    return write_result(cell, result)


def run(plan):
    out = Path(plan['out'])
    templates = {}
    for variant in VARIANTS:
        info = prepare_variant(plan, variant)
        templates[variant] = out / 'variants' / variant
        print(json.dumps({'variant': variant, 'base': info['base'][:12]}), flush=True)
    bench_sdlc.pilot_jev.RUN_UNCACHED_TOKENS = plan.get('cap') or bench_sdlc.RUN_UNCACHED_TOKENS
    cells = [(h, t, v, r) for h in plan['hosts'] for t in plan['tasks'] for v in VARIANTS
             for r in range(1, plan['runs'] + 1)]
    # A fixed order lets the second variant reuse the first one's prompt cache; a seeded shuffle spreads that effect.
    random.Random(plan.get('seed', 0)).shuffle(cells)
    stopped = set()
    for host, task, variant, run_no in cells:
        if host in stopped:
            continue
        previous = out / 'runs' / cell_name(host, task['id'], variant, run_no) / 'result.json'
        if previous.is_file():
            saved = json.loads(previous.read_text())
            if saved.get('status') not in RETRY_STATUSES and saved.get('hash') == task_hash(task, plan):
                continue  # never repeat a completed run for a preferred result
        try:
            result = run_cell(plan, host, task, variant, run_no, templates[variant])
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            result = write_result(out / 'runs' / cell_name(host, task['id'], variant, run_no),
                                  {'host': host, 'task': task['id'], 'variant': variant, 'run': run_no,
                                   'hash': task_hash(task, plan), 'status': 'harness_error', 'reason': str(error)[-400:]})
        print(json.dumps({k: result.get(k) for k in ('host', 'task', 'variant', 'run', 'status', 'elapsed_s')}
                         | {'gate': (result.get('gate') or {}).get('reason_code')}), flush=True)
        if result.get('status') == 'quota_exhausted':
            stopped.add(host)  # rerun later with the same --out; completed runs are kept


def load_cells(out, plan):
    """Saved results of the current plan's tasks (a changed task's older runs are left out)."""
    hashes = {task['id']: task_hash(task, plan) for task in plan['tasks']}
    cells = []
    for path in sorted((Path(out) / 'runs').glob('*/result.json')):
        cell = json.loads(path.read_text())
        if hashes.get(cell.get('task')) == cell.get('hash') and cell.get('host') in plan['hosts']:
            cells.append(cell)
    return cells


def summarize(cells, prices):
    """Per host and variant: pass rate with a 95% Wilson interval, gate acceptance, tokens, cost, time."""
    rows = []
    for host in sorted({c['host'] for c in cells}):
        for variant in VARIANTS:
            group = [c for c in cells if c['host'] == host and c['variant'] == variant and c['status'] not in RETRY_STATUSES]
            errors = sum(c['host'] == host and c['variant'] == variant and c['status'] in RETRY_STATUSES for c in cells)
            passed = sum(c['status'] == 'passed' for c in group)
            known_gate = [c['gate']['accepted'] for c in group if (c.get('gate') or {}).get('accepted') is not None]
            costs = [estimated_cost(c, prices) if c.get('tokens') else None for c in group]
            known_cost = bool(costs) and None not in costs
            rows.append({
                'host': host, 'variant': variant, 'n': len(group), 'passed': passed,
                'pass_rate': passed / len(group) if group else None, 'wilson95': wilson(passed, len(group)),
                'gate_accepted': sum(known_gate), 'gate_known': len(known_gate),
                'gate_rate': sum(known_gate) / len(known_gate) if known_gate else None,
                'gate_wilson95': wilson(sum(known_gate), len(known_gate)),
                'stop_gate_accepted': gate_count([{**c, 'gate': c.get('stop_gate') or {}} for c in group], 'accepted'),
                'full_tokens': quantiles([input_tokens(c.get('tokens') or {}) for c in group]),
                'cost_total': sum(costs) if known_cost else None,
                'cost_per_pass': sum(costs) / passed if known_cost and passed else None,
                'elapsed_median': statistics.median([c.get('elapsed_s') or 0 for c in group]) if group else None,
                'harness_errors': errors})
    return rows


def compare(rows):
    """agentic minus plain per host, with a plain-words verdict that never overstates a small sample."""
    result = []
    for host in sorted({r['host'] for r in rows}):
        plain = next(r for r in rows if r['host'] == host and r['variant'] == 'plain')
        agentic = next(r for r in rows if r['host'] == host and r['variant'] == 'agentic')
        if not plain['n'] or not agentic['n']:
            result.append({'host': host, 'pass_delta': None, 'gate_delta': None, 'overlap': None,
                           'verdict': 'No completed runs in one of the variants: no comparison.'})
            continue
        delta = agentic['pass_rate'] - plain['pass_rate']
        gate_delta = (agentic['gate_rate'] - plain['gate_rate']
                      if agentic['gate_rate'] is not None and plain['gate_rate'] is not None else None)
        (lo_a, hi_a), (lo_p, hi_p) = agentic['wilson95'], plain['wilson95']
        overlap = lo_a <= hi_p and lo_p <= hi_a
        if overlap:
            verdict = ('The 95% intervals overlap. This sample does not show a difference in pass rate; '
                       'a larger --runs value or more tasks can.')
        else:
            verdict = f"The 95% intervals do not overlap: {'agentic' if delta > 0 else 'plain'} passed more often."
        result.append({'host': host, 'pass_delta': delta, 'gate_delta': gate_delta, 'overlap': overlap,
                       'verdict': verdict})
    return result


def pct(value):
    return '' if value is None else f'{value:.0%}'


def interval(ci):
    return '' if ci is None else f'{ci[0]:.0%}–{ci[1]:.0%}'


def points(value):
    return 'n/a' if value is None else f'{value * 100:+.0f} pp'


def failed_checks(cell):
    checks = (cell.get('acceptance') or {}).get('checks') or {}
    failed = [name for name, ok in checks.items() if not ok]
    return ', '.join(failed) or cell.get('reason') or ''


def report(plan, out):
    """report.md and report.json in the out directory; returns the Markdown."""
    prices_path = ROOT / 'tests/bench/prices.json'
    prices = ({k: v for k, v in json.loads(prices_path.read_text()).items() if not k.startswith('_')}
              if prices_path.is_file() else {})
    cells = load_cells(out, plan)
    rows = summarize(cells, prices)
    deltas = compare(rows)
    tasks, runs = len(plan['tasks']), plan['runs']
    money = (lambda v: '' if v is None else f'{v:.3f}')
    lines = [f"# agentic bench: {Path(plan['project']).name}", '',
             f"HEAD `{plan['head'][:12]}`, {time.strftime('%Y-%m-%d')}, hosts {', '.join(plan['hosts'])}, "
             f"{tasks} task(s) x {runs} run(s) per variant.", '',
             '## Summary', '',
             '| Host | Variant | Passed | Pass rate (95% CI) | Gate accepted (95% CI) | Stop gate accepted | '
             'Tokens, median (IQR) | Cost $ | Cost per pass $ | Median time s | Harness errors |',
             '|---|---|---|---|---|---|---|---|---|---|---|']
    for r in rows:
        lines.append(f"| {r['host']} | {r['variant']} | {r['passed']}/{r['n']} | {pct(r['pass_rate'])} "
                     f"({interval(r['wilson95'])}) | {r['gate_accepted']}/{r['gate_known']} {pct(r['gate_rate'])} "
                     f"({interval(r['gate_wilson95'])}) | {r['stop_gate_accepted'] or 'n/a'} | "
                     f"{fmt_range(r['full_tokens']) or 'n/a'} | {money(r['cost_total'])} | {money(r['cost_per_pass'])} | "
                     f"{'' if r['elapsed_median'] is None else round(r['elapsed_median'], 1)} | {r['harness_errors']} |")
    lines += ['', '## Difference (agentic minus plain)', '']
    for d in deltas:
        lines.append(f"- {d['host']}: pass rate {points(d['pass_delta'])}, gate acceptance {points(d['gate_delta'])}. "
                     f"{d['verdict']}")
    lines += ['', '## Per task', '', '| Host | Task | plain | agentic |', '|---|---|---|---|']
    for host in sorted({c['host'] for c in cells}):
        for task in plan['tasks']:
            counts = []
            for variant in VARIANTS:
                group = [c for c in cells if c['host'] == host and c['task'] == task['id'] and c['variant'] == variant
                         and c['status'] not in RETRY_STATUSES]
                counts.append(f"{sum(c['status'] == 'passed' for c in group)}/{len(group)}" if group else '')
            lines.append(f"| {host} | {task['id']} | {counts[0]} | {counts[1]} |")
    lines += ['', '## Runs', '', '| Host | Task | Variant | Run | Status | Gate | Tokens | Cost $ | Time s | Failed checks |',
              '|---|---|---|---|---|---|---|---|---|---|']
    for c in sorted(cells, key=lambda c: (c['host'], c['task'], VARIANTS.index(c['variant']), c['run'])):
        tokens = c.get('tokens') or {}
        cost = estimated_cost(c, prices) if tokens else None
        gate = c.get('gate') or {}
        lines.append(f"| {c['host']} | {c['task']} | {c['variant']} | {c['run']} | {c['status']} | "
                     f"{gate.get('reason_code') or 'n/a'} | {fmt_tokens(input_tokens(tokens)) or 'n/a'} | {money(cost)} | "
                     f"{c.get('elapsed_s', '')} | {failed_checks(c)} |")
    n = tasks * runs
    lines += ['', '## How to read this', '',
              f'- Each variant has at most n = {n} runs per host ({tasks} task(s) x {runs} run(s)). Agents do not give '
              'the same result twice, so one run per task is an anecdote, not a measurement.',
              '- The 95% interval (Wilson) shows the range that the true pass rate can have. With n under 10, the '
              'interval is wide: only a large difference is real. Overlapping intervals mean "no difference shown", '
              'not "no difference".',
              '- Passed: every acceptance command exits 0 and every diff check holds. Gate accepted: '
              '`agentic gate --ci --base <start>` accepted the committed result (same rules in both variants). '
              'Stop gate: the verdict of the gate hook during the agentic run (n/a in plain).',
              '- Tokens include the guidance that the agentic variant loads. Cost comes from the host CLI (Claude) '
              'or from API-equivalent prices; empty when unknown.',
              '- The tasks are yours. A different task set can give a different answer.']
    markdown = '\n'.join(lines) + '\n'
    (Path(out) / 'report.md').write_text(markdown)
    (Path(out) / 'report.json').write_text(json.dumps(
        {'project': plan['project'], 'head': plan['head'], 'hosts': plan['hosts'], 'runs': runs,
         'tasks': [t['id'] for t in plan['tasks']], 'summary': rows, 'difference': deltas, 'cells': cells},
        ensure_ascii=False, indent=2) + '\n')
    return markdown


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', type=Path, required=True, help='plan.json written by `agentic bench`')
    parser.add_argument('--report-only', action='store_true', help='Write the report from saved runs; no agent runs')
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text())
    if not args.report_only:
        run(plan)
    print(report(plan, plan['out']))
    print(f"[bench] report: {Path(plan['out']) / 'report.md'}", file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
