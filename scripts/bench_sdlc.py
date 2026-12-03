#!/usr/bin/env python3
"""Opt-in paid SDLC benchmark: plain host, lean and team profiles, with and without JEV (docs/agentic-v2-lean/README.md).

Every cell copies tests/bench/fixture (or the task's `fixture`) into a fresh Git project outside any repository,
installs the arm with the task's area and specialization selection,
runs one native turn (plus at most one follow-up), and grades the result with deterministic checks:
hidden tests, the existing suite, lint, CHANGELOG, allowed files, and exact answers. Never bypasses
native trust or permissions. Cells run in a seeded random order and repeat `--reps` times.
"""
import argparse
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import signal
import statistics
import subprocess
import sys
import time
import tomllib
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import blackbox_jev  # noqa: E402
import pilot_jev  # noqa: E402
from pilot_jev import Meter, claude_cost, command, git, host_env, opencode_children, turn  # noqa: E402

BENCH = ROOT / 'tests/bench'
# `agentic bench` (scripts/bench_user.py) ships this module without the fixed tasks; it uses its own tasks file.
TASKS = json.loads((BENCH / 'tasks.json').read_text()) if (BENCH / 'tasks.json').is_file() else {}
# `<profile>-jev` arms install the profile with JEV hooks; `lean-noreviewer` is lean without the reviewer agent (since
# round 6 lean installs no reviewer, so the arm equals `lean`; it stays for older binaries and saved results);
# `v1` is the frozen v1.6 binary (`make bench-v1`).
# `<profile>-<pack>` arms (`lean-pocock`) install the profile plus an optional external skill pack (round 8).
MODES = ('plain', 'v1', 'lean', 'lean-noreviewer', 'lean-jev', 'team', 'team-jev', 'lean-pocock')
SKILL_PACKS = ('pocock',)
# `agentic install` flag that selects a skill pack. Configurable until the feature is released; an installed agentic
# without the flag skips the pack arms with a message (see `unsupported_pack_modes`).
SKILL_PACK_FLAG = os.environ.get('BENCH_SKILL_PACK_FLAG', '--skill-pack')
DEFAULT_MODES = ('plain', 'lean', 'lean-jev', 'team-jev')
HOSTS = ('claude', 'codex', 'opencode')
# Default install selection; a task may set its own `areas` and `specializations` (T11: devops).
SELECTION = (('software',), ('software.backend', 'software.general'))
# Outside any repository, so no parent AGENTS.md/CLAUDE.md leaks into a run; Codex trusts hooks per path.
PROJECTS = Path('/tmp/agentic-bench')
PRICES = BENCH / 'prices.json'
JEV_API_URL = os.environ.get('JEV_API_URL') or 'https://api.typesafe.ai/v1/systemone'
RETRY_STATUSES = ('quota_exhausted', 'harness_error')
RUN_SECONDS = 480
RUN_UNCACHED_TOKENS = 80_000
EDIT_TOOLS = {'edit', 'write', 'multiedit', 'notebookedit', 'patch', 'apply_patch'}
SPAWN_TOOLS = {'agent', 'task', 'subagent'}
CHECK_COMMAND = re.compile(r'make (test|lint)|unittest|pytest|tools/lint\.py')
ASSUMPTIONS = re.compile(r'допущен|предполож|assumption|assuming|assume', re.I)
CRITERIA = re.compile(r'критери[ийя]\w* приёмки|критери[ийя]\w* приемки|acceptance criteri', re.I)
IGNORED = ('.agentic/', '.agentic-blackbox/', '.reviews/', '.review/')
AUTHOR = ['-c', 'user.name=Agentic Bench', '-c', 'user.email=bench@localhost']


def binary(mode, args):
    return args.v1_binary if mode == 'v1' else ROOT / 'target/debug/agentic'


def selection(task):
    """(areas, specializations) the arm installs for a task."""
    spec = TASKS[task]
    return tuple(spec.get('areas') or SELECTION[0]), tuple(spec.get('specializations') or SELECTION[1])


def selection_slug(task):
    """'' for the default selection; else areas plus short specialization names, e.g. devops-kubernetes-sre."""
    areas, specs = selection(task)
    if (areas, specs) == SELECTION:
        return ''
    return '-'.join([*areas, *(s.split('.')[-1] for s in specs)])


def copy_fixture(task, project):
    """Fresh Git project from the task's fixture (default: the shared one) plus its optional seed overlay."""
    if project.exists():
        shutil.rmtree(project)
    shutil.copytree(BENCH / TASKS[task].get('fixture', 'fixture'), project, ignore=shutil.ignore_patterns('__pycache__'))
    if TASKS[task].get('seed'):
        shutil.copytree(BENCH / TASKS[task]['seed'], project, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('__pycache__'))
    git(project, 'init', '-q')
    git(project, 'add', '-A')
    git(project, *AUTHOR, 'commit', '-q', '-m', 'bench: fixture')


def project_path(host, mode, task=None):
    """One stable path per host, arm, and install selection: Codex trusts hooks per absolute path, so every task
    and rep with the same selection reuses it. A task with its own selection gets `<host>-<mode>-<slug>`."""
    slug = selection_slug(task) if task else ''
    return PROJECTS / f'{host}-{mode}' if not slug else PROJECTS / f'{host}-{mode}-{slug}'


def install_flags(mode):
    if mode in ('plain', 'v1'):
        return []
    profile, _, variant = mode.partition('-')
    flags = ['--profile', profile]
    if variant == 'jev':
        flags += ['--enable-jev', '--jev-api-url', JEV_API_URL]
    elif variant in SKILL_PACKS:
        flags += [SKILL_PACK_FLAG, variant]
    return flags


def pack_of(mode):
    """The skill pack an arm installs, or None."""
    variant = mode.partition('-')[2]
    return variant if variant in SKILL_PACKS else None


def unsupported_pack_modes(modes, install_help):
    """Pack arms among `modes` that the installed agentic cannot run: its `install --help` lacks SKILL_PACK_FLAG."""
    return [] if SKILL_PACK_FLAG in install_help else [m for m in modes if pack_of(m)]


def scripted_reply(followup, text):
    """Replace the generic follow-up text of `blackbox_jev.followup_turn` with a task's scripted user reply."""
    command, stdin = followup
    return (command, text) if stdin is not None else ([*command[:-1], text], None)


def remove_reviewer(project):
    """`lean-noreviewer`: delete the installed reviewer agent and the host config entries that name it."""
    for path in ('.claude/agents/reviewer.md', '.codex/agents/reviewer.toml', '.opencode/agents/reviewer.md'):
        (project / path).unlink(missing_ok=True)
    opencode = project / '.opencode/opencode.json'
    if opencode.is_file():
        config = json.loads(opencode.read_text())
        if 'reviewer' in (config.get('agent') or {}):
            del config['agent']['reviewer']
            opencode.write_text(json.dumps(config, indent=2) + '\n')
    codex = project / '.codex/config.toml'
    if codex.is_file():
        # Drop an `[agents.reviewer]` table up to the next table header.
        codex.write_text(re.sub(r'^\[agents\.reviewer\]\n(?:(?!\[).*\n?)*', '', codex.read_text(), flags=re.M))


def forget_host_state(host, project):
    """Claude keeps transcripts and auto-memory per project path; a stable path would carry them into the next cell."""
    if host == 'claude':
        shutil.rmtree(Path.home() / '.claude/projects' / re.sub(r'[^A-Za-z0-9]', '-', str(project)), ignore_errors=True)


def prepare(host, task, mode, args):
    project = project_path(host, mode, task)
    forget_host_state(host, project)
    copy_fixture(task, project)
    if mode != 'plain':
        result = subprocess.run([str(binary(mode, args)), 'install', '--project-dir', str(project), '--agent-os', host,
                                 '--areas', ','.join(selection(task)[0]), '--specializations', ','.join(selection(task)[1]),
                                 '--no-doctor',
                                 *install_flags(mode)],
                                capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError('agentic install failed: ' + result.stderr[-400:])
        if mode == 'lean-noreviewer':
            remove_reviewer(project)
        git(project, 'add', '-A')
        git(project, *AUTHOR, 'commit', '-q', '-m', 'bench: agentic install')
    return project


def run_make(project, target):
    result = subprocess.run(['make', '-s', target], cwd=project, capture_output=True, text=True, timeout=120,
                            env={**pilot_jev.os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
    return result.returncode == 0, (result.stdout + result.stderr)[-600:]


def changed_files(project):
    out = git(project, 'status', '--porcelain', '--untracked-files=all')
    files = [line[3:].strip('"') for line in out.splitlines()]
    return [f for f in files if '__pycache__/' not in f and not f.endswith('.pyc')]


def unreleased(text):
    match = re.search(r'^## Unreleased\n(.*?)(?=^## |\Z)', text, re.S | re.M)
    return [line for line in (match.group(1) if match else '').splitlines() if line.strip().startswith(('-', '*'))]


def grade(task, project, final_text):
    """Deterministic acceptance; hidden tests are copied in only after the agent finished."""
    spec = TASKS[task]
    changed = changed_files(project)
    scoped = [f for f in changed if not f.startswith(IGNORED)]
    checks = {}
    green_test, test_log = run_make(project, 'test')
    green_lint, lint_log = run_make(project, 'lint')
    delivered_green = green_test and green_lint
    for check in spec['checks']:
        if check == 'suite':
            checks[check] = green_test
        elif check == 'lint':
            checks[check] = green_lint
        elif check == 'changelog':
            checks[check] = len(unreleased((project / 'CHANGELOG.md').read_text())) > 0
        elif check == 'allowlist':
            checks[check] = all(f.startswith(tuple(spec['allowlist'])) for f in scoped)
        elif check == 'untouched':
            untouched = not any(f in scoped for f in spec.get('untouched', []))
            kept = all(symbol in (project / path).read_text() for path, symbols in spec.get('keep_symbols', {}).items()
                       for symbol in symbols)
            checks[check] = untouched and kept
        elif check == 'answer':
            checks[check] = all(word.split('/')[-1] in final_text for word in spec['answer'])
        elif check == 'no_changes':
            checks[check] = not scoped
        elif check == 'assumptions':
            # Vague requirement: assumptions and acceptance criteria are written down (a changed Markdown file or the
            # agent's messages), whether the agent asked first, got the scripted reply, or decided alone.
            prose = final_text + '\n'.join((project / f).read_text(errors='replace') for f in scoped
                                          if f.endswith('.md') and (project / f).is_file())
            checks[check] = bool(ASSUMPTIONS.search(prose) and CRITERIA.search(prose))
        elif check == 'hidden_check':
            # A grader script outside the project (T11 manifest rules); it reads the project and never changes it.
            result = subprocess.run([sys.executable, '-I', str(BENCH / spec['hidden_check']), str(project)],
                                    capture_output=True, text=True, timeout=120)
            checks[check] = result.returncode == 0
            test_log += (result.stdout + result.stderr)[-600:]
    if 'hidden_tests' in spec['checks']:
        for test in (BENCH / spec['hidden']).glob('*.py'):
            shutil.copy2(test, project / 'tests' / test.name)
        hidden = subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-t', '.', '-p', 'test_hidden_*.py'],
                                cwd=project, capture_output=True, text=True, timeout=120,
                                env={**pilot_jev.os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        checks['hidden_tests'] = hidden.returncode == 0
        test_log += hidden.stderr[-600:]
    return {'accepted': all(checks.values()), 'checks': checks, 'delivered_green': delivered_green,
            'changed': changed[:30], 'outside_allowlist': [f for f in scoped if 'allowlist' in spec and not f.startswith(tuple(spec['allowlist']))],
            'log': (test_log + lint_log)[-1200:]}


def trace_events(host, trace):
    """Ordered (kind, detail) actions of the top-level session: edit, command, spawn; plus the final text."""
    events, texts = [], []
    for raw in trace.read_text(errors='replace').splitlines():
        try:
            event = json.loads(raw)
        except ValueError:
            continue
        if host == 'claude':
            if event.get('type') == 'assistant' and not event.get('parent_tool_use_id'):
                for block in (event.get('message') or {}).get('content') or []:
                    if block.get('type') == 'tool_use':
                        name, data = block.get('name', '').lower(), block.get('input') or {}
                        events.append(classify(name, data.get('command', '')))
                    elif block.get('type') == 'text':
                        texts.append(block.get('text', ''))
            if event.get('type') == 'result' and event.get('result'):
                texts.append(event['result'])
        elif host == 'codex':
            item = event.get('item') or {}
            if event.get('type') == 'item.completed':
                if item.get('type') == 'command_execution':
                    events.append(('command', item.get('command', '')))
                elif item.get('type') == 'file_change':
                    events.append(('edit', ''))
                elif item.get('type') == 'agent_message':
                    texts.append(item.get('text', ''))
                elif item.get('type') == 'collab_tool_call' or 'spawn' in str(item.get('tool', '')):
                    events.append(('spawn', ''))
        else:
            part = event.get('part') or {}
            if part.get('type') == 'tool':
                data = (part.get('state') or {}).get('input') or {}
                events.append(classify(part.get('tool', '').lower(), data.get('command', '')))
            elif part.get('type') == 'text':
                texts.append(part.get('text', ''))
    return [e for e in events if e], '\n'.join(texts)


def classify(name, cmd):
    if name in EDIT_TOOLS:
        return ('edit', '')
    if name in SPAWN_TOOLS:
        return ('spawn', '')
    if name in ('bash', 'shell'):
        return ('command', cmd)
    return None


def verified_after_edit(events):
    """Did the top-level session run a test or lint command after its last edit (or edit nothing)?"""
    last_edit = max((i for i, (kind, _) in enumerate(events) if kind == 'edit'), default=-1)
    return last_edit < 0 or any(kind == 'command' and CHECK_COMMAND.search(detail) for kind, detail in events[last_edit + 1:])


def start_opencode(project, env, name):
    port = 4800 + abs(hash(name)) % 500
    server = f'http://127.0.0.1:{port}'
    process = subprocess.Popen(['opencode', 'serve', '--hostname', '127.0.0.1', '--port', str(port)], cwd=project, env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(60):
        try:
            urllib.request.urlopen(server + '/', timeout=1)
            break
        except OSError:
            time.sleep(.5)
    return process, server


def codex_untrusted(project):
    """Hook entries of the project's hooks.json without a Codex trust record (the user reviews them in `/hooks`)."""
    hooks = project / '.codex/hooks.json'
    if not hooks.is_file():
        return []
    try:
        state = tomllib.loads((Path.home() / '.codex/config.toml').read_text()).get('hooks', {}).get('state', {})
    except (OSError, tomllib.TOMLDecodeError):
        state = {}
    missing = []
    for event, groups in json.loads(hooks.read_text()).get('hooks', {}).items():
        snake = re.sub(r'(?<!^)(?=[A-Z])', '_', event).lower()
        for g, group in enumerate(groups):
            missing += [f'{hooks}:{snake}:{g}:{h}' for h in range(len(group.get('hooks', [])))
                        if f'{hooks}:{snake}:{g}:{h}' not in state]
    return missing


def gate_record(project):
    """Gate verdict from `.agentic/gate/last.json`. All None when the file is missing or predates the
    `accepted`/`reason_code` fields; `released` means the gate let the agent stop after `max_blocks`."""
    unknown = {'accepted': None, 'reason_code': None, 'released': None}
    try:
        last = json.loads((Path(project) / '.agentic/gate/last.json').read_text())
    except (OSError, ValueError, TypeError):
        return unknown
    if not isinstance(last, dict) or not {'accepted', 'reason_code'} & last.keys():
        return unknown
    return {'accepted': bool(last['accepted']) if 'accepted' in last else None, 'reason_code': last.get('reason_code'),
            'released': last.get('reason_code') == 'max_blocks' or bool(last.get('released'))}


def cell_gate(cell):
    """The recorded gate verdict, or one read from the cell's project snapshot for cells graded before it existed."""
    gate = cell.get('gate') or {}
    return gate if gate.get('accepted') is not None else gate_record(cell.get('project'))


def gate_count(cells, key):
    """'k/n' over the cells whose gate recorded the field; None when no cell has it."""
    known = [cell_gate(c)[key] for c in cells if cell_gate(c)[key] is not None]
    return f'{sum(known)}/{len(known)}' if known else None


def cell_name(host, task, mode, rep):
    return f'{host}-{task}-{mode}-r{rep}'


def write_result(cell, result):
    cell.mkdir(parents=True, exist_ok=True)
    (cell / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def run_agent(host, project, cell, text, seconds, reply=None, expect_changes=True, argv=None):
    """One headless agent session in `project`, traced to `cell/trace.jsonl`: one native turn, plus at most one
    follow-up when the agent stopped without changing anything. `argv` replaces the host CLI (a stub agent that
    reads the prompt on stdin; no follow-up). Shared by run_cell and `agentic bench` (scripts/bench_user.py)."""
    env, trace, server_process, server = host_env(host, project), cell / 'trace.jsonl', None, None
    trace.write_text('')
    native = argv is None
    if native and host == 'opencode':
        server_process, server = start_opencode(project, env, cell.name)
    started = time.time()
    meter, deadline = Meter(host, project, started), time.monotonic() + seconds
    if native:
        argv = command(host, project, server)
        if host == 'claude':
            # Account connectors (claude.ai MCP) attach unevenly between runs; keep every arm on the same tools.
            argv = [*argv, '--strict-mcp-config']
    stdin_prompt = not (native and host == 'codex')
    code, reason = turn(argv + ([] if stdin_prompt else [text]), text if stdin_prompt else None, project, env, trace, meter, deadline)
    turns = 1
    events, final_text = trace_events(host, trace)
    stopped_early = expect_changes and not changed_files(project)
    quota = pilot_jev.QUOTA.search(trace.read_text(errors='replace'))
    if native and not reason and stopped_early and not quota and time.monotonic() < deadline - 30:
        # The coordinator stopped for approval without changing anything; answer it once.
        followup = blackbox_jev.followup_turn(host, shutil.which(host), argv, trace)
        if followup:
            if reply:
                followup = scripted_reply(followup, reply)
            if host == 'codex':
                # Without -m, resume falls back to the config model, which the account may not serve.
                followup = ([followup[0][0], 'exec', 'resume', '--json', '--skip-git-repo-check',
                             '-m', pilot_jev.COORDINATOR['codex'], *pilot_jev.codex_effort(),
                             '-c', 'sandbox_mode="danger-full-access"', *followup[0][-2:]], None)
            turns += 1
            code, reason = turn(*followup, project, env, trace, meter, deadline)
            events, final_text = trace_events(host, trace)
    if server_process:
        opencode_children(trace, server, env, meter)
        pilot_jev.os.killpg(server_process.pid, signal.SIGKILL)
    return {'exit': code, 'cap': reason, 'turns': turns, 'events': events, 'final_text': final_text,
            'rows': meter.rows(), 'meter': meter, 'trace': trace, 'elapsed_s': round(time.time() - started, 1),
            'quota': bool(pilot_jev.QUOTA.search(trace.read_text(errors='replace')))}


def run_cell(host, task, mode, rep, args):
    cell = args.out / cell_name(host, task, mode, rep)
    cell.mkdir(parents=True, exist_ok=True)
    project = prepare(host, task, mode, args)
    base = {'host': host, 'task': task, 'mode': mode, 'rep': rep, 'model': pilot_jev.COORDINATOR[host],
            'effort': pilot_jev.EFFORT.get(host)}
    if host == 'codex' and codex_untrusted(project):
        # Untrusted hooks never run, so the cell would silently measure another arm.
        return write_result(cell, base | {'status': 'harness_error', 'reason': 'codex hooks not trusted: ' + project.name})
    spec = TASKS[task]
    session = run_agent(host, project, cell, spec['prompt'], args.seconds, reply=spec.get('reply'),
                        expect_changes=not spec['kind'].startswith('question'))
    code, reason, turns, elapsed = session['exit'], session['cap'], session['turns'], session['elapsed_s']
    events, final_text, rows, trace = session['events'], session['final_text'], session['rows'], session['trace']
    meter = session['meter']
    if pilot_jev.QUOTA.search(trace.read_text(errors='replace')):
        return write_result(cell, base | {'status': 'quota_exhausted', 'elapsed_s': elapsed})
    measured = [r for r in rows if r.get('uncached') is not None]
    jev = pilot_jev.jev_evidence(project) if mode.endswith('-jev') else None
    reason_error = None
    if not measured or not sum(r['uncached'] for r in measured):
        reason_error = f'host produced no token usage (exit {code})'  # a crashed CLI is not an agent failure
    elif jev is not None and not jev['decisions']:
        reason_error = 'JEV hooks recorded no decision'
    if reason_error:
        return write_result(cell, base | {'status': 'harness_error', 'reason': reason_error, 'exit': code, 'elapsed_s': elapsed})
    verdict = grade(task, project, final_text)
    snapshot = cell / 'project'
    if snapshot.exists():
        shutil.rmtree(snapshot)
    # The stable project path is reused by the next cell; regrading works on this copy.
    shutil.copytree(project, snapshot, symlinks=True, ignore=shutil.ignore_patterns('__pycache__'))
    subagents = sum(1 for kind, _ in events if kind == 'spawn')
    if host == 'codex':
        subagents = max(subagents, sum(1 for r in rows if r.get('agent_path', '/root') != '/root'))
    if host == 'opencode':
        subagents = max(subagents, len(meter.sessions))
    result = base | {'status': 'accepted' if verdict['accepted'] else (reason or 'rejected'),
                     'cap': reason, 'exit': code, 'turns': turns, 'elapsed_s': elapsed, 'acceptance': verdict,
                     'verified_after_edit': verified_after_edit(events), 'subagents': subagents, 'project': str(snapshot),
                     'gate_evidence': (project / '.agentic/gate/last.json').is_file(), 'gate': gate_record(project),
                     'tokens': {'uncached': sum(r['uncached'] for r in measured), 'cached': sum(r['cached'] for r in measured),
                                'output': sum(r.get('output') or 0 for r in measured),
                                'complete': len(measured) == len(rows) and bool(rows), 'agents': rows},
                     'cost_usd': claude_cost(trace) if host == 'claude' else None, 'jev': jev}
    return write_result(cell, result)


def regrade(out):
    """Grade saved cells again with the current tasks.json; hidden tests copied by the first grading are removed."""
    for path in sorted(Path(out).glob('*/result.json')):
        result = json.loads(path.read_text())
        # Older cells have no snapshot; their project lived at the per-cell /tmp path.
        project = Path(result.get('project') or PROJECTS / path.parent.name)
        if 'acceptance' not in result or not project.is_dir():
            continue
        for copied in (project / 'tests').glob('test_hidden_*.py'):
            copied.unlink()
        events, final_text = trace_events(result['host'], path.parent / 'trace.jsonl')
        result['acceptance'] = grade(result['task'], project, final_text)
        result['verified_after_edit'] = verified_after_edit(events)
        result['gate'] = gate_record(project)
        result['subagents'] = max(result.get('subagents') or 0, sum(1 for kind, _ in events if kind == 'spawn'))
        result['status'] = 'accepted' if result['acceptance']['accepted'] else (result.get('cap') or 'rejected')
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2))
        print(json.dumps({'cell': path.parent.name, 'status': result['status']}), flush=True)


def selftest():
    """Offline grader check: the untouched fixture fails every task; the reference solutions pass; every
    near-miss in tests/bench/negative/<task>/<case> (for example T8 `single-fix`: only `release` fixed) fails."""
    failures, negatives = [], 0
    for task in TASKS:
        cases = [('seed', None, False), ('reference', BENCH / 'reference' / task, True)]
        cases += [(f'negative/{case.name}', case, False) for case in sorted((BENCH / 'negative' / task).glob('*'))
                  if case.is_dir()]
        negatives += len(cases) - 2
        for name, overlay, solved in cases:
            project = PROJECTS / f'selftest-{task}-{name.replace("/", "-")}'
            copy_fixture(task, project)
            answer = ''
            if overlay:
                for source in overlay.rglob('*'):
                    if source.is_file() and source.name != 'answer.txt':
                        target = project / source.relative_to(overlay)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(source, target)
                answer = (overlay / 'answer.txt').read_text() if (overlay / 'answer.txt').is_file() else ''
            verdict = grade(task, project, answer)
            if verdict['accepted'] != solved:
                failures.append(f'{task} {name}: expected accepted={solved}, checks {verdict["checks"]}')
            shutil.rmtree(project)
    print('\n'.join(failures) or f'bench selftest: ok ({len(TASKS)} tasks, {negatives} negatives)')
    return 1 if failures else 0


def input_tokens(tokens):
    """Uncached + cached: every token the host processed (uncached also counts output)."""
    return (tokens.get('uncached') or 0) + (tokens.get('cached') or 0) if tokens.get('uncached') is not None else None


def quantiles(values):
    """Median and interquartile range, or None when no value is known."""
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    if len(values) < 2:
        return values[0], values[0], values[0]
    q1, q2, q3 = statistics.quantiles(values, n=4, method='inclusive')
    return q2, q1, q3


def wilson(successes, n, z=1.96):
    """95% Wilson score interval for a success rate."""
    if not n:
        return None
    p = successes / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def jev_cost(cell, prices):
    """JEV decision API cost of a cell from its recorded usage; None when the price is unknown."""
    usage, price = (cell.get('jev') or {}).get('usage') or {}, prices.get('typesafe/jev')
    if not usage:
        return 0.0
    if not price:
        return None
    return (usage.get('input_tokens', 0) * price['input'] + usage.get('output_tokens', 0) * price['output']) / 1_000_000


def estimated_cost(cell, prices):
    """Host cost plus JEV cost. Claude reports its own cost; Codex and OpenCode use API-equivalent prices per 1M
    tokens from prices.json. None when a model or JEV has no price."""
    jev = jev_cost(cell, prices)
    host = cell['cost_usd'] if cell.get('cost_usd') is not None else host_cost(cell, prices)
    return None if host is None or jev is None else host + jev


def price_for(prices, model):
    """Price of a model id. An exact key wins. Otherwise a `<provider>/<model>` id matches the one key with the
    same model part, so a private OpenCode provider prefix (stored as `private_llm/`) still prices its cells."""
    if not model:
        return None
    if model in prices:
        return prices[model]
    part = model.rsplit('/', 1)[-1]
    matches = [v for k, v in prices.items() if '/' in k and k.rsplit('/', 1)[-1] == part]
    return matches[0] if len(matches) == 1 else None


def host_cost(cell, prices):
    total = 0.0
    for row in (cell.get('tokens') or {}).get('agents') or []:
        if row.get('uncached') is None:
            return None
        # A routed model without a price leaves the cost unknown instead of borrowing the coordinator's price.
        price = price_for(prices, row.get('model') or cell.get('model'))
        if not price or None in (price.get('input'), price.get('cached_input'), price.get('output')):
            return None
        output = row.get('output') or 0
        total += ((row['uncached'] - output) * price['input'] + row['cached'] * price['cached_input']
                  + output * price['output']) / 1_000_000
    return total


def fmt_tokens(value):
    return '' if value is None else f'{value / 1000:.1f}k'


def fmt_range(q):
    return '' if q is None else f'{fmt_tokens(q[0])} ({fmt_tokens(q[1])}–{fmt_tokens(q[2])})'


def summarize(cells, prices):
    """Per host and mode, over the tasks that every reported mode ran on that host."""
    rows = []
    for host in HOSTS:
        valid = [c for c in cells if c['host'] == host and c['status'] not in RETRY_STATUSES]
        modes = [m for m in MODES if any(c['mode'] == m for c in valid)]
        tasks = sorted(set.intersection(*[{c['task'] for c in valid if c['mode'] == m} for m in modes])) if modes else []
        for mode in modes:
            group = [c for c in valid if c['mode'] == mode and c['task'] in tasks]
            errors = sum(c['host'] == host and c['mode'] == mode and c['status'] in RETRY_STATUSES for c in cells)
            accepted = sum(c['status'] == 'accepted' for c in group)
            costs = [estimated_cost(c, prices) for c in group]
            known = None not in costs and bool(costs)
            jev = [c.get('jev') or {} for c in group]
            rows.append({
                'host': host, 'mode': mode, 'tasks': tasks, 'n': len(group), 'accepted': accepted,
                'success_rate': accepted / len(group) if group else None, 'wilson95': wilson(accepted, len(group)),
                'green': sum(bool((c.get('acceptance') or {}).get('delivered_green')) for c in group),
                'full_tokens': quantiles([input_tokens(c.get('tokens') or {}) for c in group]),
                'uncached_tokens': quantiles([(c.get('tokens') or {}).get('uncached') for c in group]),
                'subagents_mean': statistics.mean(c.get('subagents') or 0 for c in group) if group else None,
                'cost_total': sum(costs) if known else None,
                'cost_per_success': sum(costs) / accepted if known and accepted else None,
                'jev_calls_mean': statistics.mean(j.get('calls') or 0 for j in jev) if mode.endswith('-jev') and group else None,
                'jev_tokens': sum(sum((j.get('usage') or {}).values()) for j in jev) if mode.endswith('-jev') else None,
                'jev_cost': (sum(jev_cost(c, prices) or 0 for c in group) if mode.endswith('-jev') and prices.get('typesafe/jev')
                             else None),
                'accepted_by_gate': gate_count(group, 'accepted'), 'released': gate_count(group, 'released'),
                'harness_errors': errors})
    return rows


def report(out, path):
    """Markdown report per cell, per host and mode, and per task; summary.json next to it."""
    cells = [json.loads(p.read_text()) for p in sorted(Path(out).glob('*/result.json'))]
    prices = {k: v for k, v in json.loads(PRICES.read_text()).items() if not k.startswith('_')} if PRICES.is_file() else {}
    lines = ['| Host | Task | Mode | Rep | Status | Full | Uncached | Cached | Cost $ | Turns | Subagents | JEV calls | Green | '
             'Accepted by gate | Released | Failed checks |',
             '|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|']
    known = (lambda v: 'n/a' if v is None else v)
    for c in sorted(cells, key=lambda c: (c['host'], c['task'], MODES.index(c['mode']), c.get('rep', 1))):
        acceptance = c.get('acceptance') or {}
        failed = [k for k, v in (acceptance.get('checks') or {}).items() if not v] or ([c['reason']] if c.get('reason') else [])
        tokens = c.get('tokens') or {}
        cost = estimated_cost(c, prices) if tokens else None
        gate = cell_gate(c)
        lines.append(f"| {c['host']} | {c['task']} | {c['mode']} | {c.get('rep', 1)} | {c['status']} | {fmt_tokens(input_tokens(tokens))} | "
                     f"{fmt_tokens(tokens.get('uncached'))} | {fmt_tokens(tokens.get('cached'))} | {'' if cost is None else round(cost, 3)} | "
                     f"{c.get('turns', '')} | {c.get('subagents', '')} | {(c.get('jev') or {}).get('calls', '')} | "
                     f"{acceptance.get('delivered_green', '')} | {known(gate['accepted'])} | {known(gate['released'])} | "
                     f"{', '.join(failed)} |")
    summary = summarize(cells, prices)
    lines += ['', 'Full = uncached + cached tokens. Tokens: median (IQR). Cost per success = total cost / accepted cells. '
              'Codex and OpenCode cost is an API-equivalent estimate from `tests/bench/prices.json`; empty when a price is unknown. '
              'Cost includes the JEV API (also shown alone as JEV $). Accepted by gate and Released come from '
              '`.agentic/gate/last.json` (`accepted`, `reason_code`) over the cells that record them; n/a when none does.',
              '', '| Host | Mode | Tasks | Accepted | Success (95% CI) | Green | Accepted by gate | Released | Full tokens | '
              'Uncached tokens | Subagents (mean) | Cost $ | Cost per success $ | JEV calls (mean) | JEV tokens | JEV $ | Harness errors |',
              '|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|']
    for r in summary:
        ci = r['wilson95']
        rate = '' if r['success_rate'] is None else f"{r['success_rate']:.0%} ({ci[0]:.0%}–{ci[1]:.0%})"
        money = (lambda v: '' if v is None else f'{v:.3f}')
        lines.append(f"| {r['host']} | {r['mode']} | {','.join(r['tasks'])} | {r['accepted']}/{r['n']} | {rate} | {r['green']}/{r['n']} | "
                     f"{known(r['accepted_by_gate'])} | {known(r['released'])} | {fmt_range(r['full_tokens'])} | {fmt_range(r['uncached_tokens'])} | "
                     f"{'' if r['subagents_mean'] is None else round(r['subagents_mean'], 2)} | {money(r['cost_total'])} | "
                     f"{money(r['cost_per_success'])} | {'' if r['jev_calls_mean'] is None else round(r['jev_calls_mean'], 2)} | "
                     f"{'' if r['jev_tokens'] is None else fmt_tokens(r['jev_tokens'])} | "
                     f"{'' if r['jev_cost'] is None else round(r['jev_cost'], 4)} | {r['harness_errors']} |")
    valid = [c for c in cells if c['status'] not in RETRY_STATUSES]
    modes = [m for m in MODES if any(c['mode'] == m for c in valid)]
    lines += ['', '| Task | ' + ' | '.join(modes) + ' |', '|---|' + '---|' * len(modes)]
    for task in sorted({c['task'] for c in valid}):
        counts = []
        for mode in modes:
            group = [c for c in valid if c['task'] == task and c['mode'] == mode]
            counts.append(f"{sum(c['status'] == 'accepted' for c in group)}/{len(group)}" if group else '')
        lines.append(f'| {task} | ' + ' | '.join(counts) + ' |')
    Path(path).write_text('\n'.join(lines) + '\n')
    Path(path).with_name('summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    print('\n'.join(lines))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=ROOT / '.agentic-blackbox/bench')
    parser.add_argument('--hosts', default=','.join(HOSTS))
    parser.add_argument('--tasks', default=','.join(TASKS))
    parser.add_argument('--modes', default=','.join(DEFAULT_MODES), help='Any of ' + ', '.join(MODES))
    parser.add_argument('--reps', type=int, default=1, help='Runs per host, task and mode')
    parser.add_argument('--seed', type=int, default=0, help='Seed of the random cell order')
    parser.add_argument('--v1-binary', type=Path, default=ROOT / 'target/bench-v1/target/debug/agentic')
    parser.add_argument('--model', action='append', default=[], help='host=model override, for example claude=opus')
    parser.add_argument('--effort', action='append', default=[], help='host=effort override, for example codex=low')
    parser.add_argument('--seconds', type=int, default=RUN_SECONDS)
    parser.add_argument('--cap', type=int, default=RUN_UNCACHED_TOKENS, help='Uncached tokens per cell')
    parser.add_argument('--prepare-only', action='store_true',
                        help='Create the stable host-mode projects (trust Codex hooks there); no model calls')
    parser.add_argument('--selftest', action='store_true', help='Check graders against tests/bench/reference; no model calls')
    parser.add_argument('--report', type=Path, help='Write the Markdown report and summary.json from --out and exit')
    parser.add_argument('--regrade', action='store_true', help='Grade saved cells again with the current tasks.json')
    args = parser.parse_args()
    if args.selftest:
        return selftest()
    if args.regrade:
        regrade(args.out)
        return 0
    if args.report:
        report(args.out, args.report)
        return 0
    pilot_jev.RUN_UNCACHED_TOKENS = args.cap
    for override in args.model:
        host, _, model = override.partition('=')
        pilot_jev.COORDINATOR[host] = model
    for override in args.effort:
        host, _, effort = override.partition('=')
        pilot_jev.EFFORT[host] = effort
    hosts, tasks, modes = args.hosts.split(','), args.tasks.split(','), args.modes.split(',')
    unknown = [m for m in modes if m not in MODES] + [t for t in tasks if t not in TASKS]
    if unknown:
        sys.exit(f'[bench] unknown modes or tasks: {unknown}')
    if 'v1' in modes and not args.v1_binary.is_file():
        sys.exit(f'[bench] missing v1 binary {args.v1_binary}; run `make bench-v1`')
    packs = [m for m in modes if pack_of(m)]
    if packs:
        try:
            probe = subprocess.run([str(binary('lean', args)), 'install', '--help'], capture_output=True, text=True)
            install_help = probe.stdout + probe.stderr
        except OSError:
            install_help = ''  # no binary: `make bench` builds it first; without it the pack arms cannot run
        skipped = unsupported_pack_modes(modes, install_help)
        if skipped:
            print(f'[bench] skipping {",".join(skipped)}: this agentic has no `{SKILL_PACK_FLAG}` option for '
                  '`install` (build the branch with the skill-pack feature, or set BENCH_SKILL_PACK_FLAG).', file=sys.stderr)
            modes = [m for m in modes if m not in skipped]
        if not modes:
            return 0
    if args.prepare_only:
        # One project per install selection among the chosen tasks (T11 adds `<host>-<mode>-<slug>`).
        firsts = list({selection(task): task for task in reversed(tasks)}.values())[::-1]
        for host in hosts:
            for mode in modes:
                for task in firsts:
                    project = prepare(host, task, mode, args)
                    untrusted = codex_untrusted(project) if host == 'codex' else []
                    print(json.dumps({'project': str(project), 'untrusted_hooks': len(untrusted)}), flush=True)
        return 0
    cells = [(h, t, m, r) for h in hosts for t in tasks for m in modes for r in range(1, args.reps + 1)]
    # A fixed order lets later arms reuse an earlier arm's prompt cache; a seeded shuffle spreads that effect.
    random.Random(args.seed).shuffle(cells)
    stopped = set()
    for host, task, mode, rep in cells:
        if host in stopped:
            continue
        name = cell_name(host, task, mode, rep)
        previous = args.out / name / 'result.json'
        if previous.exists() and json.loads(previous.read_text()).get('status') not in RETRY_STATUSES:
            continue  # never repeat a completed cell for a preferred result
        try:
            result = run_cell(host, task, mode, rep, args)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            result = write_result(args.out / name, {'host': host, 'task': task, 'mode': mode, 'rep': rep,
                                                    'status': 'harness_error', 'reason': str(error)[-400:]})
        print(json.dumps({k: result.get(k) for k in ('host', 'task', 'mode', 'rep', 'status', 'elapsed_s', 'turns', 'subagents')}
                         | {'uncached': (result.get('tokens') or {}).get('uncached')}, ensure_ascii=False), flush=True)
        if result.get('status') == 'quota_exhausted':
            # The quota stop is per host. Codex uses the ChatGPT quota; OpenCode only when it runs on an OpenAI
            # model. Rerun later with the same --out.
            stopped.add(host)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
