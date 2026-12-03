#!/usr/bin/env python3
"""Agentic quality gate for Claude Code, Codex, OpenCode, and GitHub Copilot (Stop only; docs/agentic-v2-lean/README.md).

`--event stop`: when the working tree changed since install (`.agentic/gate/baseline.json` holds the hashes of
files that were uncommitted then), run the project checks; on failure ask the agent to continue
with the output (Stop `{"decision": "block", "reason": ...}`). It also asks once for a CHANGELOG entry when
source files changed. Every Stop writes `.agentic/gate/last.json` with `accepted` and `reason_code`.
One stop can reach the gate twice (VS Code Copilot also runs the `.claude/settings.json` hooks): a second stop
within `STOP_REUSE_SECONDS` of the last one, on the same tree, gets the same answer without new checks or counts.
`--event guard`: deny secret reads, force pushes, and recursive deletes outside the project (PreToolUse
`permissionDecision: deny`); ask the user before commands that touch production (`guard.confirm`). Codex hooks
cannot ask, so on Codex a confirm rule denies. The database guard reads the Bash command, its heredocs, and the
script files it runs: write or maintenance SQL against a non-local database is denied, a connection with
credentials from the environment (.env) asks, and plan mode denies any non-local connection (`guard.db`).
Settings: optional `.agent/gate.json` {"commands": ["make test"], "changelog": true, "max_blocks": 3,
"guard": {"defaults": true, "confirm": [...], "prod_context_pattern": "prod", "prod_hosts": [],
"db": {"mode": "ask", "write": "deny"}}}.
`--event start`: when the checkout is older than the origin default branch (local refs only, no fetch), add one
line of SessionStart `additionalContext`; the rule and text match `src/gitstate.rs`. It also asks the agentic binary
(`agentic __update-check`, `src/update_check.rs`) whether a newer release exists; at most once per interval the
answer adds a user notice (`systemMessage` on Claude Code and Codex) and one more context line.
`--event ci` (`agentic gate --ci`, docs/gate-ci.md): the Stop checks and CHANGELOG rule on the diff from the merge
base of `--base` to HEAD, plus secret checks on the diff and optional docs coverage; writes the record, prints a
markdown summary, and exits 0 (accepted), 1 (not accepted), or 2 (setup error). Standard library only.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

RUNTIME_DIRS = ('.agentic/', '.agentic-blackbox/', '.reviews/', '.git/')
NOT_SOURCE = re.compile(r'(^|/)(tests?|docs?)/|(^|/)test_[^/]*$|_test\.\w+$|\.md$|^CHANGELOG')
SECRET = re.compile(r'(^|/)\.env(\.(?!example$|sample$|template$)[^/]*)?$|(^|/)(id_rsa|id_ed25519)$|\.pem$')
FORCE_PUSH = re.compile(r'\bgit\s+push\b.*(\s--force(?!-with-lease)\b|\s-f\b)')
RECURSIVE_RM = re.compile(r'\brm\s+(-\w*r\w*f\w*|-\w*f\w*r\w*|--recursive)\b')
CHECK_TIMEOUT = 600
SCHEMA_VERSION = 1
HISTORY_MAX_LINES = 1000
HISTORY_MAX_BYTES = 1_000_000
HISTORY_MAX_LINE = 64_000
STOP_REUSE_SECONDS = float(os.environ.get('AGENTIC_GATE_STOP_REUSE_SECONDS') or 10)  # tests set 0
STOP_LOCK_SECONDS = 960  # longer than the 900 s Stop hook timeout: an older lock is stale
STOP_LOCK_WAIT_SECONDS = 300  # a live owner: wait this long, then run without the lock
STOP_LOCK_UNREADABLE_SECONDS = 30  # a lock without a readable owner PID
TAIL_LINES = 40
KUBE_TOOLS = ('kubectl', 'helm', 'oc')
KUBE_CONTEXT_FLAGS = ('--context', '--kube-context')
DB_TOOLS = ('psql', 'pg_dump', 'pg_restore', 'mysql', 'mysqldump')
DB_URI = re.compile(r'^(?:postgres(?:ql)?|mysql)://(?:[^@/]*@)?(\[[^\]]+\]|[^:/?,]+)')
SEPARATORS = {';', '&', '&&', '|', '||', '(', ')', ';;', '|&'}
WRAPPERS = ('sudo', 'env', 'time', 'command', 'exec', 'nohup', 'watch', 'xargs', 'timeout')
ASK_HOSTS = ('claude', 'opencode')

# Database guard: signals in the Bash command, its heredocs, and the script files it runs.
DB_CLIENTS = ('psql', 'pg_dump', 'pg_restore', 'mysql', 'mysqldump', 'redis-cli', 'mongosh', 'clickhouse-client')
DB_CLIENT_WORD = re.compile(r'(?<![\w.-])(?:' + '|'.join(map(re.escape, DB_CLIENTS)) + r')(?![\w.-])')
DB_CONNECT = re.compile(
    r'\bpsycopg2?\s*\.\s*(?:connect|(?:Async)?Connection\s*\.\s*connect)\b'
    r'|\bfrom\s+(?:psycopg2?|asyncpg|pymysql)\s+import\b[^\n]*\bconnect\b'
    r'|\basyncpg\s*\.\s*(?:connect|create_pool)\b|\bcreate_(?:async_)?engine\s*\('
    r'|\bpymysql\s*\.\s*connect\b|\bmysql\s*\.\s*connector\s*\.\s*connect\b'
    r'|\bredis\s*\.\s*(?:Strict)?Redis\s*\(|\bredis\s*\.\s*from_url\b'
    r'|\bpymongo\s*\.\s*MongoClient\b|\bMongoClient\s*\(|\bclickhouse_connect\b')
DB_ENV_NAME = r'\w*(?:DSN|DATABASE_URL|DB_|PG|PSQL|MYSQL|REDIS|MONGO)\w*'
ENV_CREDS = re.compile(
    r'\b(?:load_dotenv|dotenv_values|find_dotenv)\b|\bdotenv\b[^\n]{0,40}\bconfig\b'
    r'|(?:^|[\s;&|(])(?:source|\.)\s+[\'"]?[^\s;&|\'"]*\.env\b|--env-file\b|\$\(\s*cat\s+[^\s)]*\.env\b'
    rf'|\bos\s*\.\s*(?:environ\s*(?:\.\s*get\s*\(|\[)|getenv\s*\()\s*[\'"]{DB_ENV_NAME}[\'"]'
    rf'|\bprocess\s*\.\s*env\s*(?:\.|\[\s*[\'"]){DB_ENV_NAME}|\$\{{?{DB_ENV_NAME}', re.M)
DB_URL = re.compile(r'\b(?:postgres(?:ql)?|mysql|mariadb|rediss?|mongodb(?:\+srv)?|clickhouse)(?:\+\w+)?://'
                    r'(?:[^@/\s\'"]*@)?(\[[^\]\s]*\]|[^:/?,\s\'"]*)', re.I)
HOST_KEY = re.compile(r'\bhost\s*=\s*[\'"]?([^\s\'",;)]+)', re.I)
SQLITE = re.compile(r'\bsqlite', re.I)
LOCAL_HOSTS = ('', 'localhost', '::1', '0.0.0.0', 'host.docker.internal')
WRITE_SQL = re.compile(r'''(?:
    \bVACUUM\b | \bREINDEX\b | \bREFRESH\s+MATERIALIZED\s+VIEW\b
  | \bCLUSTER(?:\s+VERBOSE)?(?:\s+[\w."]+(?:\s+USING\s+[\w."]+)?)?\s*[;"']
  | \bDROP\s+(?:TABLE|INDEX|VIEW|MATERIALIZED\s+VIEW|SCHEMA|DATABASE|ROLE|USER|EXTENSION|FUNCTION|TRIGGER
              |SEQUENCE|TYPE|OWNED|COLUMN|CONSTRAINT)\b
  | \bTRUNCATE\s+(?:TABLE\s+)?(?:ONLY\s+)?[\w."] | \bDELETE\s+FROM\b | \bINSERT\s+INTO\b | \bMERGE\s+INTO\b
  | \bUPDATE\s+(?:ONLY\s+)?[\w."]+\s+SET\b
  | \bALTER\s+(?:TABLE|INDEX|SYSTEM|DATABASE|ROLE|USER|SCHEMA|SEQUENCE|VIEW|MATERIALIZED\s+VIEW)\b
  | \bCREATE\s+(?:UNIQUE\s+)?INDEX\b | \bCREATE\s+(?:TABLE|EXTENSION|ROLE|USER|SCHEMA|DATABASE)\b
  | \b(?:GRANT|REVOKE)\s+(?:ALL|SELECT|INSERT|UPDATE|DELETE|TRUNCATE|REFERENCES|TRIGGER|USAGE|EXECUTE|CONNECT
                         |CREATE|TEMP|TEMPORARY)\b[\w\s,()]{0,200}?\b(?:ON|TO|FROM)\b
  | \bCOPY\s+[\w."]+(?:\s*\([^)]{0,500}\))?\s+FROM\b
  | \bpg_(?:terminate|cancel)_backend\b
  | \bdefault_transaction_read_only\s*(?:=|TO)\s*'?off\b
  | \bTRANSACTION\s+READ\s+WRITE\b
)''', re.I | re.X)
WRITE_NOSQL = re.compile(r'\bFLUSH(?:ALL|DB)\b|\.flush(?:all|db)\s*\(|\bDEL\s+\S|\.drop\(\s*\)'
                         r'|\.drop_(?:collection|database)\s*\(|\.dropDatabase\s*\('
                         r'|\.(?:deleteMany|updateMany|delete_many|update_many)\s*\(')
ANALYZE = re.compile(r'\bANALY[SZ]E(?:\s+VERBOSE)?(?:\s+[\w."]+(?:\s*\([^)]{0,500}\))?)?\s*[;"\']', re.I)
HEREDOC = re.compile(r'<<-?[ \t]*([\'"]?)([A-Za-z_]\w*)\1[^\n]*\n.*?(?:^[ \t]*\2[ \t]*$|\Z)', re.S | re.M)
EXPLAIN_BEFORE = re.compile(r'EXPLAIN\s*(?:\([^)]*)?$', re.I)
INTERPRETERS = re.compile(r'^(?:python[\d.]*|pypy3?|node|bash|sh|zsh|ruby|psql)$')
SCRIPT_SUFFIXES = ('.py', '.js', '.mjs', '.cjs', '.sh', '.sql', '.rb')
SCRIPT_BYTES = 256 * 1024
MAX_SCRIPTS = 8


def settings(project):
    try:
        data = json.loads((project / '.agent/gate.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        data = {}
    if 'commands' not in data:
        targets = make_targets(project)
        data['commands'] = [f'make {t}' for t in ('test', 'lint') if t in targets]
    data.setdefault('changelog', True)
    data.setdefault('max_blocks', 3)
    return data


def make_targets(project):
    try:
        text = (project / 'Makefile').read_text(encoding='utf-8')
    except OSError:
        return set()
    return set(re.findall(r'^([A-Za-z][\w-]*)\s*:(?!=)', text, re.M))


def changed_files(project):
    try:
        out = subprocess.run(['git', '-C', str(project), 'status', '--porcelain', '--untracked-files=all'],
                             capture_output=True, text=True, timeout=30, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    files = [line[3:].strip('"').split(' -> ')[-1] for line in out.splitlines()]
    files = [f for f in files if not f.startswith(RUNTIME_DIRS) and '__pycache__/' not in f and not f.endswith('.pyc')]
    baseline = install_baseline(project)
    return [f for f in files if f not in baseline or baseline[f] != file_hash(project / f)]


def install_baseline(project):
    try:
        files = json.loads((project / '.agentic/gate/baseline.json').read_text(encoding='utf-8')).get('files')
    except (OSError, ValueError, AttributeError):
        return {}
    return files if isinstance(files, dict) else {}


def file_hash(path):
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def changelog_updated(project, changed):
    if 'CHANGELOG.md' not in changed:
        return False
    try:
        diff = subprocess.run(['git', '-C', str(project), 'diff', 'HEAD', '--', 'CHANGELOG.md'],
                              capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return True
    return any(line.startswith('+') and not line.startswith('+++') and line[1:].strip() for line in diff.splitlines()) \
        or not diff  # untracked new file


def run_check(project, command):
    started = time.monotonic()
    try:
        result = subprocess.run(command, shell=True, cwd=project, capture_output=True, text=True, encoding='utf-8',
                                errors='replace', timeout=CHECK_TIMEOUT)
        code, output = result.returncode, result.stdout + result.stderr
    except subprocess.TimeoutExpired:
        code, output = 124, f'timed out after {CHECK_TIMEOUT}s'
    tail = '\n'.join(output.strip().splitlines()[-TAIL_LINES:])
    return {'command': command, 'exit': code, 'seconds': round(time.monotonic() - started, 1), 'tail': tail}


def state_path(project):
    return project / '.agentic/gate/state.json'


def load_state(project):
    try:
        return json.loads(state_path(project).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def save(project, name, data):
    path = project / '.agentic/gate' / name
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    except OSError:
        pass


def history_line(record):
    """One JSON line for the history. A line over HISTORY_MAX_LINE bytes loses check output, then detail lists."""
    line = json.dumps(record, ensure_ascii=False, separators=(',', ':'))
    if len(line.encode('utf-8')) <= HISTORY_MAX_LINE:
        return line
    small = dict(record)
    small['checks'] = [{**c, 'tail': str(c.get('tail', ''))[-500:]} for c in record.get('checks') or []
                       if isinstance(c, dict)]
    line = json.dumps(small, ensure_ascii=False, separators=(',', ':'))
    if len(line.encode('utf-8')) > HISTORY_MAX_LINE:
        small['checks'] = [{**c, 'tail': ''} for c in small['checks']]
        small['changed'] = list(record.get('changed') or [])[:20]
        small['findings'] = list(record.get('findings') or [])[:20]
        line = json.dumps(small, ensure_ascii=False, separators=(',', ':'))
    return line


def append_history(project, record):
    """Append the record as one JSON line to `.agentic/gate/history.jsonl` and keep the newest lines within
    HISTORY_MAX_LINES and HISTORY_MAX_BYTES. The caller holds the stop lock. Best effort: it never raises, and a
    line can be lost when the file is locked (Windows) or the stop lock was not taken."""
    path = project / '.agentic/gate/history.jsonl'
    temp = path.with_name(path.name + '.tmp')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            lines = [item for item in path.read_text(encoding='utf-8').splitlines() if item.strip()]
        except (OSError, ValueError):
            lines = []
        lines.append(history_line(record))
        kept, total = [], 0
        for item in reversed(lines[-HISTORY_MAX_LINES:]):  # newest first; sizes are computed once
            total += len(item.encode('utf-8')) + 1
            if kept and total > HISTORY_MAX_BYTES:
                break
            kept.append(item)
        temp.write_text('\n'.join(reversed(kept)) + '\n', encoding='utf-8')
        os.replace(temp, path)
    except OSError:
        pass
    finally:
        try:
            temp.unlink()  # a leftover from a failed or killed write
        except OSError:
            pass


def git_head(project):
    try:
        result = subprocess.run(['git', '-C', str(project), 'rev-parse', '--verify', '-q', 'HEAD'],
                                capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return (result.stdout.strip() or None) if result.returncode == 0 else None


def manifest_info(project):
    """Pack version and profile from the installer manifest `.agentic.json`; None when absent."""
    try:
        data = json.loads((project / '.agentic.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None, None
    if not isinstance(data, dict):
        return None, None
    agentic = data.get('_agentic') if isinstance(data.get('_agentic'), dict) else {}
    config = data.get('settings') if isinstance(data.get('settings'), dict) else {}
    return agentic.get('updated_by') or agentic.get('created_by') or None, config.get('profile') or None


def record_base(mode, host=None):
    """Fields every gate record starts with (record schema in docs/gate-ci.md)."""
    return {'schema_version': SCHEMA_VERSION, 'record_id': str(uuid.uuid4()), 'mode': mode,
            'time': time.strftime('%Y-%m-%dT%H:%M:%S'),
            'time_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'session': None, 'host': host,
            'agent': None, 'agent_evidence': [], 'agentic_version': os.environ.get('AGENTIC_RUNTIME_VERSION') or None, 'findings': [],
            'ci': None}


def tree_fingerprint(project, changed):
    digest = hashlib.sha256((git_head(project) or '').encode('utf-8'))
    for name in sorted(changed):
        digest.update(f'\0{name}\0{file_hash(project / name)}'.encode('utf-8'))
    return digest.hexdigest()


def process_alive(pid):
    """True while process `pid` runs. Windows: os.kill(pid, 0) would send CTRL_C_EVENT, so ask the kernel."""
    if pid <= 0:
        return False
    if os.name == 'nt':
        import ctypes
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return kernel.GetLastError() == 5  # ERROR_ACCESS_DENIED: it exists
        try:
            code = ctypes.c_ulong()
            return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def lock_stale(path):
    """A lock is stale when its owner process is gone, when it has no readable owner after
    STOP_LOCK_UNREADABLE_SECONDS (a writer killed between create and write), or after STOP_LOCK_SECONDS."""
    try:
        age = time.time() - path.stat().st_mtime
        text = path.read_text(encoding='utf-8')
    except OSError:
        return False
    if age > STOP_LOCK_SECONDS:
        return True
    try:
        pid = int(json.loads(text)['pid'])
    except (ValueError, KeyError, TypeError):
        return age > STOP_LOCK_UNREADABLE_SECONDS
    return not process_alive(pid)


def stop_lock(project):
    """Serialize stops of one project; a parallel duplicate waits and then reuses the result. A lock of a killed
    stop is taken at once. While a live owner holds the lock, wait at most STOP_LOCK_WAIT_SECONDS, then go on
    without the lock, so the hook never outlives the host timeout because of the lock. Returns (path, token)."""
    path = project / '.agentic/gate/stop.lock'
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    token = json.dumps({'pid': os.getpid(), 'started': time.time()})
    deadline = time.time() + STOP_LOCK_WAIT_SECONDS
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if lock_stale(path):
                try:
                    path.unlink()
                except OSError:
                    pass
                continue
            if time.time() > deadline:
                return None
            time.sleep(0.2)
            continue
        except OSError:
            return None
        try:
            os.write(fd, token.encode('utf-8'))
        finally:
            os.close(fd)
        return path, token


def release_lock(lock):
    """Remove the lock only while it is still ours (a waiter may have taken over a stale one)."""
    if not lock:
        return
    path, token = lock
    try:
        if path.read_text(encoding='utf-8') == token:
            path.unlink()
    except OSError:
        pass


def stop(project, payload, host=None):
    lock = stop_lock(project)
    try:
        fingerprint = tree_fingerprint(project, changed_files(project))
        recent = load_state(project).get('_last_stop')
        if (isinstance(recent, dict) and not recent.get('reused') and recent.get('fingerprint') == fingerprint
                and 0 <= time.time() - recent.get('finished', 0) <= STOP_REUSE_SECONDS):
            state = load_state(project)
            state['_last_stop'] = {**recent, 'reused': True}
            save(project, 'state.json', state)
            return recent.get('result') or {}
        result = stop_once(project, payload, host)
        state = load_state(project)
        state['_last_stop'] = {'fingerprint': tree_fingerprint(project, changed_files(project)),
                               'finished': time.time(), 'result': result}
        save(project, 'state.json', state)
        return result
    finally:
        release_lock(lock)


def stop_once(project, payload, host=None):
    config = settings(project)
    changed = changed_files(project)
    session = str(payload.get('session_id') or payload.get('sessionId') or 'default')  # Copilot: sessionId
    state = load_state(project)
    record = state.get(session, {'blocks': 0, 'changelog_asked': False})
    pack_version, profile = manifest_info(project)
    evidence = {**record_base('stop', host), 'session': session, 'changed': changed[:50],
                'changed_count': len(changed), 'checks': [], 'head': git_head(project), 'pack_version': pack_version,
                'profile': profile}
    reason = None
    code = 'checks_passed' if changed else 'no_changes'
    if changed and config['commands']:
        evidence['checks'] = [run_check(project, c) for c in config['commands']]
        failed = [c for c in evidence['checks'] if c['exit'] != 0]
        if failed:
            first = failed[0]
            code = 'checks_failed'
            reason = (f"Agentic gate: `{first['command']}` failed (exit {first['exit']}). Fix the cause and run it again, "
                      f"or explain in your report why it cannot pass.\n\n{first['tail']}")
    source_changed = [f for f in changed if not NOT_SOURCE.search(f)]
    if (not reason and config['changelog'] and source_changed and not record['changelog_asked']
            and (project / 'CHANGELOG.md').is_file() and not changelog_updated(project, changed)):
        record['changelog_asked'] = True
        code = 'changelog_missing'
        reason = ('Agentic gate: source files changed but CHANGELOG.md has no new entry. Add a line under Unreleased '
                  'for a user-visible change, or state in your report why the change is not user-visible.')
    evidence['passed'] = reason is None
    if reason:
        evidence['findings'] = [{'code': code, 'severity': 'block', 'message': reason.split('\n', 1)[0],
                                 'path': None, 'line': None}]
    if reason and record['blocks'] >= config['max_blocks']:
        evidence['released'] = 'max_blocks reached; the agent must report the open failure'
        record['last_release'] = {'time': evidence['time'], 'cause': code, 'head': evidence['head']}
        code = 'max_blocks'
        reason = None
    evidence['accepted'] = code in ('checks_passed', 'no_changes')
    evidence['reason_code'] = code
    if reason:
        record['blocks'] += 1
    else:
        record['blocks'] = 0
    state[session] = record
    save(project, 'state.json', state)
    if host:
        evidence['agent'], evidence['agent_evidence'] = host, [f'hook:{host}']
    save(project, 'last.json', evidence)
    append_history(project, evidence)
    if reason:
        return {'decision': 'block', 'reason': reason}
    if not evidence['accepted'] and host == 'claude':
        return {'systemMessage': f'Agentic gate: NOT ACCEPTED ({code})'}
    return {}


# --- CI mode (`--event ci`, `agentic gate --ci`; docs/gate-ci.md) -------------------------------------------------
# The same settings, checks, and CHANGELOG rule as Stop, applied to the diff from the merge base of a base ref to HEAD.

# Secret patterns in added lines. Each pattern is written so that its own source text does not match it.
SECRET_LINES = (
    ('private key', re.compile(r'-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----')),
    ('AWS access key id', re.compile(r'\b(?:AKIA|ASIA)[0-9A-Z]{16}\b')),
    ('GitHub token', re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})')),
    ('GitLab token', re.compile(r'\bglpat-[A-Za-z0-9_-]{20,}')),
    ('Slack token', re.compile(r'\bxox[abposr]-[A-Za-z0-9-]{10,}')),
)
DOCS_TESTS = ('tests/**', 'test/**', '**/tests/**', '**/test_*.py', '**/*_test.py', '**/*_test.go', '**/*.test.*',
              '**/*.spec.*', '**/src/test/**')
DOCS_NOT_CODE = ('.github/**', '.gitlab-ci.yml', '.gitlab/**', '.circleci/**', 'Jenkinsfile', '.travis.yml',
           'azure-pipelines.yml', '.buildkite/**', 'CHANGELOG.md')
DOCS_FRONT = re.compile(r'\A---\n(.*?)\n---[ \t]*(?:\n|\Z)', re.S)
DOCS_TRAILER = 'Docs-Not-Needed'
REASON_ORDER = ('secret_added', 'checks_failed', 'changelog_missing', 'docs_missing')
EXIT_ACCEPTED, EXIT_NOT_ACCEPTED, EXIT_ERROR = 0, 1, 2


class GateError(Exception):
    """A setup problem (no git, no base ref): exit code 2, no record."""


def glob_regex(pattern):
    """Gitignore-like glob anchored at the repository root, as in scripts/check_docs_coverage.py."""
    pattern = pattern.strip().removeprefix('./').lstrip('/')
    if pattern.endswith('/'):
        pattern += '**'
    out, i = '', 0
    while i < len(pattern):
        if pattern.startswith('**/', i):
            out, i = out + '(?:.*/)?', i + 3
        elif pattern.startswith('**', i):
            out, i = out + '.*', i + 2
        elif pattern[i] in '*?':
            out, i = out + ('[^/]*' if pattern[i] == '*' else '[^/]'), i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(rf'\A{out}\Z')


def glob_match(path, globs):
    return any(glob_regex(str(g)).match(path) for g in globs)


def git_out(project, *args):
    """Git output as text; bytes are decoded without newline translation, so a `\\r` in a diff line stays there."""
    try:
        result = subprocess.run(['git', '-C', str(project), *args], capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.decode('utf-8', 'replace') if result.returncode == 0 else None


def env_int(value):
    return int(value) if value and str(value).isdigit() else None


def github_change_id(env):
    match = re.match(r'^refs/pull/(\d+)/', env.get('GITHUB_REF', ''))
    if match:
        return int(match.group(1))
    try:
        event = json.loads(Path(env['GITHUB_EVENT_PATH']).read_text(encoding='utf-8'))
        return env_int(str((event.get('pull_request') or {}).get('number') or ''))
    except (KeyError, OSError, ValueError, AttributeError):
        return None


def ci_context(env=None):
    """CI provider fields from the environment; a field is None when the provider does not give it."""
    env = os.environ if env is None else env
    if env.get('GITHUB_ACTIONS') == 'true':
        repo, run = env.get('GITHUB_REPOSITORY'), env.get('GITHUB_RUN_ID')
        server = env.get('GITHUB_SERVER_URL') or 'https://github.com'
        target = env.get('GITHUB_BASE_REF') or None
        return {'provider': 'github', 'change_id': github_change_id(env) if target else None, 'target_branch': target,
                'repository': repo or None, 'run_url': f'{server}/{repo}/actions/runs/{run}' if repo and run else None,
                'actor': env.get('GITHUB_ACTOR') or None, 'base_candidates': [f'origin/{target}'] if target else []}
    if env.get('GITLAB_CI') == 'true':
        target = env.get('CI_MERGE_REQUEST_TARGET_BRANCH_NAME') or None
        return {'provider': 'gitlab', 'change_id': env_int(env.get('CI_MERGE_REQUEST_IID')), 'target_branch': target,
                'repository': env.get('CI_PROJECT_PATH') or None, 'run_url': env.get('CI_PIPELINE_URL') or None,
                'actor': env.get('GITLAB_USER_LOGIN') or None,
                'base_candidates': [c for c in (env.get('CI_MERGE_REQUEST_DIFF_BASE_SHA'),
                                                f'origin/{target}' if target else None) if c]}
    return {'provider': None, 'change_id': None, 'target_branch': None, 'repository': None, 'run_url': None,
            'actor': None, 'base_candidates': []}


def resolve_base(project, base, context):
    """(base ref, merge-base sha). Raises GateError when no base ref resolves."""
    if git_head(project) is None:
        raise GateError(f'{project} is not a git checkout with a commit')
    candidates = [base] if base else context['base_candidates'] + ['origin/HEAD']
    for ref in candidates:
        if git_out(project, 'rev-parse', '--verify', '-q', f'{ref}^{{commit}}') is None:
            continue
        merge_base = (git_out(project, 'merge-base', ref, 'HEAD') or '').strip()
        if not merge_base:
            raise GateError(f'no merge base of {ref} and HEAD; fetch the full history (fetch-depth: 0, GIT_DEPTH: 0)')
        return ref, merge_base
    raise GateError(f'base ref not found (tried: {", ".join(candidates)}); fetch it or pass --base <ref>')


# `--relative`: paths relative to the project directory, and only changes inside it (a project in a subdirectory).
DIFF = ('-c', 'core.quotePath=false', 'diff', '--relative', '--no-renames', '--no-color', '--no-ext-diff')
HUNK = re.compile(r'^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@')
C_ESCAPES = {'a': 7, 'b': 8, 't': 9, 'n': 10, 'v': 11, 'f': 12, 'r': 13, '"': 34, '\\': 92}


def diff_files(project, merge_base):
    """[(status letter, path)] from the merge base to HEAD; a rename counts as a delete and an add."""
    out = git_out(project, *DIFF, '--name-status', '-z', merge_base, 'HEAD')
    if out is None:
        raise GateError('git diff failed')
    parts = out.split('\0')
    files = [(parts[i][:1], parts[i + 1]) for i in range(0, len(parts) - 1, 2) if parts[i]]
    return [(s, f) for s, f in files if not f.startswith(RUNTIME_DIRS)]


def unquote_path(text):
    """A path of a `+++` header: git C-quotes names with special characters and adds a tab after names with spaces."""
    text = text.rstrip('\t')
    if not (len(text) > 1 and text[0] == text[-1] == '"'):
        return text
    data, i, body = bytearray(), 0, text[1:-1]
    while i < len(body):
        if body[i] == '\\' and i + 1 < len(body):
            if body[i + 1:i + 4].isdigit() and len(body[i + 1:i + 4]) == 3:
                data.append(int(body[i + 1:i + 4], 8) & 0xFF)
                i += 4
                continue
            data.append(C_ESCAPES.get(body[i + 1], ord(body[i + 1])))
            i += 2
            continue
        data += body[i].encode('utf-8')
        i += 1
    return data.decode('utf-8', 'replace')


def added_lines(project, merge_base):
    """{path: [(line number, text)]} of the lines that the diff adds; binary files have none.

    Hunk line counts from `@@` mark where a hunk ends, so an added line that starts with `++ ` is not a header.
    """
    out = git_out(project, *DIFF, '-U0', '--src-prefix=a/', '--dst-prefix=b/', merge_base, 'HEAD') or ''
    result, path, number, old_left, new_left = {}, None, 0, 0, 0
    for line in out.split('\n'):
        if old_left > 0 or new_left > 0:
            if line.startswith('+'):
                if path:
                    result.setdefault(path, []).append((number, line[1:]))
                number, new_left = number + 1, new_left - 1
            elif line.startswith('-'):
                old_left -= 1
            elif not line.startswith('\\'):  # a context line (none with -U0), or the diff is malformed
                old_left, new_left = old_left - 1, new_left - 1
            continue
        if line.startswith('+++ '):
            name = unquote_path(line[4:])
            path = name[2:] if name.startswith('b/') else None
        elif line.startswith('@@'):
            match = HUNK.match(line)
            if match:
                old_left = int(match.group(1) or 1)
                number, new_left = int(match.group(2)), int(match.group(3) or 1)
    return result


def finding(code, severity, message, path=None, line=None):
    return {'code': code, 'severity': severity, 'message': message, 'path': path, 'line': line}


def secret_findings(files, added, ignore):
    found = []
    for status, path in files:
        if status == 'A' and SECRET.search(path) and not glob_match(path, ignore):
            found.append(finding('secret_added', 'block', 'the change adds a file that usually holds secrets', path))
    for path, lines in added.items():
        if glob_match(path, ignore):
            continue
        for number, text in lines:
            kind = next((name for name, pattern in SECRET_LINES if pattern.search(text)), None)
            if kind:  # the record names the place, never the value
                found.append(finding('secret_added', 'block', f'an added line looks like a {kind}', path, number))
    return found[:50]


def docs_pages(project):
    """{docs page: covers globs} from the `covers:` frontmatter of the tracked docs pages."""
    pages = {}
    for path in (git_out(project, 'ls-files', '-z', '--', 'docs') or '').split('\0'):
        if not path.endswith('.md'):
            continue
        try:
            match = DOCS_FRONT.match((project / path).read_text(encoding='utf-8'))
        except (OSError, UnicodeDecodeError):
            continue
        globs, inside = [], False
        for line in (match.group(1) if match else '').splitlines():
            if re.match(r'^covers:\s*(\[\s*\])?\s*$', line):
                inside = True
            elif inside and re.match(r'^\s+-\s+', line):
                globs.append(line.split('-', 1)[1].strip().strip('\'"'))
            elif inside and line.strip():
                inside = False
        if match:
            pages[path] = globs
    return pages


def docs_exempt(project, merge_base, path):
    """True when every commit of the range that touches `path` has the `Docs-Not-Needed:` trailer (DOC-5)."""
    out = git_out(project, 'log', f'--format=%x00%(trailers:key={DOCS_TRAILER},valueonly)', f'{merge_base}..HEAD',
                  '--', path)
    parts = (out or '').split('\0')[1:]
    return bool(parts) and all(part.strip() for part in parts)


def docs_findings(project, config, merge_base, files):
    """DOC-4 (docs/regulation.md): a changed code path matches `covers:` of a docs page changed in the same diff."""
    mode = config.get('docs_coverage')
    if mode not in ('warn', 'block'):
        return []
    pages = docs_pages(project)
    covers = [glob for _, path in files if path in pages for glob in pages[path]]
    excluded = DOCS_TESTS + DOCS_NOT_CODE + tuple(str(g) for g in config.get('docs_exclude') or [])
    found = []
    for _, path in files:
        if path.startswith('docs/') or glob_match(path, excluded) or glob_match(path, covers):
            continue
        if not docs_exempt(project, merge_base, path):
            found.append(finding('docs_missing', mode, 'no changed docs page covers this path (DOC-4)', path))
    return found[:50]


# Agent attribution in CI mode: evidence from commit trailers, the branch name, and the bot login. A guess is
# listed in `agent_evidence`; with no evidence `agent` stays null. A person is never guessed.
BRANCH_PREFIXES = ('copilot/', 'codex/', 'claude/', 'cursor/', 'gemini/')
BOT_LOGINS = (('copilot', r'^copilot(\[bot\])?$|^copilot-swe-agent(\[bot\])?$'), ('claude', r'^claude(\[bot\])?$'),
              ('codex', r'^chatgpt-codex-connector(\[bot\])?$|^codex(\[bot\])?$'),
              ('cursor', r'^cursor(agent)?(\[bot\])?$'))
# Known identities in `Co-authored-by` trailers: (agent, name pattern, email pattern). A person whose name only
# contains such a word does not match.
TRAILER_AGENTS = (
    ('claude', r'^Claude( Code| Opus| Sonnet| Haiku)?( [0-9.]+)?$', r'^noreply@anthropic\.com$'),
    ('copilot', r'^Copilot$', r'(^|\+)copilot@users\.noreply\.github\.com$'),
    ('codex', r'^(OpenAI )?Codex$', r'^noreply@openai\.com$|chatgpt-codex-connector\[bot\]@users\.noreply\.github\.com$'),
    ('cursor', r'^Cursor( Agent)?$', r'^cursoragent@cursor\.com$'),
    ('gemini', r'^Gemini( CLI| Code Assist)?$', r'^$'),
)


def trailer_agent(value):
    """Agent named by one `Name <email>` trailer value, or None."""
    match = re.match(r'^\s*(.*?)\s*(?:<([^>]*)>)?\s*$', value)
    name, email = (match.group(1), (match.group(2) or '').strip()) if match else ('', '')
    for agent, name_pattern, email_pattern in TRAILER_AGENTS:
        if re.search(name_pattern, name, re.I) or (email and re.search(email_pattern, email, re.I)):
            return agent
    return None


def login_agent(login):
    return next((name for name, pattern in BOT_LOGINS if re.search(pattern, login, re.I)), None)


def detect_agent(project, merge_base, env):
    """(agent, host, evidence) for a change. Priority: bot PR author, commit trailers, branch prefix, run actor
    (only as a last resort, and only the actor: it is the account that started the run). `host` stays None in CI."""
    authors, trailers, branches, actors = [], [], [], []
    author = None
    try:
        event = json.loads(Path(env['GITHUB_EVENT_PATH']).read_text(encoding='utf-8'))
        user = (event.get('pull_request') or {}).get('user')
        author = user.get('login') if isinstance(user, dict) else None
    except (KeyError, OSError, ValueError, AttributeError, TypeError):
        pass
    if isinstance(author, str) and author:
        name = login_agent(author)
        if name:
            authors.append((name, f'bot:{author}'))
    else:  # no PR author: the actor is all we have
        actor = env.get('GITLAB_USER_LOGIN') if env.get('GITLAB_CI') == 'true' else env.get('GITHUB_ACTOR')
        name = login_agent(actor) if isinstance(actor, str) and actor else None
        if name:
            actors.append((name, f'actor:{actor}'))
    values = git_out(project, 'log', '--format=%(trailers:key=Co-authored-by,valueonly,unfold)',
                     f'{merge_base}..HEAD') or ''
    for value in values.splitlines():
        name = trailer_agent(value) if value.strip() else None
        if name:
            trailers.append((name, f'trailer:co-authored-by:{name}'))
    body = git_out(project, 'log', '--format=%B', f'{merge_base}..HEAD') or ''
    if re.search(r'^\s*generated with .*claude code', body, re.I | re.M):
        trailers.append(('claude', 'trailer:generated-with:claude-code'))
    branch = env.get('GITHUB_HEAD_REF') or env.get('CI_MERGE_REQUEST_SOURCE_BRANCH_NAME') or ''
    for prefix in BRANCH_PREFIXES:
        if branch.lower().startswith(prefix):
            branches.append((prefix[:-1], f'branch:{prefix}'))
    found = authors + trailers + branches + actors
    if not found:
        return None, None, []
    agent = found[0][0]
    evidence = list(dict.fromkeys(item for name, item in found if name == agent))
    others = sorted({name for name, _ in found if name != agent})
    if others:
        evidence.append('conflict:' + ','.join(others))
    return agent, None, evidence


def ci_record(project, base=None, commands=None, env=None):
    """Run the gate on the diff from the merge base of `base` to HEAD; return the record. GateError on setup errors."""
    project = Path(project)
    config = settings(project)
    ci_config = config.get('ci') if isinstance(config.get('ci'), dict) else {}
    env = os.environ if env is None else env
    context = ci_context(env)
    base_ref, merge_base = resolve_base(project, base, context)
    files = diff_files(project, merge_base)
    changed = [path for _, path in files]
    added = added_lines(project, merge_base)
    pack_version, profile = manifest_info(project)
    record = {**record_base('ci'), 'changed': changed[:50], 'changed_count': len(changed), 'checks': [],
              'head': git_head(project), 'pack_version': pack_version, 'profile': profile}
    record['ci'] = {'provider': context['provider'], 'base_ref': base_ref, 'base_sha': merge_base,
                    'head_sha': record['head'], 'change_id': context['change_id'],
                    'target_branch': context['target_branch'], 'repository': context['repository'],
                    'run_url': context['run_url'], 'actor': context['actor']}
    record['agent'], record['host'], record['agent_evidence'] = detect_agent(project, merge_base, env)
    findings = secret_findings(files, added, ci_config.get('secret_ignore') or [])
    if commands is None:
        commands = ci_config['commands'] if isinstance(ci_config.get('commands'), list) else config['commands']
    if changed and commands:
        os.environ['AGENTIC_GATE_BASE'] = merge_base
        record['checks'] = [run_check(project, c) for c in commands]
        findings += [finding('checks_failed', 'block', f"`{c['command']}` failed (exit {c['exit']})")
                     for c in record['checks'] if c['exit'] != 0]
    source_changed = [f for f in changed if not NOT_SOURCE.search(f)]
    if (config['changelog'] and source_changed and (project / 'CHANGELOG.md').is_file()
            and not any(text.strip() for _, text in added.get('CHANGELOG.md', []))):
        findings.append(finding('changelog_missing', 'block', 'source files changed but CHANGELOG.md has no new line',
                                'CHANGELOG.md'))
    findings += docs_findings(project, config, merge_base, files)
    blocking = {f['code'] for f in findings if f['severity'] == 'block'}
    code = next((c for c in REASON_ORDER if c in blocking), 'checks_passed' if changed else 'no_changes')
    record.update({'findings': findings, 'passed': not blocking, 'accepted': not blocking, 'reason_code': code})
    return record


def markdown(record):
    """Short summary for the job log and the GitHub step summary."""
    ci_fields = record['ci'] or {}
    verdict = 'ACCEPTED' if record['accepted'] else 'NOT ACCEPTED'
    change = ''
    if ci_fields.get('change_id'):
        change = f" · {'PR' if ci_fields.get('provider') == 'github' else 'MR'} #{ci_fields['change_id']}"
    lines = [f"### Agentic gate: {verdict} (`{record['reason_code']}`)", '',
             f"Base `{ci_fields.get('base_ref')}` (`{(ci_fields.get('base_sha') or '')[:12]}`) -> head "
             f"`{(record['head'] or '')[:12]}` · {record['changed_count']} changed files{change}", '']
    if record['checks']:
        lines += ['| Check | Exit | Seconds |', '|---|---|---|']
        lines += [f"| `{c['command']}` | {c['exit']} | {c['seconds']} |" for c in record['checks']] + ['']
    for item in record['findings'][:20]:
        where = ''
        if item['path']:
            where = f" `{item['path']}{':' + str(item['line']) if item['line'] else ''}`"
        lines.append(f"- **{item['code']}** ({item['severity']}){where}: {item['message']}")
    if len(record['findings']) > 20:
        lines.append(f"- {len(record['findings']) - 20} more findings in the record")
    for check in record['checks']:
        if check['exit'] != 0 and check['tail']:
            lines += ['', f"<details><summary><code>{check['command']}</code> output</summary>", '', '```',
                      check['tail'], '```', '', '</details>']
    return '\n'.join(lines).rstrip() + '\n'


def ci(project, base=None, fmt='markdown', out=None, commands=None):
    """CLI entry of CI mode: write the record, print the summary, return the exit code (0, 1, or 2)."""
    try:
        record = ci_record(project, base, commands)
    except GateError as error:
        print(f'agentic gate: {error}', file=sys.stderr)
        return EXIT_ERROR
    path = Path(out) if out else Path(project) / '.agentic/gate/last.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    summary = markdown(record)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        try:
            with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as handle:
                handle.write(summary)
        except OSError:
            pass
    print(json.dumps(record, ensure_ascii=False, indent=2) if fmt == 'json' else summary.rstrip('\n'))
    return EXIT_ACCEPTED if record['accepted'] else EXIT_NOT_ACCEPTED


def guard_reason(project, payload):
    data = payload.get('tool_input') or payload.get('args') or {}
    command = str(data.get('command') or data.get('cmd') or '') if isinstance(data, dict) else ''
    paths = [str(data.get(k)) for k in ('file_path', 'path', 'filePath') if isinstance(data, dict) and data.get(k)]
    if command:
        if FORCE_PUSH.search(command):
            return 'Agentic guard: force push is blocked. Use a new commit or `--force-with-lease` after the user approves.'
        if RECURSIVE_RM.search(command) and outside(project, command):
            return 'Agentic guard: recursive delete outside the project is blocked.'
        paths += [token for token in split(command) if '/' in token or token.startswith('.env')]
    for raw in paths:
        if SECRET.search(raw.strip('\'"')):
            return f'Agentic guard: `{raw}` may hold secrets; reading or editing it is blocked. Ask the user for the needed value.'
    return None


def split(command):
    try:
        return shlex.split(command)
    except ValueError:
        return command.split()


def outside(project, command):
    root = project.resolve()
    scratch = Path(tempfile.gettempdir()).resolve()
    for token in split(command):
        if token.startswith('-') or token in ('rm', 'sudo'):
            continue
        target = Path(token).expanduser()
        target = (target if target.is_absolute() else root / target).resolve()
        if scratch in target.parents:
            continue
        if target == root or root not in target.parents:
            return True
    return False


def shell_part(command):
    """The command without heredoc bodies: they are input data, not shell syntax."""
    return HEREDOC.sub(lambda m: m.group(0).split('\n', 1)[0] + '\n', command) if '<<' in command else command


def segments(command):
    """Split a shell command into simple commands on `;`, `&&`, `|`, and similar operators."""
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        tokens = command.split()
    parts, current = [], []
    for token in tokens:
        if token in SEPARATORS or (token and set(token) <= set(';&|()')):
            if current:
                parts.append(current)
            current = []
        else:
            current.append(token)
    if current:
        parts.append(current)
    return parts


def program(tokens, names):
    """Return (name, args, env) when the simple command runs one of `names`, past env assignments and wrappers."""
    env = {}
    wrapped = False
    for index, token in enumerate(tokens):
        base = token.rsplit('/', 1)[-1]
        if base in names:
            return base, tokens[index + 1:], env
        if re.match(r'^[A-Za-z_]\w*=', token):
            key, _, value = token.partition('=')
            env[key] = value
        elif base in WRAPPERS:
            wrapped = True
        elif not wrapped:  # after a wrapper (`sudo -u x`, `timeout 5`), skip its options and arguments
            return None
    return None


def flag_value(args, flags):
    for index, arg in enumerate(args):
        for flag in flags:
            if arg == flag and index + 1 < len(args):
                return args[index + 1]
            if arg.startswith(flag + '='):
                return arg[len(flag) + 1:]
    return None


def current_context(args, env):
    """`kubectl config current-context` for the command's kubeconfig; None on any failure. Local only, 2 s."""
    command = ['kubectl', 'config', 'current-context']
    kubeconfig = flag_value(args, ('--kubeconfig',))
    if kubeconfig:
        command += ['--kubeconfig', kubeconfig]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=2,
                                env={**os.environ, **{k: v for k, v in env.items() if k == 'KUBECONFIG'}})
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def kube_reason(tokens, prod):
    found = program(tokens, KUBE_TOOLS)
    if not found:
        return None
    tool, args, env = found
    context = flag_value(args, KUBE_CONTEXT_FLAGS)
    if context is not None:
        return f'`{tool}` targets the production context `{context}`' if prod.search(context) else None
    if args[:2] == ['config', 'use-context'] and len(args) > 2:
        return f'`{tool}` switches to the production context `{args[2]}`' if prod.search(args[2]) else None
    context = current_context(args, env)
    if context and prod.search(context):
        return f'`{tool}` runs in the current kubectl context `{context}`, which looks like production'
    return None


def db_hosts(args, env):
    hosts = [env[k] for k in ('PGHOST', 'MYSQL_HOST') if env.get(k)]
    for index, arg in enumerate(args):
        if arg in ('-h', '--host') and index + 1 < len(args):
            hosts.append(args[index + 1])
        elif arg.startswith('--host='):
            hosts.append(arg[len('--host='):])
        elif arg.startswith('-h') and len(arg) > 2:
            hosts.append(arg[2:])
        match = DB_URI.match(arg)
        if match:
            hosts.append(match.group(1).strip('[]'))
        hosts += re.findall(r'(?:^|\s)host=([^\s]+)', arg)
    return hosts


def db_reason(tokens, patterns):
    found = program(tokens, DB_TOOLS) if patterns else None
    if not found:
        return None
    tool, args, env = found
    for host in db_hosts(args, env):
        if any(p.search(host) for p in patterns):
            return f'`{tool}` connects to the production host `{host}`'
    return None


class NameMatch:
    """A `names` argument for `program()` that matches a basename with a regex."""
    def __init__(self, pattern):
        self.pattern = pattern

    def __contains__(self, name):
        return bool(self.pattern.match(name))


def script_texts(project, command):
    """(suffix, first 256 KB) of the script files the command runs with an interpreter; follows `cd <dir>`."""
    base, texts, seen = project, [], set()
    for tokens in segments(shell_part(command)):
        if tokens[:1] == ['cd'] and len(tokens) > 1:
            target = Path(tokens[1]).expanduser()
            base = target if target.is_absolute() else base / target
            continue
        found = program(tokens, NameMatch(INTERPRETERS))
        for arg in found[1] if found else []:
            arg = arg[len('--file='):] if arg.startswith('--file=') else arg
            if not arg.endswith(SCRIPT_SUFFIXES) or len(texts) >= MAX_SCRIPTS:
                continue
            path = Path(arg).expanduser()
            path = path if path.is_absolute() else base / path
            if path in seen:
                continue
            seen.add(path)
            try:
                with open(path, 'rb') as handle:
                    texts.append((path.suffix, handle.read(SCRIPT_BYTES).decode('utf-8', 'replace')))
            except OSError:
                continue
    return texts


def client_target(tokens):
    """(client, hosts, unknown) when the simple command runs a database CLI; host '' is the local default."""
    found = program(tokens, DB_CLIENTS)
    if not found:
        return None
    tool, args, env = found
    hosts = db_hosts(args, env) + [m.group(1) for arg in args for m in DB_URL.finditer(arg)]
    if hosts:
        return tool, hosts, False
    if any('$' in arg for arg in args):
        return tool, [], True  # the target comes from a shell variable
    variable = {'psql': 'PGHOST', 'pg_dump': 'PGHOST', 'pg_restore': 'PGHOST',
                'mysql': 'MYSQL_HOST', 'mysqldump': 'MYSQL_HOST'}.get(tool)
    return tool, [os.environ.get(variable, '') if variable else ''], False


def is_local(host):
    host = host.strip('[]\'"').lower()
    return host in LOCAL_HOSTS or host.startswith(('127.', '/', '%2f'))


def write_statement(text):
    """The first write or maintenance statement in the text, shortened; None for read-only text."""
    match = WRITE_SQL.search(text) or WRITE_NOSQL.search(text)
    if not match:
        match = next((m for m in ANALYZE.finditer(text)
                      if not EXPLAIN_BEFORE.search(text[max(0, m.start() - 200):m.start()])), None)
    return ' '.join(match.group(0).split())[:60].strip(';"\' ') if match else None


def db_config(project):
    guard_config = settings(project).get('guard')
    config = guard_config.get('db') if isinstance(guard_config, dict) else None
    config = config if isinstance(config, dict) else {}
    mode = config.get('mode') if config.get('mode') in ('ask', 'deny', 'off') else 'ask'
    write = config.get('write') if config.get('write') in ('ask', 'deny') else 'deny'
    return mode, write


def db_decision(project, payload, command):
    """('deny' | 'ask', reason) for a command that reaches a non-local database; None otherwise."""
    mode, write_mode = db_config(project)
    if mode == 'off':
        return None
    scripts = script_texts(project, command)
    text = '\n'.join([command] + [content for _, content in scripts])
    shell_lines = [line for suffix, content in scripts if suffix == '.sh'
                   for line in content.splitlines() if DB_CLIENT_WORD.search(line)][:50]
    hosts, unknown, clients = [], False, 0
    for tokens in segments(shell_part(command)) + [tokens for line in shell_lines for tokens in segments(line)]:
        found = client_target(tokens)
        if found:
            clients += 1
            hosts += found[1]
            unknown = unknown or found[2]
    if not clients and not DB_CONNECT.search(text):
        return None
    hosts += [m.group(1) for m in DB_URL.finditer(text)] + HOST_KEY.findall(text)
    creds = bool(ENV_CREDS.search(text))
    if creds or unknown:
        local = False  # the gate cannot see the target that the environment or .env supplies
    elif hosts:
        local = all(map(is_local, hosts))
    else:
        local = bool(SQLITE.search(text))  # a library connection with no visible target is not local
    if local:
        return None
    statement = write_statement(text)
    plan = payload.get('permission_mode') == 'plan' or payload.get('agent') == 'plan'
    if statement and write_mode == 'deny':
        return 'deny', (f'write or maintenance SQL (`{statement}`) against a non-local database is blocked; '
                        'show the statement to the user and let them run it')
    if plan:
        return 'deny', ('the host is in plan (read-only) mode and the command connects to a non-local database; '
                        'show the command to the user and let them run it')
    if statement:
        return 'ask', f'the command runs write or maintenance SQL (`{statement}`) against a non-local database'
    if creds:
        reason = 'the command connects to a database configured in the environment (.env), which may be production'
        return ('deny', f'{reason}; show the command to the user and let them run it') if mode == 'deny' \
            else ('ask', reason)
    return None


def compile_pattern(text):
    try:
        return re.compile(str(text), re.I)
    except re.error:
        return None


def confirm_reason(project, command):
    """Reason to ask the user before a command that may touch production; None when no rule matches."""
    guard_config = settings(project).get('guard')
    guard_config = guard_config if isinstance(guard_config, dict) else {}
    custom = guard_config.get('confirm')
    custom = [rule for rule in custom if rule != 'default'] if isinstance(custom, list) else []
    rules = (['default'] if guard_config.get('defaults', True) is not False else []) + custom
    for rule in rules:
        if rule == 'default':
            prod = compile_pattern(guard_config.get('prod_context_pattern') or 'prod')
            hosts = [p for p in map(compile_pattern, guard_config.get('prod_hosts') or []) if p]
            for tokens in segments(shell_part(command)):
                reason = (prod and kube_reason(tokens, prod)) or db_reason(tokens, hosts)
                if reason:
                    return reason
        elif isinstance(rule, dict) and rule.get('pattern'):
            pattern = compile_pattern(rule['pattern'])
            if pattern and pattern.search(command):
                return str(rule.get('reason') or f'the command matches `{rule["pattern"]}`')
    return None


def decision(kind, reason):
    return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': kind,
                                   'permissionDecisionReason': reason}}


def ask(found, host, suffix):
    """Ask on Claude Code and OpenCode; Codex hooks cannot ask, so deny and send the agent to the user."""
    if host in ASK_HOSTS:
        return decision('ask', f'Agentic guard: {found}{suffix}')
    return decision('deny', f'Agentic guard: {found}. This host cannot ask for confirmation, so the command is '
                            'blocked. Show the command to the user and ask them to run it themselves.')


def guard(project, payload, host=None):
    reason = guard_reason(project, payload)
    if reason:
        return decision('deny', reason)
    data = payload.get('tool_input') or payload.get('args') or {}
    command = str(data.get('command') or data.get('cmd') or '') if isinstance(data, dict) else ''
    if not command:
        return {}
    found = db_decision(project, payload, command)
    if found:
        kind, text = found
        return decision('deny', f'Agentic guard: {text}.') if kind == 'deny' else ask(text, host, '; confirm.')
    found = confirm_reason(project, command)
    if not found:
        return {}
    return ask(found, host, '. Confirm that this production access is intended.')


def detect_host(value):
    if value:
        return value
    return 'claude' if os.environ.get('CLAUDE_PROJECT_DIR') else None
STALE_BEHIND = 20


def git(project, *args):
    try:
        result = subprocess.run(['git', '-C', str(project), *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def git_state(project):
    """(branch or None when detached, default, ahead, behind); None outside git or without origin/HEAD."""
    head = git(project, 'rev-parse', '--abbrev-ref', 'HEAD')
    origin_head = git(project, 'symbolic-ref', '--short', 'refs/remotes/origin/HEAD')
    if head is None or not origin_head or not origin_head.startswith('origin/') or origin_head == 'origin/':
        return None
    default = origin_head[len('origin/'):]
    counts = (git(project, 'rev-list', '--left-right', '--count', f'HEAD...origin/{default}') or '').split()
    if len(counts) != 2 or not all(c.isdigit() for c in counts):
        return None
    return (None if head == 'HEAD' else head), default, int(counts[0]), int(counts[1])


def commits(n):
    return '1 commit' if n == 1 else f'{n} commits'


def stale_warning(state):
    """Same rule and text as `src/gitstate.rs::warning`."""
    branch, default, ahead, behind = state
    hint = f'Run: git switch {default} && git pull'
    if branch == default:
        if behind < STALE_BEHIND:
            return None
        return (f'Stale checkout: {default} is {commits(behind)} behind origin/{default} (local refs may be older '
                f'still); the code here may be outdated. {hint}')
    if ahead > 0 or behind == 0:
        return None
    place = f'branch {branch}' if branch is not None else 'a detached HEAD'
    return (f'Stale checkout: HEAD is on {place}, not on the origin default branch {default}; it has no own commits '
            f'and is {commits(behind)} behind origin/{default}, so the code here may be outdated. {hint}')


def update_notice(host, payload=None):
    """Upgrade reminder from `agentic __update-check`; {} when off, missing, slow, or on any error.

    Sessions without a human skip it so they do not use up the machine-wide snooze: subagents (`agent_id` in the
    hook input, `subagent` from the OpenCode plugin for child sessions) and CI. Neither Claude Code nor Codex
    documents a field for `claude -p` or `codex exec`; harnesses set AGENTIC_UPDATE_CHECK=0.
    """
    if os.environ.get('AGENTIC_UPDATE_CHECK', '').strip().lower() in ('0', 'off', 'false', 'no'):
        return {}
    if os.environ.get('CI') or (isinstance(payload, dict) and (payload.get('agent_id') or payload.get('subagent'))):
        return {}
    exe = os.environ.get('AGENTIC_BIN') or shutil.which('agentic') or str(Path.home() / '.local' / 'bin' / 'agentic')
    fmt = host if host in ('claude', 'codex') else 'opencode'
    try:
        result = subprocess.run([exe, '__update-check', '--format', fmt], capture_output=True, text=True, timeout=4)
        data = json.loads(result.stdout) if result.returncode == 0 and result.stdout.strip() else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}
    return data if isinstance(data, dict) else {}


def start(project, payload, host=None):
    state = git_state(project)
    lines = [t for t in (stale_warning(state) if state else None,) if t]
    notice = update_notice(host, payload)
    extra = notice.get('hookSpecificOutput', {}).get('additionalContext')
    if isinstance(extra, str) and extra:
        lines.append(extra)
    if not lines:
        return {}
    result = {'hookSpecificOutput': {'hookEventName': 'SessionStart', 'additionalContext': '\n'.join(lines)}}
    if isinstance(notice.get('systemMessage'), str) and notice['systemMessage']:
        result['systemMessage'] = notice['systemMessage']
    return result


EVENTS = {'stop': stop, 'guard': guard, 'start': start}
EVENT_CHOICES = (*EVENTS, 'ci')


def utf8_stdio():
    """Hook payloads, hook output, and the CI summary are UTF-8; Windows Python defaults to the ANSI code page."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            try:
                stream.reconfigure(encoding='utf-8', errors='replace')
            except (OSError, ValueError):
                pass


def main(argv=None):
    utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--event', choices=EVENT_CHOICES, required=True)
    parser.add_argument('--project-dir', default='.')
    parser.add_argument('--host', choices=('claude', 'codex', 'opencode', 'copilot'))
    parser.add_argument('--base', help='ci: base ref of the diff (default: from the CI environment, then origin/HEAD)')
    parser.add_argument('--format', choices=('markdown', 'json'), default='markdown', help='ci: stdout format')
    parser.add_argument('--out', help='ci: record path (default: .agentic/gate/last.json)')
    parser.add_argument('--command', action='append', dest='commands', help='ci: check command (repeatable)')
    args = parser.parse_args(argv)
    if args.event == 'ci':  # no stdin payload; a gate bug fails the job with a clear message
        try:
            return ci(Path(args.project_dir), args.base, args.format, args.out, args.commands)
        except Exception as error:
            print(f'agentic gate error: {error}', file=sys.stderr)
            return EXIT_ERROR
    try:
        payload = json.loads(sys.stdin.read() or '{}')
    except ValueError:
        payload = {}
    project = Path(args.project_dir or payload.get('cwd') or '.')
    host = detect_host(args.host)
    try:
        result = EVENTS[args.event](project, payload, host)
    except Exception as error:  # a gate bug must never trap the agent
        print(f'agentic gate error: {error}', file=sys.stderr)
        return 0
    if result:
        print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
