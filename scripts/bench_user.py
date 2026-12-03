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
# Runs that are not agent outcomes: not in n, counted per variant. `grading_error` is not retried (the run was paid).
ERRORS = (*RETRY_STATUSES, 'grading_error')
IGNORED = ('.agentic/', '.agentic-backups/', '.agentic-blackbox/')
# Hook commands of agentic runtimes (gate, JEV, notifications) run files under `.agent/`.
AGENTIC_COMMAND = '.agent/'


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


class BenchError(Exception):
    """A setup problem with a one-line message for the user (no traceback)."""


OUT_MARKER = '.agentic-bench-out'


def safe_rmtree(path, out):
    """Remove `path` only when it lies inside a bench-created out directory (it has the marker file)."""
    path, out = Path(path).resolve(), Path(out).resolve()
    if not (out / OUT_MARKER).is_file() or out not in path.parents:
        raise BenchError(f'refusing to remove {path}: not inside a bench out directory')
    if path.exists():
        shutil.rmtree(path)


def head_file(plan, rel):
    """Text of `rel` at the user's HEAD, or None."""
    result = subprocess.run(['git', '-C', plan['project'], 'show', f"{plan['head']}:{rel}"], capture_output=True,
                            text=True)
    return result.stdout if result.returncode == 0 else None


def clone_head(plan, target):
    """A clean checkout of the user's HEAD commit: no untracked files, no remote, no hooks of the user."""
    safe_rmtree(target, plan['out'])
    result = subprocess.run(['git', 'clone', '-q', '--no-hardlinks', '--no-checkout', plan['project'], str(target)],
                            capture_output=True, text=True)
    if result.returncode:
        raise BenchError(f'git clone of {plan["project"]} failed: {result.stderr.strip()[-300:]}')
    git(target, 'checkout', '-q', '--detach', plan['head'])
    git(target, 'remote', 'remove', 'origin', check=False)


def fresh_history(project, message):
    """Replace the history with one commit of the current tree, so no variant can read the other's commits."""
    shutil.rmtree(project / '.git')
    git(project, 'init', '-q')
    # Runtime folders (gate records, install backups) never enter a commit, also in a project that does not
    # ignore them itself.
    with open(project / '.git/info/exclude', 'a') as handle:
        handle.write(''.join(f'/{p}\n' for p in IGNORED))
    git(project, 'add', '-A')
    git(project, *AUTHOR, 'commit', '-q', '--no-verify', '--allow-empty', '-m', message)


def inside(project, rel):
    """`project / rel` when `rel` is a relative path that stays inside `project` (no symlink escapes), else None."""
    if not rel or not isinstance(rel, str) or Path(rel).is_absolute() or Path(rel).drive:
        return None
    root = Path(project).resolve()
    path = Path(os.path.normpath(root / rel))
    # The parent folders must not leave the project through `..` or a symlink; the file itself may be a symlink.
    parent = path.parent.resolve()
    return path if (parent == root or root in parent.parents) and path != root else None


def json_without_agentic(data, owned):
    """A merged JSON config minus agentic's parts: owned keys (JSON pointers) and hook commands that run an agentic
    runtime under `.agent/`. Same key rules as src/upgrade_config.rs `remove_keys`."""
    def remove(pointer):
        parent, _, key = pointer.rpartition('/')
        if pointer == '/plugin':
            if isinstance(data.get('plugin'), list):
                data['plugin'] = [p for p in data['plugin'] if p not in ('telegram-notification', 'agent-model-mapper')]
            return
        node = data
        for part in [p for p in parent.split('/') if p]:
            node = node.get(part.replace('~1', '/').replace('~0', '~')) if isinstance(node, dict) else None
        if isinstance(node, dict):
            node.pop(key.replace('~1', '/').replace('~0', '~'), None)
            if not node and parent:
                remove(parent)
    for pointer in owned:
        remove(pointer)
    hooks = data.get('hooks')
    if isinstance(hooks, dict):
        for event in list(hooks):
            groups = hooks[event] if isinstance(hooks[event], list) else []
            for group in groups:
                if isinstance(group, dict) and isinstance(group.get('hooks'), list):
                    group['hooks'] = [h for h in group['hooks']
                                      if AGENTIC_COMMAND not in str((h or {}).get('command', ''))]
            hooks[event] = [g for g in groups if not (isinstance(g, dict) and g.get('hooks') == [])]
            if not hooks[event]:
                del hooks[event]
        if not hooks:
            del data['hooks']
    return data


def toml_without_keys(text, owned):
    """TOML minus owned `section.field` keys and owned sections, as src/upgrade_config.rs `remove_keys`."""
    section, out = '', []
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith('[') and stripped.endswith(']'):
            section = stripped[1:-1]
        field = f"{section}.{line.split('=', 1)[0].strip()}" if '=' in line else None
        if section in owned or (field and field in owned):
            continue
        out.append(line)
    return ''.join(out)


def strip_agentic(project, manifest_text):
    """Plain variant: remove what the committed `.agentic.json` manages. Whole files go; merged configs
    (marker `config`) keep the user's content minus agentic's keys and hooks. Paths outside the project (global
    configs, `..`) are never touched. Returns (removed, edited, kept) relative paths."""
    removed, edited, kept = [], [], []
    try:
        manifest = json.loads(manifest_text) if manifest_text else {}
    except ValueError:
        manifest = {}
    owned_keys = manifest.get('config_owned_keys') or {}
    for entry in manifest.get('managed_files') or []:
        rel = (entry or {}).get('path')
        path = inside(project, rel)
        if path is None or not (path.is_file() or path.is_symlink()):
            continue
        if entry.get('marker') == 'config' and not path.is_symlink():
            owned = owned_keys.get(rel) or []
            text = path.read_text(errors='replace')
            if path.suffix == '.json':
                try:
                    data = json_without_agentic(json.loads(text), owned)
                except (ValueError, AttributeError):
                    kept.append(rel)
                    continue
                if data:
                    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n')
                    edited.append(rel)
                else:
                    path.unlink()
                    removed.append(rel)
            elif path.suffix == '.toml':
                rest = toml_without_keys(text, owned)
                if rest.strip():
                    path.write_text(rest)
                    edited.append(rel)
                else:
                    path.unlink()
                    removed.append(rel)
            else:
                kept.append(rel)
            continue
        path.unlink()
        removed.append(rel)
    manifest_path = Path(project) / '.agentic.json'
    if manifest_path.is_file():
        manifest_path.unlink()
        removed.append('.agentic.json')
    return removed, edited, kept


def isolated_home(plan):
    """HOME and XDG dirs for the agentic install step, under the out directory: the install must not write global
    configs (for example an MCP config in $HOME). The user's agentic settings and caches are copied in, so custom
    profiles and skill-pack caches still resolve. Agent runs keep the real HOME (host CLI login)."""
    home = Path(plan['out']) / 'install-home'
    safe_rmtree(home, plan['out'])
    real_home = Path.home()
    config = Path(os.environ.get('XDG_CONFIG_HOME') or real_home / '.config')
    cache = Path(os.environ.get('XDG_CACHE_HOME') or real_home / '.cache')
    for source, target in ((config / 'agentic', home / '.config/agentic'), (cache / 'agentic', home / '.cache/agentic')):
        if source.is_dir():
            shutil.copytree(source, target, symlinks=True)
    (home / '.local/share').mkdir(parents=True, exist_ok=True)
    return {'HOME': str(home), 'XDG_CONFIG_HOME': str(home / '.config'), 'XDG_CACHE_HOME': str(home / '.cache'),
            'XDG_DATA_HOME': str(home / '.local/share')}


def install_agentic(plan, project):
    """Agentic variant: the selection of the `.agentic.json` committed at HEAD (already in the checkout), else a
    default install. Runs with an isolated HOME (see isolated_home)."""
    env = {**os.environ, **isolated_home(plan), 'AGENTIC_SKIP_BINARY_UPGRADE': '1', 'AGENTIC_UPDATE_CHECK': '0',
           'AGENTIC_DOCTOR': '0'}
    if plan['install'] == 'config' and (project / '.agentic.json').is_file():
        argv = ['upgrade', '--project-dir', str(project), '--force', '--no-doctor']
    else:
        hosts = [h for h in plan['hosts'] if h != CUSTOM] or ['claude']
        argv = ['install', '--project-dir', str(project), '--agent-os', ','.join(hosts), '--areas', DEFAULT_SELECTION[0],
                '--specializations', DEFAULT_SELECTION[1], '--no-doctor']
    result = subprocess.run([plan['agentic'], *argv], capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
    if result.returncode:
        tail = (result.stdout + result.stderr).strip().splitlines()[-1:] or ['no output']
        raise BenchError(f'agentic {argv[0]} failed in the agentic variant: {tail[0][:300]}')
    shutil.rmtree(project / '.agentic-backups', ignore_errors=True)


def variant_key(plan):
    """What a variant template depends on: HEAD, the committed manifest, the agentic version, install mode, setup,
    the excluded tasks file, the hosts. A change rebuilds the templates and reruns the runs (see task_hash)."""
    data = [plan['head'], head_file(plan, '.agentic.json'), plan.get('agentic_version'), plan['install'],
            plan.get('setup', []), plan.get('tasks_rel'), sorted(h for h in plan['hosts'] if h != CUSTOM)]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]


def prepare_variant(plan, variant):
    """Template project of a variant, built once per out directory and key; runs copy it."""
    out = Path(plan['out'])
    template, record = out / 'variants' / variant, out / 'variants' / f'{variant}.json'
    key = variant_key(plan)
    if record.is_file() and template.is_dir():
        saved = json.loads(record.read_text())
        if saved.get('key') == key:
            return saved
    (out / 'variants').mkdir(parents=True, exist_ok=True)
    clone_head(plan, template)
    info = {'variant': variant, 'head': plan['head'], 'key': key, 'setup': plan.get('setup', [])}
    if variant == 'plain':
        removed, edited, kept = strip_agentic(template, head_file(plan, '.agentic.json'))
        info |= {'removed': len(removed), 'edited': edited, 'kept': kept}
    else:
        install_agentic(plan, template)
    # The tasks file holds the acceptance checks; no agent may read it.
    for rel in ('.agentic/bench', plan.get('tasks_rel')):
        path = inside(template, rel) if rel else None
        if path and path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        elif path and (path.exists() or path.is_symlink()):
            path.unlink()
    fresh_history(template, f'bench: {variant} baseline')
    for command in plan.get('setup', []):
        passed, log = run_shell(command, template)
        if not passed:
            last = (log.strip().splitlines() or ['no output'])[-1]
            raise BenchError(f'setup command `{command}` failed in the {variant} variant: {last[:300]}')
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
    """Resume key of a run: the task, the variant key (HEAD, manifest, agentic version, install, setup), the agent
    command, and the caps. A saved run with another hash runs again."""
    data = json.dumps([task, plan.get('key') or variant_key(plan), plan.get('agent_cmd'), plan.get('seconds'),
                       plan.get('cap')], sort_keys=True)
    return hashlib.sha256(data.encode()).hexdigest()[:16]


def check_patterns(tasks):
    """Every diff-check pattern compiles with Python `re` (the documented syntax); a list of error lines."""
    errors = []
    for task in tasks:
        for key in ('diff_contains', 'diff_excludes', 'changed', 'unchanged'):
            for pattern in task.get(key) or []:
                try:
                    re.compile(pattern)
                except re.error as error:
                    errors.append(f"task '{task.get('id')}': {key}: bad regular expression '{pattern}': {error}")
    return errors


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
    safe_rmtree(project, out)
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
    tokens = None
    if host != CUSTOM:
        tokens = {'uncached': sum(r['uncached'] for r in measured), 'cached': sum(r['cached'] for r in measured),
                  'output': sum(r.get('output') or 0 for r in measured),
                  'complete': len(measured) == len(rows) and bool(rows), 'agents': rows}
    # The agent run is paid: from here on, every failure still writes its tokens and cost.
    paid = base | {'cap': session['cap'], 'exit': session['exit'], 'turns': session['turns'],
                   'elapsed_s': session['elapsed_s'], 'tokens': tokens,
                   'cost_usd': bench_sdlc.claude_cost(session['trace']) if host == 'claude' else None}
    try:
        stop_gate = gate_record(project)  # the Stop hook's verdict (agentic variant), before CI overwrites it
        commit_all(project, 'bench: agent result')
        verdict, diff = grade(task, project, start)
        (cell / 'diff.patch').write_text(diff)
        gate = run_gate(plan, project, start)
    except Exception as error:  # noqa: BLE001 - keep the paid run's record whatever grading hit
        return write_result(cell, paid | {'status': 'grading_error', 'reason': f'{type(error).__name__}: {error}'[:400]})
    status = 'passed' if verdict['passed'] else (session['cap'] or 'failed')
    result = paid | {'status': status, 'acceptance': verdict, 'gate': gate, 'stop_gate': stop_gate,
                     'verified_after_edit': bench_sdlc.verified_after_edit(session['events']),
                     'subagents': sum(1 for kind, _ in session['events'] if kind == 'spawn')}
    forget_host_state(host, project)
    return write_result(cell, result)


def run(plan):
    errors = check_patterns(plan['tasks'])
    if errors:
        raise BenchError('; '.join(errors))
    out = Path(plan['out'])
    templates = {}
    for variant in VARIANTS:
        info = prepare_variant(plan, variant)
        templates[variant] = out / 'variants' / variant
        print(json.dumps({'variant': variant, 'base': info['base'][:12], 'key': info['key']}), flush=True)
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
        except Exception as error:  # noqa: BLE001 - one broken run must not stop the others
            result = write_result(out / 'runs' / cell_name(host, task['id'], variant, run_no),
                                  {'host': host, 'task': task['id'], 'variant': variant, 'run': run_no,
                                   'hash': task_hash(task, plan), 'status': 'harness_error',
                                   'reason': f'{type(error).__name__}: {error}'[-400:]})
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
            group = [c for c in cells if c['host'] == host and c['variant'] == variant and c['status'] not in ERRORS]
            errors = sum(c['host'] == host and c['variant'] == variant and c['status'] in ERRORS for c in cells)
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
                'harness_errors': errors,
                'error_rate': errors / (errors + len(group)) if errors + len(group) else None})
    return rows


def compare(rows):
    """agentic minus plain per host, with a plain-words verdict that never overstates a small sample."""
    result = []
    for host in sorted({r['host'] for r in rows}):
        plain = next(r for r in rows if r['host'] == host and r['variant'] == 'plain')
        agentic = next(r for r in rows if r['host'] == host and r['variant'] == 'agentic')
        # Errors drop runs from n. When they hit one variant more, the remaining runs are no longer comparable.
        errors_differ = plain['harness_errors'] != agentic['harness_errors']
        warning = (f"Harness errors differ between variants (plain {plain['harness_errors']}, agentic "
                   f"{agentic['harness_errors']}): the comparison can be biased; read runs/*/result.json. "
                   if errors_differ else '')
        if not plain['n'] or not agentic['n']:
            result.append({'host': host, 'pass_delta': None, 'gate_delta': None, 'overlap': None,
                           'errors_differ': errors_differ,
                           'verdict': warning + 'No completed runs in one of the variants: no comparison.'})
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
                       'errors_differ': errors_differ, 'verdict': warning + verdict})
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
             f"{tasks} task(s) x {runs} run(s) per variant. Bench key `{plan.get('key') or variant_key(plan)}` "
             f"(HEAD, committed `.agentic.json`, agentic {plan.get('agentic_version') or 'unknown'}, install, setup).",
             '',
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
                         and c['status'] not in ERRORS]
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
              '- Harness errors (host crash, quota, untrusted hooks, grading error) are not in n. They are counted per '
              'variant; when the counts differ, the Difference section says so.',
              '- Tokens include the guidance that the agentic variant loads. Cost comes from the host CLI (Claude) '
              'or from API-equivalent prices; empty when unknown.',
              '- The tasks are yours. A different task set can give a different answer.']
    markdown = '\n'.join(lines) + '\n'
    (Path(out) / 'report.md').write_text(markdown)
    (Path(out) / 'report.json').write_text(json.dumps(
        {'project': plan['project'], 'head': plan['head'], 'key': plan.get('key'), 'hosts': plan['hosts'], 'runs': runs,
         'tasks': [t['id'] for t in plan['tasks']], 'summary': rows, 'difference': deltas, 'cells': cells},
        ensure_ascii=False, indent=2) + '\n')
    return markdown


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', type=Path, required=True, help='plan.json written by `agentic bench`')
    parser.add_argument('--report-only', action='store_true', help='Write the report from saved runs; no agent runs')
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text())
    try:
        plan['key'] = variant_key(plan)
        if not args.report_only:
            run(plan)
        print(report(plan, plan['out']))
    except (BenchError, OSError, subprocess.SubprocessError, RuntimeError, ValueError) as error:
        print(f'[bench] error: {error}', file=sys.stderr)
        return 2
    print(f"[bench] report: {Path(plan['out']) / 'report.md'}", file=sys.stderr)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
