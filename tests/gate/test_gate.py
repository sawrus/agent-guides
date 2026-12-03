"""Offline tests of the shared quality gate (extensions/codex/hooks/gate/gate.py)."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

# Most tests stop several times in a row on purpose; only DuplicateStop keeps the reuse window.
os.environ['AGENTIC_GATE_STOP_REUSE_SECONDS'] = '-1'

import gate  # noqa: E402

# The start event asks the agentic binary for upgrade reminders; tests never reach it or the network.
os.environ['AGENTIC_UPDATE_CHECK'] = '0'

AUTHOR = ['-c', 'user.name=t', '-c', 'user.email=t@localhost']


def project(makefile, changelog=True):
    root = Path(tempfile.mkdtemp(prefix='gate-'))
    (root / 'Makefile').write_text(makefile)
    (root / 'app.py').write_text('x = 1\n')
    if changelog:
        (root / 'CHANGELOG.md').write_text('# Changelog\n\n## Unreleased\n')
    subprocess.run(['git', 'init', '-q'], cwd=root, check=True)
    subprocess.run(['git', 'add', '-A'], cwd=root, check=True)
    subprocess.run(['git', *AUTHOR, 'commit', '-q', '-m', 'init'], cwd=root, check=True)
    return root


def last(root):
    return json.loads((root / '.agentic/gate/last.json').read_text())


GREEN = 'test:\n\t@true\nlint:\n\t@true\n'
RED = 'test:\n\t@echo boom; exit 1\nlint:\n\t@true\n'


class StopGate(unittest.TestCase):
    def test_unchanged_tree_runs_nothing(self):
        root = project(RED)
        self.assertEqual(gate.stop(root, {'session_id': 's'}), {})
        self.assertEqual(json.loads((root / '.agentic/gate/last.json').read_text())['checks'], [])

    def test_install_baseline_is_not_a_change(self):
        root = project(RED)
        (root / 'AGENTS.md').write_text('guide\n')
        (root / '.agentic/gate').mkdir(parents=True)
        digest = hashlib.sha256(b'guide\n').hexdigest()
        (root / '.agentic/gate/baseline.json').write_text(json.dumps({'files': {'AGENTS.md': digest}}))
        self.assertEqual(gate.stop(root, {'session_id': 's'}), {})
        (root / 'AGENTS.md').write_text('edited\n')
        self.assertEqual(gate.stop(root, {'session_id': 's'})['decision'], 'block')

    def test_failed_check_blocks_with_output(self):
        root = project(RED)
        (root / 'app.py').write_text('x = 2\n')
        result = gate.stop(root, {'session_id': 's'})
        self.assertEqual(result['decision'], 'block')
        self.assertIn('make test', result['reason'])
        self.assertIn('boom', result['reason'])

    def test_changelog_is_asked_once(self):
        root = project(GREEN)
        (root / 'app.py').write_text('x = 2\n')
        self.assertIn('CHANGELOG', gate.stop(root, {'session_id': 's'})['reason'])
        self.assertEqual(gate.stop(root, {'session_id': 's'}), {})

    def test_changelog_entry_passes(self):
        root = project(GREEN)
        (root / 'app.py').write_text('x = 2\n')
        (root / 'CHANGELOG.md').write_text('# Changelog\n\n## Unreleased\n\n- Fix x.\n')
        self.assertEqual(gate.stop(root, {'session_id': 's'}), {})
        self.assertTrue(json.loads((root / '.agentic/gate/last.json').read_text())['passed'])

    def test_tests_only_change_needs_no_changelog(self):
        root = project(GREEN)
        (root / 'tests').mkdir()
        (root / 'tests/test_x.py').write_text('')
        self.assertEqual(gate.stop(root, {'session_id': 's'}), {})

    def test_blocks_are_bounded(self):
        root = project(RED, changelog=False)
        (root / 'app.py').write_text('x = 2\n')
        outcomes = [gate.stop(root, {'session_id': 's'}) for _ in range(4)]
        self.assertEqual([bool(o) for o in outcomes], [True, True, True, False])

    def test_settings_override_commands(self):
        root = project(RED, changelog=False)
        (root / '.agent').mkdir()
        (root / '.agent/gate.json').write_text('{"commands": ["true"]}')
        (root / 'app.py').write_text('x = 2\n')
        self.assertEqual(gate.stop(root, {'session_id': 's'}), {})


class AcceptanceRecord(unittest.TestCase):
    def test_no_changes_is_accepted(self):
        root = project(RED)
        gate.stop(root, {'session_id': 's'}, 'claude')
        record = last(root)
        self.assertEqual((record['accepted'], record['reason_code']), (True, 'no_changes'))

    def test_checks_passed(self):
        root = project(GREEN, changelog=False)
        (root / 'app.py').write_text('x = 2\n')
        self.assertEqual(gate.stop(root, {'session_id': 's'}, 'claude'), {})
        record = last(root)
        self.assertEqual((record['accepted'], record['reason_code'], record['passed']), (True, 'checks_passed', True))

    def test_checks_failed(self):
        root = project(RED, changelog=False)
        (root / 'app.py').write_text('x = 2\n')
        self.assertEqual(gate.stop(root, {'session_id': 's'}, 'claude')['decision'], 'block')
        record = last(root)
        self.assertEqual((record['accepted'], record['reason_code']), (False, 'checks_failed'))

    def test_changelog_missing(self):
        root = project(GREEN)
        (root / 'app.py').write_text('x = 2\n')
        gate.stop(root, {'session_id': 's'})
        self.assertEqual((last(root)['accepted'], last(root)['reason_code']), (False, 'changelog_missing'))

    def test_max_blocks_release_is_not_accepted(self):
        root = project(RED, changelog=False)
        (root / 'app.py').write_text('x = 2\n')
        for _ in range(3):
            gate.stop(root, {'session_id': 's'}, 'claude')
        released = gate.stop(root, {'session_id': 's'}, 'claude')
        self.assertEqual(released, {'systemMessage': 'Agentic gate: NOT ACCEPTED (max_blocks)'})
        record = last(root)
        self.assertEqual((record['accepted'], record['reason_code']), (False, 'max_blocks'))
        self.assertIn('released', record)
        state = json.loads((root / '.agentic/gate/state.json').read_text())['s']
        self.assertEqual(state['blocks'], 0)
        self.assertEqual(state['last_release']['cause'], 'checks_failed')
        self.assertEqual(state['last_release']['head'], record['head'])

    def test_system_message_only_on_claude(self):
        for host in ('codex', 'opencode', None):
            root = project(RED, changelog=False)
            (root / 'app.py').write_text('x = 2\n')
            for _ in range(3):
                gate.stop(root, {'session_id': 's'}, host)
            self.assertEqual(gate.stop(root, {'session_id': 's'}, host), {})
            self.assertEqual(last(root)['reason_code'], 'max_blocks')

    def test_head_pack_version_and_profile(self):
        root = project(GREEN, changelog=False)
        head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=root, capture_output=True, text=True).stdout.strip()
        (root / '.agentic.json').write_text(json.dumps({
            '_agentic': {'created_by': 'v2.0.0', 'updated_by': 'v2.2.0'}, 'version': 2,
            'settings': {'profile': 'lean'}}))
        gate.stop(root, {'session_id': 's'})
        record = last(root)
        self.assertEqual((record['head'], record['pack_version'], record['profile']), (head, 'v2.2.0', 'lean'))

    def test_no_git_and_no_manifest_give_nulls(self):
        root = Path(tempfile.mkdtemp(prefix='gate-nogit-'))
        self.assertEqual(gate.stop(root, {'session_id': 's'}), {})
        record = last(root)
        self.assertEqual((record['head'], record['pack_version'], record['profile']), (None, None, None))
        self.assertEqual(record['reason_code'], 'no_changes')

    def test_main_prints_system_message_for_claude_host(self):
        root = project(RED, changelog=False)
        (root / 'app.py').write_text('x = 2\n')
        script = str(Path(gate.__file__).resolve())
        argv = ['python3', script, '--host', 'claude', '--event', 'stop', '--project-dir', str(root)]
        outputs = [subprocess.run(argv, input='{"session_id": "s"}', capture_output=True, text=True).stdout
                   for _ in range(4)]
        self.assertEqual(json.loads(outputs[-1]), {'systemMessage': 'Agentic gate: NOT ACCEPTED (max_blocks)'})

    def test_copilot_agent_stop_blocks_per_session_id(self):
        root = project(RED, changelog=False)
        (root / 'app.py').write_text('x = 2\n')
        script = str(Path(gate.__file__).resolve())
        argv = ['python3', script, '--host', 'copilot', '--event', 'stop']
        payload = '{"sessionId": "c", "stopReason": "end_turn", "stop_hook_active": false}'
        result = subprocess.run(argv, input=payload, capture_output=True, text=True, cwd=root)
        self.assertEqual(json.loads(result.stdout)['decision'], 'block')
        state = json.loads((root / '.agentic/gate/state.json').read_text())
        self.assertEqual(state['c']['blocks'], 1)
        record = last(root)
        self.assertEqual((record['schema_version'], record['mode'], record['host'], record['session']),
                         (1, 'stop', 'copilot', 'c'))


class RecordSchema(unittest.TestCase):
    def test_stop_record_has_schema_fields(self):
        root = project(RED, changelog=False)
        (root / 'app.py').write_text('x = 2\n')
        gate.stop(root, {'session_id': 's'}, 'codex')
        record = last(root)
        self.assertEqual((record['schema_version'], record['mode'], record['host'], record['ci']), (1, 'stop', 'codex', None))
        self.assertEqual(record['findings'][0]['code'], 'checks_failed')
        self.assertEqual(record['changed_count'], 1)
        self.assertTrue(record['time_utc'].endswith('Z'))
        self.assertEqual((record['agent'], record['agent_evidence']), ('codex', ['hook:codex']))
        self.assertEqual(len(record['record_id']), 36)

    def test_history_keeps_one_line_per_stop_and_matches_last(self):
        root = project(RED, changelog=False)
        (root / 'app.py').write_text('x = 2\n')
        gate.stop(root, {'session_id': 's'}, 'claude')
        gate.stop(root, {'session_id': 's'}, 'claude')
        lines = (root / '.agentic/gate/history.jsonl').read_text(encoding='utf-8').splitlines()
        records = [json.loads(line) for line in lines]
        self.assertEqual(len(records), 2)
        self.assertNotEqual(records[0]['record_id'], records[1]['record_id'])
        self.assertEqual(records[-1]['record_id'], last(root)['record_id'])

    def test_huge_check_output_cannot_blow_the_history_cap(self):
        root = project(GREEN)
        record = {'n': 1, 'checks': [{'command': 'x', 'exit': 1, 'seconds': 0, 'tail': 'é' * 200000}]}
        gate.append_history(root, record)
        text = (root / '.agentic/gate/history.jsonl').read_text(encoding='utf-8')
        self.assertLess(len(text.encode('utf-8')), gate.HISTORY_MAX_LINE)
        self.assertEqual(json.loads(text)['n'], 1)

    def test_history_removes_a_leftover_tmp_file(self):
        root = project(GREEN)
        (root / '.agentic/gate').mkdir(parents=True)
        leftover = root / '.agentic/gate/history.jsonl.tmp'
        leftover.write_text('junk')
        gate.append_history(root, {'n': 1})
        self.assertFalse(leftover.exists())
        self.assertEqual(len((root / '.agentic/gate/history.jsonl').read_text().splitlines()), 1)

    def test_history_is_capped_by_lines_and_bytes(self):
        root = project(GREEN)
        old = (gate.HISTORY_MAX_LINES, gate.HISTORY_MAX_BYTES)
        try:
            gate.HISTORY_MAX_LINES = 3
            for i in range(5):
                gate.append_history(root, {'n': i, 'text': 'é'})
            path = root / '.agentic/gate/history.jsonl'
            self.assertEqual([json.loads(x)['n'] for x in path.read_text(encoding='utf-8').splitlines()], [2, 3, 4])
            gate.HISTORY_MAX_BYTES = 40
            gate.append_history(root, {'n': 5, 'text': 'é'})
            self.assertEqual([json.loads(x)['n'] for x in path.read_text(encoding='utf-8').splitlines()], [4, 5])
            self.assertFalse(path.with_name('history.jsonl.tmp').exists())
        finally:
            gate.HISTORY_MAX_LINES, gate.HISTORY_MAX_BYTES = old


CI_KEYS = {'schema_version', 'record_id', 'agent_evidence', 'mode', 'time', 'time_utc', 'session', 'host', 'agent', 'agentic_version', 'changed',
           'changed_count', 'checks', 'head', 'pack_version', 'profile', 'findings', 'passed', 'accepted',
           'reason_code', 'ci'}
CI_FIELDS = {'provider', 'base_ref', 'base_sha', 'head_sha', 'change_id', 'target_branch', 'repository', 'run_url',
             'actor'}


def branch(makefile, changelog=True):
    """A repository with `main` and a checked-out `feature` branch; commit changes with `commit()`."""
    root = project(makefile, changelog)
    subprocess.run(['git', 'branch', '-M', 'main'], cwd=root, check=True)
    subprocess.run(['git', 'checkout', '-q', '-b', 'feature'], cwd=root, check=True)
    return root


def commit(root, files, message='change'):
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    subprocess.run(['git', 'add', '-A'], cwd=root, check=True)
    subprocess.run(['git', *AUTHOR, 'commit', '-q', '-m', message], cwd=root, check=True)


ENTRY = '# Changelog\n\n## Unreleased\n\n- Change x.\n'


class CiGate(unittest.TestCase):
    def record(self, root, **kwargs):
        return gate.ci_record(root, kwargs.pop('base', 'main'), env=kwargs.pop('env', {}), **kwargs)

    def test_accepted_change(self):
        root = branch(GREEN)
        commit(root, {'app.py': 'x = 2\n', 'CHANGELOG.md': ENTRY})
        record = self.record(root)
        self.assertEqual((record['accepted'], record['reason_code'], record['mode']), (True, 'checks_passed', 'ci'))
        self.assertEqual([c['command'] for c in record['checks']], ['make test', 'make lint'])
        self.assertEqual(set(record), CI_KEYS)
        self.assertEqual(set(record['ci']), CI_FIELDS)
        self.assertEqual((record['host'], record['agent'], record['session']), (None, None, None))
        head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=root, capture_output=True, text=True).stdout.strip()
        base = subprocess.run(['git', 'rev-parse', 'main'], cwd=root, capture_output=True, text=True).stdout.strip()
        self.assertEqual((record['ci']['base_ref'], record['ci']['base_sha'], record['head']), ('main', base, head))
        self.assertEqual(sorted(record['changed']), ['CHANGELOG.md', 'app.py'])

    def agent(self, root, env=None):
        record = self.record(root, env=env or {})
        return record['agent'], record['host'], record['agent_evidence']

    def test_agent_from_trailers(self):
        root = branch(GREEN)
        commit(root, {'app.py': 'x = 2\n'}, 'change\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>')
        self.assertEqual(self.agent(root), ('claude', None, ['trailer:co-authored-by:claude']))
        commit(root, {'app.py': 'x = 3\n'}, 'more\n\nGenerated with [Claude Code](https://claude.com/claude-code)')
        self.assertEqual(self.agent(root)[2],
                         ['trailer:co-authored-by:claude', 'trailer:generated-with:claude-code'])
        root = branch(GREEN)
        commit(root, {'app.py': 'x = 2\n'}, 'c\n\nCo-authored-by: Copilot <198982749+Copilot@users.noreply.github.com>')
        self.assertEqual(self.agent(root), ('copilot', None, ['trailer:co-authored-by:copilot']))
        root = branch(GREEN)
        commit(root, {'app.py': 'x = 2\n'}, 'c\n\nCo-authored-by: Cursor Agent <cursoragent@cursor.com>')
        self.assertEqual(self.agent(root), ('cursor', None, ['trailer:co-authored-by:cursor']))
        root = branch(GREEN)
        commit(root, {'app.py': 'x = 2\n'}, 'c\n\nCo-authored-by: Codex <noreply@openai.com>')
        self.assertEqual(self.agent(root)[0], 'codex')

    def test_people_with_agent_words_are_not_agents(self):
        for who in ('Claude Dupont <claude@example.com>', 'Jean-Claude Van <jc@example.com>',
                    'Ann <ann@openai.com>', 'Bob <bob@cursor.com>', 'Copilot Fan <cf@example.com>'):
            root = branch(GREEN)
            commit(root, {'app.py': 'x = 2\n'}, f'c\n\nCo-authored-by: {who}')
            self.assertEqual(self.agent(root), (None, None, []), who)

    def test_trailer_text_in_the_body_is_not_a_trailer(self):
        root = branch(GREEN)
        commit(root, {'app.py': 'x = 2\n'}, 'c\n\nI said Co-Authored-By: Claude <noreply@anthropic.com> here\n\nmore')
        self.assertEqual(self.agent(root), (None, None, []))

    def test_agent_from_branch_and_bot(self):
        root = branch(GREEN)
        commit(root, {'app.py': 'x = 2\n'})
        self.assertEqual(self.agent(root, {'GITHUB_HEAD_REF': 'codex/fix-bug'}), ('codex', None, ['branch:codex/']))
        self.assertEqual(self.agent(root, {'CI_MERGE_REQUEST_SOURCE_BRANCH_NAME': 'claude/x'})[0], 'claude')
        event = Path(tempfile.mkdtemp()) / 'event.json'
        event.write_text('{"pull_request": {"user": {"login": "chatgpt-codex-connector[bot]"}}}')
        self.assertEqual(self.agent(root, {'GITHUB_EVENT_PATH': str(event)}),
                         ('codex', None, ['bot:chatgpt-codex-connector[bot]']))

    def test_actor_is_the_last_resort(self):
        root = branch(GREEN)
        commit(root, {'app.py': 'x = 2\n'})
        self.assertEqual(self.agent(root, {'GITHUB_ACTOR': 'copilot-swe-agent[bot]'}),
                         ('copilot', None, ['actor:copilot-swe-agent[bot]']))
        self.assertEqual(self.agent(root, {'GITLAB_CI': 'true', 'GITLAB_USER_LOGIN': 'claude[bot]'})[0], 'claude')
        # A human PR author: one Copilot push does not make the change a Copilot change.
        event = Path(tempfile.mkdtemp()) / 'event.json'
        event.write_text('{"pull_request": {"user": {"login": "alice"}}}')
        self.assertEqual(self.agent(root, {'GITHUB_EVENT_PATH': str(event), 'GITHUB_ACTOR': 'Copilot'}),
                         (None, None, []))
        # The actor ranks below the branch prefix.
        self.assertEqual(self.agent(root, {'GITHUB_ACTOR': 'Copilot', 'GITHUB_HEAD_REF': 'codex/x'})[2],
                         ['branch:codex/', 'conflict:copilot'])

    def test_odd_event_files_do_not_crash(self):
        root = branch(GREEN)
        commit(root, {'app.py': 'x = 2\n'})
        for text in ('{"pull_request": {"user": {"login": 5}}}', '{"pull_request": {"user": "x"}}',
                     '{"pull_request": null}', '[]', 'not json'):
            event = Path(tempfile.mkdtemp()) / 'event.json'
            event.write_text(text)
            self.assertEqual(self.agent(root, {'GITHUB_EVENT_PATH': str(event)}), (None, None, []), text)
        self.assertEqual(self.agent(root, {'GITHUB_ACTOR': 5}), (None, None, []))

    def test_agent_conflict_prefers_trailer_over_branch(self):
        root = branch(GREEN)
        commit(root, {'app.py': 'x = 2\n'}, 'c\n\nCo-Authored-By: Claude <noreply@anthropic.com>')
        agent, _, evidence = self.agent(root, {'GITHUB_HEAD_REF': 'codex/x'})
        self.assertEqual((agent, evidence), ('claude', ['trailer:co-authored-by:claude', 'conflict:codex']))

    def test_no_changes_runs_nothing(self):
        root = branch(RED)
        record = self.record(root)
        self.assertEqual((record['accepted'], record['reason_code'], record['checks']), (True, 'no_changes', []))

    def test_failing_check(self):
        root = branch(RED)
        commit(root, {'app.py': 'x = 2\n', 'CHANGELOG.md': ENTRY})
        record = self.record(root)
        self.assertEqual((record['accepted'], record['reason_code']), (False, 'checks_failed'))
        self.assertIn('boom', record['checks'][0]['tail'])
        self.assertIn('boom', gate.markdown(record))

    def test_missing_changelog(self):
        root = branch(GREEN)
        commit(root, {'app.py': 'x = 2\n'})
        record = self.record(root)
        self.assertEqual((record['accepted'], record['reason_code']), (False, 'changelog_missing'))

    def test_removed_changelog_line_is_not_an_entry(self):
        root = branch(GREEN)
        commit(root, {'app.py': 'x = 2\n', 'CHANGELOG.md': '# Changelog\n'})
        self.assertEqual(self.record(root)['reason_code'], 'changelog_missing')

    def test_docs_only_change_needs_no_changelog(self):
        root = branch(GREEN)
        commit(root, {'docs/x.md': 'text\n'})
        self.assertEqual(self.record(root)['reason_code'], 'checks_passed')

    def test_secret_file_added(self):
        root = branch(GREEN)
        commit(root, {'config/.env.prod': 'A=1\n', 'CHANGELOG.md': ENTRY})
        record = self.record(root)
        self.assertEqual((record['accepted'], record['reason_code']), (False, 'secret_added'))
        self.assertEqual(record['findings'][0]['path'], 'config/.env.prod')

    def test_example_env_file_is_allowed(self):
        root = branch(GREEN)
        commit(root, {'.env.example': 'A=\n', 'CHANGELOG.md': ENTRY})
        self.assertEqual(self.record(root)['reason_code'], 'checks_passed')

    def test_secret_line_added_without_its_value(self):
        root = branch(GREEN)
        token = 'gh' + 'p_' + 'a1B2' * 9
        key = '-----BEGIN ' + 'OPENSSH PRIVATE KEY-----'
        commit(root, {'app.py': f'x = 2\nTOKEN = "{token}"\n', 'notes.txt': f'{key}\n', 'CHANGELOG.md': ENTRY})
        record = self.record(root)
        self.assertEqual(record['reason_code'], 'secret_added')
        places = sorted((f['path'], f['line']) for f in record['findings'])
        self.assertEqual(places, [('app.py', 2), ('notes.txt', 1)])
        self.assertNotIn(token, json.dumps(record))

    def test_secret_ignore_globs(self):
        root = branch(GREEN)
        (root / '.agent').mkdir()
        (root / '.agent/gate.json').write_text('{"ci": {"secret_ignore": ["fixtures/**"]}}')
        commit(root, {'fixtures/key.pem': 'x\n', 'CHANGELOG.md': ENTRY})
        self.assertEqual(self.record(root)['reason_code'], 'checks_passed')

    def test_ci_commands_and_cli_commands(self):
        root = branch(RED)
        (root / '.agent').mkdir()
        (root / '.agent/gate.json').write_text('{"commands": ["make test"], "ci": {"commands": ["true"]}}')
        commit(root, {'app.py': 'x = 2\n', 'CHANGELOG.md': ENTRY})
        self.assertEqual(self.record(root)['reason_code'], 'checks_passed')
        self.assertEqual(self.record(root, commands=['false'])['reason_code'], 'checks_failed')

    def test_docs_coverage_when_configured(self):
        root = branch(GREEN)
        (root / '.agent').mkdir()
        (root / '.agent/gate.json').write_text('{"docs_coverage": "block"}')
        commit(root, {'docs/app.md': '---\ncovers:\n  - app.py\n---\n\n# App\n'})
        subprocess.run(['git', 'checkout', '-q', '-b', 'covered'], cwd=root, check=True)
        commit(root, {'app.py': 'x = 2\n', 'lib.py': 'y = 1\n', 'CHANGELOG.md': ENTRY})
        record = self.record(root, base='feature')
        self.assertEqual(record['reason_code'], 'docs_missing')
        self.assertEqual(sorted(f['path'] for f in record['findings']), ['app.py', 'lib.py'])
        commit(root, {'docs/app.md': '---\ncovers:\n  - app.py\n  - lib.py\n---\n\n# App, lib\n'})
        self.assertEqual(self.record(root, base='feature')['reason_code'], 'checks_passed')

    def test_docs_coverage_warn_does_not_block(self):
        root = branch(GREEN)
        (root / '.agent').mkdir()
        (root / '.agent/gate.json').write_text('{"docs_coverage": "warn"}')
        commit(root, {'app.py': 'x = 2\n', 'CHANGELOG.md': ENTRY})
        record = self.record(root)
        self.assertEqual((record['accepted'], record['findings'][0]['severity']), (True, 'warn'))

    def test_github_context(self):
        event = Path(tempfile.mkdtemp()) / 'event.json'
        event.write_text('{"pull_request": {"number": 7}}')
        context = gate.ci_context({'GITHUB_ACTIONS': 'true', 'GITHUB_BASE_REF': 'main', 'GITHUB_REF': 'refs/heads/x',
                                   'GITHUB_EVENT_PATH': str(event), 'GITHUB_REPOSITORY': 'o/r', 'GITHUB_RUN_ID': '9',
                                   'GITHUB_ACTOR': 'Copilot'})
        self.assertEqual((context['provider'], context['change_id'], context['actor']), ('github', 7, 'Copilot'))
        self.assertEqual(context['run_url'], 'https://github.com/o/r/actions/runs/9')
        self.assertEqual(context['base_candidates'], ['origin/main'])
        pr = gate.ci_context({'GITHUB_ACTIONS': 'true', 'GITHUB_BASE_REF': 'main', 'GITHUB_REF': 'refs/pull/12/merge'})
        self.assertEqual(pr['change_id'], 12)

    def test_gitlab_context(self):
        context = gate.ci_context({'GITLAB_CI': 'true', 'CI_MERGE_REQUEST_IID': '34', 'CI_PROJECT_PATH': 'group/service',
                                   'CI_MERGE_REQUEST_TARGET_BRANCH_NAME': 'main',
                                   'CI_MERGE_REQUEST_DIFF_BASE_SHA': 'abc', 'GITLAB_USER_LOGIN': 'dev'})
        self.assertEqual((context['provider'], context['change_id'], context['repository']), ('gitlab', 34, 'group/service'))
        self.assertEqual(context['base_candidates'], ['abc', 'origin/main'])

    def test_base_from_environment(self):
        root = branch(GREEN)
        subprocess.run(['git', 'update-ref', 'refs/remotes/origin/main', 'main'], cwd=root, check=True)
        commit(root, {'app.py': 'x = 2\n', 'CHANGELOG.md': ENTRY})
        record = gate.ci_record(root, env={'GITLAB_CI': 'true', 'CI_MERGE_REQUEST_TARGET_BRANCH_NAME': 'main',
                                           'CI_MERGE_REQUEST_DIFF_BASE_SHA': '0' * 40, 'CI_MERGE_REQUEST_IID': '5'})
        self.assertEqual((record['ci']['base_ref'], record['ci']['change_id']), ('origin/main', 5))

    def test_project_in_a_subdirectory(self):
        root = branch(GREEN, changelog=False)
        sub = root / 'svc'
        commit(root, {'svc/Makefile': GREEN, 'svc/app.py': 'x = 1\n', 'svc/CHANGELOG.md': '# Changelog\n',
                      'svc/.agent/gate.json': '{"docs_coverage": "block"}',
                      'svc/docs/app.md': '---\ncovers:\n  - app.py\n---\n\n# App\n'})
        subprocess.run(['git', 'checkout', '-q', '-b', 'sub-change'], cwd=root, check=True)
        commit(root, {'svc/app.py': 'x = 2\n', 'svc/CHANGELOG.md': ENTRY, 'other.py': 'y = 1\n',
                      'svc/docs/app.md': '---\ncovers:\n  - app.py\n---\n\n# App v2\n'})
        record = self.record(sub, base='feature')
        self.assertEqual((record['accepted'], record['reason_code']), (True, 'checks_passed'), record['findings'])
        self.assertEqual(sorted(record['changed']), ['CHANGELOG.md', 'app.py', 'docs/app.md'])
        commit(root, {'svc/lib.py': 'z = 1\n'})
        record = self.record(sub, base='feature')
        self.assertEqual([(f['code'], f['path']) for f in record['findings']], [('docs_missing', 'lib.py')])

    def test_added_line_that_looks_like_a_file_header(self):
        root = branch(GREEN)
        token = 'gh' + 'p_' + 'a1B2' * 9
        commit(root, {'notes.txt': f'++ looks like a header\nTOKEN={token}\n', 'CHANGELOG.md': ENTRY})
        record = self.record(root)
        self.assertEqual([(f['path'], f['line']) for f in record['findings']], [('notes.txt', 2)])

    def test_carriage_return_inside_an_added_line(self):
        root = branch(GREEN)
        token = 'gh' + 'p_' + 'a1B2' * 9
        commit(root, {'notes.txt': f'a\rb\nTOKEN={token}\n', 'CHANGELOG.md': ENTRY})
        self.assertEqual([(f['path'], f['line']) for f in self.record(root)['findings']], [('notes.txt', 2)])

    def test_non_ascii_and_space_paths(self):
        root = branch(GREEN)
        token = 'gh' + 'p_' + 'a1B2' * 9
        commit(root, {'über.txt': f'TOKEN={token}\n', 'fix tures/a.txt': f'TOKEN={token}\n', 'CHANGELOG.md': ENTRY})
        record = self.record(root)
        self.assertEqual(sorted(f['path'] for f in record['findings']), ['fix tures/a.txt', 'über.txt'])
        (root / '.agent').mkdir()
        (root / '.agent/gate.json').write_text('{"ci": {"secret_ignore": ["fix tures/**"]}}')
        self.assertEqual([f['path'] for f in self.record(root)['findings']], ['über.txt'])

    def test_unquote_path(self):
        self.assertEqual(gate.unquote_path('"b/\\303\\274ber \\"x\\".txt"'), 'b/über "x".txt')
        self.assertEqual(gate.unquote_path('b/fix tures/a.txt\t'), 'b/fix tures/a.txt')

    def test_gitlab_template_fetch_never_fails_the_job(self):
        text = (Path(__file__).resolve().parents[2] / 'ci/gitlab/agentic-gate.yml').read_text()
        block = text[text.index('git cat-file -e "${CI_MERGE_REQUEST_DIFF_BASE_SHA}'):]
        fetch = block[:block.index('fi\n')]
        self.assertIn('git fetch', fetch)
        self.assertIn('|| true', fetch)

    def test_unknown_base_is_a_setup_error(self):
        root = branch(GREEN)
        with self.assertRaises(gate.GateError):
            gate.ci_record(root, 'no-such-ref', env={})

    def main(self, root, *args, summary=None):
        script = str(Path(gate.__file__).resolve())
        env = {k: v for k, v in os.environ.items() if not k.startswith(('GITHUB_', 'GITLAB', 'CI_'))}
        if summary:
            env['GITHUB_STEP_SUMMARY'] = str(summary)
        argv = ['python3', script, '--event', 'ci', '--project-dir', str(root), *args]
        return subprocess.run(argv, capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)

    def test_output_is_utf8_under_an_ansi_code_page(self):
        """Windows Python writes cp1252 by default; the summary (`·`, paths) and hook output must stay UTF-8."""
        root = branch(GREEN)
        commit(root, {'über.py': 'x = 1\n', 'CHANGELOG.md': ENTRY})
        script = str(Path(gate.__file__).resolve())
        env = {k: v for k, v in os.environ.items() if not k.startswith(('GITHUB_', 'GITLAB', 'CI_', 'PYTHONUTF8'))}
        env['PYTHONIOENCODING'] = 'cp1252'
        expected = {'markdown': '· 2 changed files', 'json': '"über.py"'}
        for fmt, text in expected.items():
            result = subprocess.run(['python3', script, '--event', 'ci', '--project-dir', str(root), '--base', 'main',
                                     '--format', fmt], capture_output=True, env=env, stdin=subprocess.DEVNULL)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(text, result.stdout.decode('utf-8'))

    def test_main_exit_codes_record_and_summary(self):
        root = branch(GREEN)
        commit(root, {'app.py': 'x = 2\n'})
        out = Path(tempfile.mkdtemp()) / 'record.json'
        summary = out.parent / 'summary.md'
        result = self.main(root, '--base', 'main', '--out', str(out), summary=summary)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn('NOT ACCEPTED (`changelog_missing`)', result.stdout)
        self.assertIn('changelog_missing', summary.read_text())
        self.assertEqual(json.loads(out.read_text())['reason_code'], 'changelog_missing')
        commit(root, {'CHANGELOG.md': ENTRY})
        result = self.main(root, '--base', 'main', '--format', 'json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), last(root))
        self.assertEqual(self.main(root, '--base', 'nope').returncode, 2)


class DuplicateStop(unittest.TestCase):
    """VS Code Copilot runs both `.github/hooks/*.json` and `.claude/settings.json` hooks for one stop."""

    def setUp(self):
        self.window = gate.STOP_REUSE_SECONDS
        gate.STOP_REUSE_SECONDS = 10

    def tearDown(self):
        gate.STOP_REUSE_SECONDS = self.window

    def test_second_stop_reuses_the_result_once(self):
        root = project(RED, changelog=False)
        (root / 'app.py').write_text('x = 2\n')
        first = gate.stop(root, {'sessionId': 'c'}, 'copilot')
        second = gate.stop(root, {'session_id': 'c'}, 'claude')
        self.assertEqual(first['decision'], 'block')
        self.assertEqual(second, first)
        state = json.loads((root / '.agentic/gate/state.json').read_text())
        self.assertEqual(state['c']['blocks'], 1)
        self.assertFalse((root / '.agentic/gate/stop.lock').exists())
        # A third quick stop is a real retry: it runs and counts, so max_blocks still ends a loop.
        gate.stop(root, {'session_id': 'c'})
        state = json.loads((root / '.agentic/gate/state.json').read_text())
        self.assertEqual(state['c']['blocks'], 2)

    def test_changed_tree_runs_again(self):
        root = project(RED, changelog=False)
        (root / 'app.py').write_text('x = 2\n')
        gate.stop(root, {'session_id': 's'})
        (root / 'app.py').write_text('x = 3\n')
        gate.stop(root, {'session_id': 's'})
        state = json.loads((root / '.agentic/gate/state.json').read_text())
        self.assertEqual(state['s']['blocks'], 2)

    def lock(self, root, text, age=0):
        lock = root / '.agentic/gate/stop.lock'
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(text)
        if age:
            old = time.time() - age
            os.utime(lock, (old, old))
        return lock

    def timed_stop(self, root):
        started = time.monotonic()
        self.assertEqual(gate.stop(root, {'session_id': 's'}), {})
        return time.monotonic() - started

    def test_lock_of_a_killed_stop_is_taken_at_once(self):
        root = project(GREEN, changelog=False)
        dead = subprocess.Popen(['python3', '-c', 'pass'])
        dead.wait()
        lock = self.lock(root, json.dumps({'pid': dead.pid, 'started': time.time()}))
        self.assertLess(self.timed_stop(root), 5)
        self.assertFalse(lock.exists())

    def test_live_owner_lock_waits_then_runs_without_it(self):
        root = project(GREEN, changelog=False)
        owner = json.dumps({'pid': os.getpid(), 'started': time.time()})
        lock = self.lock(root, owner)
        wait = gate.STOP_LOCK_WAIT_SECONDS
        gate.STOP_LOCK_WAIT_SECONDS = 0.6
        try:
            self.assertGreaterEqual(self.timed_stop(root), 0.6)
        finally:
            gate.STOP_LOCK_WAIT_SECONDS = wait
        self.assertEqual(lock.read_text(), owner)  # the owner's lock stays

    def test_unreadable_lock_is_stale_only_after_a_short_bound(self):
        root = project(GREEN, changelog=False)
        lock = self.lock(root, '', age=gate.STOP_LOCK_UNREADABLE_SECONDS + 5)
        self.assertLess(self.timed_stop(root), 5)
        self.assertFalse(lock.exists())
        self.assertFalse(gate.lock_stale(self.lock(root, '')))
        self.assertTrue(gate.lock_stale(self.lock(root, '{"pid": 1}', age=gate.STOP_LOCK_SECONDS + 5)))

    def test_lock_and_gate_state_do_not_change_the_fingerprint(self):
        root = project(GREEN, changelog=False)
        (root / 'app.py').write_text('x = 2\n')
        before = gate.tree_fingerprint(root, gate.changed_files(root))
        self.lock(root, json.dumps({'pid': os.getpid()}))
        gate.save(root, 'last.json', {})
        self.assertEqual(gate.changed_files(root), ['app.py'])
        self.assertEqual(gate.tree_fingerprint(root, gate.changed_files(root)), before)

    def test_process_alive(self):
        self.assertTrue(gate.process_alive(os.getpid()))
        dead = subprocess.Popen(['python3', '-c', 'pass'])
        dead.wait()
        self.assertFalse(gate.process_alive(dead.pid))
        self.assertFalse(gate.process_alive(0))


class Guard(unittest.TestCase):
    def deny(self, payload):
        return gate.guard(Path(tempfile.mkdtemp()), payload).get('hookSpecificOutput', {}).get('permissionDecision')

    def test_secret_reads_are_denied(self):
        self.assertEqual(self.deny({'tool_name': 'Read', 'tool_input': {'file_path': '/p/.env'}}), 'deny')
        self.assertEqual(self.deny({'tool_name': 'Bash', 'tool_input': {'command': 'cat config/.env.prod'}}), 'deny')
        self.assertIsNone(self.deny({'tool_name': 'Read', 'tool_input': {'file_path': '/p/.env.example'}}))

    def test_force_push_is_denied(self):
        self.assertEqual(self.deny({'tool_name': 'Bash', 'tool_input': {'command': 'git push -f origin main'}}), 'deny')
        self.assertIsNone(self.deny({'tool_name': 'Bash', 'tool_input': {'command': 'git push --force-with-lease'}}))

    def test_recursive_delete_outside_project_is_denied(self):
        self.assertEqual(self.deny({'tool_name': 'Bash', 'tool_input': {'command': 'rm -rf ~/work'}}), 'deny')
        self.assertIsNone(self.deny({'tool_name': 'Bash', 'tool_input': {'command': 'rm -rf build'}}))

    def test_ordinary_commands_pass(self):
        self.assertIsNone(self.deny({'tool_name': 'Bash', 'tool_input': {'command': 'make test'}}))


def bash(command):
    return {'tool_name': 'Bash', 'tool_input': {'command': command}}


class ConfirmGuard(unittest.TestCase):
    def setUp(self):
        # A fake kubectl on PATH answers `config current-context` from $FAKE_CONTEXT; no cluster, no network.
        self.bin = Path(tempfile.mkdtemp(prefix='gate-bin-'))
        fake = self.bin / 'kubectl'
        fake.write_text('#!/bin/sh\n[ "$1 $2" = "config current-context" ] || exit 3\n'
                        '[ -n "$FAKE_CONTEXT" ] || exit 1\necho "$FAKE_CONTEXT"\n')
        fake.chmod(0o755)
        self.saved = {k: os.environ.get(k) for k in ('PATH', 'FAKE_CONTEXT', 'CLAUDE_PROJECT_DIR')}
        os.environ['PATH'] = f'{self.bin}{os.pathsep}{os.environ.get("PATH", "")}'
        os.environ['FAKE_CONTEXT'] = 'dev-cluster'
        self.root = Path(tempfile.mkdtemp(prefix='gate-guard-'))

    def tearDown(self):
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def config(self, data):
        (self.root / '.agent').mkdir(exist_ok=True)
        (self.root / '.agent/gate.json').write_text(json.dumps(data))

    def decide(self, command, host='claude'):
        output = gate.guard(self.root, bash(command), host).get('hookSpecificOutput', {})
        return output.get('permissionDecision'), output.get('permissionDecisionReason', '')

    def test_prod_context_flag_asks(self):
        for command in ('kubectl --context prod-cluster get ns', 'kubectl get ns --context=PROD-eu',
                        'helm --kube-context prod-cluster list', 'oc --context=prod get pods',
                        'cd /srv && /usr/local/bin/kubectl --context prod-cluster get ns | head',
                        'echo start; sudo -u ops kubectl --context prod-cluster get ns',
                        'kubectl config use-context prod-cluster'):
            decision, reason = self.decide(command)
            self.assertEqual(decision, 'ask', command)
            self.assertIn('prod', reason.lower())

    def test_dev_context_flag_passes(self):
        os.environ['FAKE_CONTEXT'] = 'prod-cluster'  # an explicit flag wins over the current context
        self.assertEqual(self.decide('kubectl --context dev-cluster get pods'), (None, ''))
        self.assertEqual(self.decide('helm --kube-context=staging list'), (None, ''))

    def test_current_context_is_checked_without_flag(self):
        self.assertEqual(self.decide('kubectl get pods'), (None, ''))
        os.environ['FAKE_CONTEXT'] = 'prod-cluster'
        decision, reason = self.decide('kubectl get pods')
        self.assertEqual(decision, 'ask')
        self.assertIn('prod-cluster', reason)
        self.assertEqual(self.decide('make test'), (None, ''))

    def test_missing_or_failing_kubectl_is_ignored(self):
        os.environ.pop('FAKE_CONTEXT')
        self.assertEqual(self.decide('kubectl get pods'), (None, ''))
        os.environ['PATH'] = str(self.root)  # no kubectl at all
        self.assertEqual(self.decide('helm list'), (None, ''))

    def test_prod_context_pattern_is_configurable(self):
        self.config({'guard': {'prod_context_pattern': '^live-'}})
        self.assertEqual(self.decide('kubectl --context prod-cluster get ns'), (None, ''))
        self.assertEqual(self.decide('kubectl --context live-eu get ns')[0], 'ask')

    def test_database_hosts(self):
        self.assertEqual(self.decide('psql -h db.example.com -c "select 1"'), (None, ''))
        self.config({'guard': {'prod_hosts': [r'^db\.example\.com$']}})
        for command in ('psql -h db.example.com -c "select 1"', 'pg_dump --host=db.example.com app',
                        'mysql -hdb.example.com app', 'psql postgresql://ro@db.example.com:5432/app',
                        'PGHOST=db.example.com psql app'):
            self.assertEqual(self.decide(command)[0], 'ask', command)
        self.assertEqual(self.decide('psql -h localhost app'), (None, ''))

    def test_custom_rules_add_to_the_defaults(self):
        self.config({'guard': {'confirm': [{'pattern': r'\bterraform\s+apply\b',
                                            'reason': 'terraform apply changes infrastructure'}]}})
        decision, reason = self.decide('terraform apply -auto-approve')
        self.assertEqual(decision, 'ask')
        self.assertIn('terraform apply changes infrastructure', reason)
        self.assertEqual(self.decide('kubectl --context prod-cluster get ns')[0], 'ask')

    def test_empty_confirm_list_keeps_the_defaults(self):
        self.config({'guard': {'confirm': []}})
        self.assertEqual(self.decide('kubectl --context prod-cluster get ns')[0], 'ask')

    def test_defaults_false_turns_the_default_rules_off(self):
        self.config({'guard': {'defaults': False, 'confirm': [{'pattern': 'terraform apply', 'reason': 'infra'}]}})
        self.assertEqual(self.decide('kubectl --context prod-cluster get ns'), (None, ''))
        self.assertEqual(self.decide('terraform apply')[0], 'ask')

    def test_codex_and_unknown_hosts_deny(self):
        for host in ('codex', None):
            decision, reason = self.decide('kubectl --context prod-cluster get ns', host)
            self.assertEqual(decision, 'deny')
            self.assertIn('run it themselves', reason)
        self.assertEqual(self.decide('kubectl --context prod-cluster get ns', 'opencode')[0], 'ask')

    def test_host_detection(self):
        os.environ['CLAUDE_PROJECT_DIR'] = str(self.root)
        self.assertEqual(gate.detect_host(None), 'claude')
        self.assertEqual(gate.detect_host('codex'), 'codex')
        os.environ.pop('CLAUDE_PROJECT_DIR')
        self.assertIsNone(gate.detect_host(None))

    def test_deny_rules_still_win(self):
        self.assertEqual(self.decide('kubectl --context prod-cluster apply -f .env')[0], 'deny')
        self.assertEqual(self.decide('git push -f origin main')[0], 'deny')
def git(cwd, *args):
    subprocess.run(['git', *AUTHOR, '-c', 'commit.gpgsign=false', *args], cwd=cwd, check=True,
                   capture_output=True)


def stale_clone(upstream):
    """Clone of a bare origin whose default branch master has `upstream` commits; origin/main is the first."""
    root = Path(tempfile.mkdtemp(prefix='gate-start-'))
    seed = root / 'seed'
    seed.mkdir()
    git(seed, 'init', '-q', '-b', 'master')
    for i in range(upstream):
        git(seed, 'commit', '-q', '--allow-empty', '-m', f'c{i}')
        if i == 0:
            git(seed, 'branch', 'main')
    git(root, 'clone', '-q', '--bare', str(seed), str(root / 'origin.git'))
    git(root, 'clone', '-q', str(root / 'origin.git'), str(root / 'clone'))
    return root / 'clone'


class Start(unittest.TestCase):
    def context(self, project):
        result = gate.start(project, {})
        if not result:
            return None
        self.assertEqual(result['hookSpecificOutput']['hookEventName'], 'SessionStart')
        return result['hookSpecificOutput']['additionalContext']

    def test_stale_long_lived_branch_warns_once_in_one_line(self):
        clone = stale_clone(4)
        self.assertIsNone(self.context(clone))
        git(clone, 'switch', '-q', '-c', 'main', 'origin/main')
        self.assertEqual(self.context(clone),
                         'Stale checkout: HEAD is on branch main, not on the origin default branch master; it has no '
                         'own commits and is 3 commits behind origin/master, so the code here may be outdated. '
                         'Run: git switch master && git pull')

    def test_feature_branch_with_own_commits_is_silent(self):
        clone = stale_clone(4)
        git(clone, 'switch', '-q', '-c', 'feat/x', 'origin/main')
        git(clone, 'commit', '-q', '--allow-empty', '-m', 'own')
        self.assertIsNone(self.context(clone))

    def test_detached_and_default_branch_lag(self):
        clone = stale_clone(gate.STALE_BEHIND + 1)
        git(clone, 'switch', '-q', '--detach', 'origin/master~1')
        self.assertIn('HEAD is on a detached HEAD', self.context(clone))
        self.assertIn('1 commit behind', self.context(clone))
        git(clone, 'switch', '-q', 'master')
        git(clone, 'reset', '-q', '--hard', f'origin/master~{gate.STALE_BEHIND - 1}')
        self.assertIsNone(self.context(clone))
        git(clone, 'reset', '-q', '--hard', f'origin/master~{gate.STALE_BEHIND}')
        self.assertTrue(self.context(clone).startswith('Stale checkout: master is 20 commits behind origin/master'))

    def test_non_git_and_no_origin_are_silent(self):
        root = Path(tempfile.mkdtemp(prefix='gate-start-'))
        self.assertEqual(gate.start(root, {}), {})
        git(root, 'init', '-q')
        git(root, 'commit', '-q', '--allow-empty', '-m', 'x')
        self.assertEqual(gate.start(root, {}), {})

    def test_cli_prints_session_start_json(self):
        clone = stale_clone(3)
        git(clone, 'switch', '-q', '-c', 'main', 'origin/main')
        out = subprocess.run(['python3', gate.__file__, '--event', 'start', '--project-dir', str(clone)],
                             input='{"source": "startup"}', capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out)['hookSpecificOutput']['hookEventName'], 'SessionStart')


FAKE_AGENTIC = """#!/bin/sh
[ "$1" = __update-check ] || exit 3
case "$3" in
  claude|codex) printf '{"systemMessage":"agentic v9.0.0 is available","hookSpecificOutput":{"hookEventName":"SessionStart","additionalContext":"update line %s"}}' "$3" ;;
  *) printf '{"hookSpecificOutput":{"hookEventName":"SessionStart","additionalContext":"update line opencode"}}' ;;
esac
"""


class UpdateReminder(unittest.TestCase):
    def setUp(self):
        self.old = dict(os.environ)
        os.environ['AGENTIC_UPDATE_CHECK'] = '1'
        os.environ.pop('CI', None)
        self.dir = Path(tempfile.mkdtemp(prefix='gate-update-'))
        self.fake = self.dir / 'agentic'

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)

    def use(self, body):
        self.fake.write_text(body)
        self.fake.chmod(0o755)
        os.environ['AGENTIC_BIN'] = str(self.fake)

    def test_claude_and_codex_get_user_message_and_agent_line(self):
        self.use(FAKE_AGENTIC)
        for host in ('claude', 'codex'):
            result = gate.start(self.dir, {}, host)
            self.assertEqual(result['systemMessage'], 'agentic v9.0.0 is available')
            self.assertEqual(result['hookSpecificOutput']['additionalContext'], f'update line {host}')
            self.assertEqual(result['hookSpecificOutput']['hookEventName'], 'SessionStart')

    def test_opencode_gets_only_the_agent_line(self):
        self.use(FAKE_AGENTIC)
        result = gate.start(self.dir, {}, 'opencode')
        self.assertNotIn('systemMessage', result)
        self.assertEqual(result['hookSpecificOutput']['additionalContext'], 'update line opencode')

    def test_notice_joins_the_stale_warning(self):
        self.use(FAKE_AGENTIC)
        clone = stale_clone(3)
        git(clone, 'switch', '-q', '-c', 'main', 'origin/main')
        text = gate.start(clone, {}, 'claude')['hookSpecificOutput']['additionalContext']
        self.assertTrue(text.startswith('Stale checkout:'))
        self.assertTrue(text.endswith('update line claude'))

    def test_subagents_and_ci_skip_the_reminder(self):
        self.use(FAKE_AGENTIC)
        self.assertEqual(gate.start(self.dir, {'agent_id': 'a1'}, 'claude'), {})
        self.assertEqual(gate.start(self.dir, {'subagent': True}, 'opencode'), {})
        os.environ['CI'] = 'true'
        self.assertEqual(gate.start(self.dir, {}, 'claude'), {})

    def test_off_missing_failing_and_junk_stay_silent(self):
        self.use(FAKE_AGENTIC)
        os.environ['AGENTIC_UPDATE_CHECK'] = '0'
        self.assertEqual(gate.start(self.dir, {}, 'claude'), {})
        os.environ['AGENTIC_UPDATE_CHECK'] = '1'
        os.environ['AGENTIC_BIN'] = str(self.dir / 'missing')
        self.assertEqual(gate.start(self.dir, {}, 'claude'), {})
        for body in ('#!/bin/sh\nexit 1\n', '#!/bin/sh\necho not-json\n', '#!/bin/sh\necho "[1]"\n'):
            self.use(body)
            self.assertEqual(gate.start(self.dir, {}, 'claude'), {})


FIELD_SCRIPT = '''import psycopg
from dotenv import load_dotenv
load_dotenv("/srv/app/.env", override=True)
import os
dsn = os.environ["DATABASE_URL"]
with psycopg.connect(dsn, options="-c statement_timeout=60000") as conn:
    cur = conn.cursor()
    cur.execute("SET default_transaction_read_only = on")
    cur.execute("EXPLAIN (ANALYZE, BUFFERS) SELECT id FROM orders WHERE status = 'new'")
    print(cur.fetchall())
'''


def heredoc(body):
    return f"cd /srv/app && timeout 300 .venv/bin/python - <<'PY'\n{body}PY"


class DatabaseGuard(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='gate-db-'))
        self.saved = {k: os.environ.pop(k, None) for k in ('PGHOST', 'MYSQL_HOST')}

    def tearDown(self):
        for key, value in self.saved.items():
            if value is not None:
                os.environ[key] = value

    def config(self, data):
        (self.root / '.agent').mkdir(exist_ok=True)
        (self.root / '.agent/gate.json').write_text(json.dumps(data))

    def decide(self, command, host='claude', **payload):
        output = gate.guard(self.root, {**bash(command), **payload}, host).get('hookSpecificOutput', {})
        return output.get('permissionDecision'), output.get('permissionDecisionReason', '')

    def test_env_credentials_read_only_asks(self):
        for host in ('claude', 'opencode'):
            decision, reason = self.decide(heredoc(FIELD_SCRIPT), host)
            self.assertEqual(decision, 'ask', host)
            self.assertIn('configured in the environment (.env)', reason)
        decision, reason = self.decide(heredoc(FIELD_SCRIPT), 'codex')
        self.assertEqual(decision, 'deny')
        self.assertIn('run it themselves', reason)

    def test_maintenance_sql_is_denied_on_every_host(self):
        body = FIELD_SCRIPT.replace('cur.execute("SET default', 'cur.execute("VACUUM (ANALYZE) orders")\n    #')
        for host in ('claude', 'opencode', 'codex', None):
            decision, reason = self.decide(heredoc(body), host)
            self.assertEqual(decision, 'deny', host)
            self.assertIn('VACUUM', reason)
            self.assertIn('let them run it', reason)

    def test_standalone_analyze_is_maintenance(self):
        query = "EXPLAIN (ANALYZE, BUFFERS) SELECT id FROM orders WHERE status = 'new'"
        for statement in ('ANALYZE orders', 'ANALYZE VERBOSE orders;', 'analyze'):
            self.assertEqual(self.decide(heredoc(FIELD_SCRIPT.replace(query, statement)))[0], 'deny', statement)
        for read_only in ('EXPLAIN ANALYZE SELECT 1', 'EXPLAIN (BUFFERS, ANALYZE) SELECT 1',
                          '-- analyze the plan below\nSELECT 1'):
            self.assertEqual(self.decide(heredoc(FIELD_SCRIPT.replace(query, read_only)))[0], 'ask', read_only)

    def test_write_can_ask_instead(self):
        self.config({'guard': {'db': {'write': 'ask'}}})
        body = FIELD_SCRIPT.replace('SET default_transaction_read_only = on', 'DELETE FROM orders')
        decision, reason = self.decide(heredoc(body))
        self.assertEqual(decision, 'ask')
        self.assertIn('DELETE FROM', reason)

    def test_script_file_is_inspected(self):
        scratch = Path(tempfile.mkdtemp(prefix='gate-db-script-'))
        (scratch / 'rel_ab.py').write_text(FIELD_SCRIPT)
        self.assertEqual(self.decide(f'.venv/bin/python {scratch}/rel_ab.py')[0], 'ask')
        (self.root / 'tools').mkdir()
        (self.root / 'tools/fix.py').write_text(FIELD_SCRIPT.replace('SET default_transaction_read_only = on',
                                                                     'UPDATE orders SET status = 1'))
        self.assertEqual(self.decide('python3 tools/fix.py')[0], 'deny')
        self.assertEqual(self.decide(f'cd {self.root}/tools && python3 fix.py --dry-run')[0], 'deny')
        (self.root / 'tools/drop.sql').write_text('DROP TABLE orders;\n')
        self.assertEqual(self.decide('psql "$DATABASE_URL" -f tools/drop.sql')[0], 'deny')
        self.assertEqual(self.decide('python3 tools/missing.py'), (None, ''))

    def test_local_targets_pass(self):
        local = ('import psycopg\nconn = psycopg.connect("postgresql://app@localhost:5432/app")\n'
                 'conn.execute("DROP TABLE orders")\n')
        self.assertEqual(self.decide(heredoc(local)), (None, ''))
        self.assertEqual(self.decide('psql -h 127.0.0.1 app -c "DROP TABLE orders"'), (None, ''))
        self.assertEqual(self.decide('psql app -c "TRUNCATE orders"'), (None, ''))  # default unix socket
        self.assertEqual(self.decide('redis-cli FLUSHALL'), (None, ''))
        sqlite = 'import sqlalchemy\nengine = sqlalchemy.create_engine("sqlite:///app.db")\nDELETE FROM orders\n'
        self.assertEqual(self.decide(heredoc(sqlite)), (None, ''))

    def test_remote_targets(self):
        self.assertEqual(self.decide('psql -h db.example.com app -c "DROP TABLE orders"')[0], 'deny')
        self.assertEqual(self.decide('redis-cli -h cache.example.com FLUSHALL')[0], 'deny')
        self.assertEqual(self.decide('psql -h db.example.com app -c "select 1"'), (None, ''))
        self.assertEqual(self.decide('set -a; . ./config.env; psql -c "select 1"')[0], 'ask')
        unknown = 'import psycopg\nconn = psycopg.connect(make_dsn())\nconn.execute("TRUNCATE orders")\n'
        self.assertEqual(self.decide(heredoc(unknown))[0], 'deny')
        self.assertEqual(self.decide(heredoc(unknown.replace('TRUNCATE orders', 'SELECT 1'))), (None, ''))

    def test_plan_mode_denies_any_non_local_connection(self):
        decision, reason = self.decide(heredoc(FIELD_SCRIPT), permission_mode='plan')
        self.assertEqual(decision, 'deny')
        self.assertIn('plan (read-only) mode', reason)
        self.assertEqual(self.decide(heredoc(FIELD_SCRIPT), 'opencode', agent='plan')[0], 'deny')
        self.assertEqual(self.decide('psql app -c "select 1"', permission_mode='plan'), (None, ''))

    def test_mode_settings(self):
        self.config({'guard': {'db': {'mode': 'off'}}})
        self.assertEqual(self.decide(heredoc(FIELD_SCRIPT.replace('SET default', 'VACUUM; SET default'))), (None, ''))
        self.config({'guard': {'db': {'mode': 'deny'}}})
        self.assertEqual(self.decide(heredoc(FIELD_SCRIPT))[0], 'deny')
        self.config({'guard': {'defaults': False}})
        self.assertEqual(self.decide(heredoc(FIELD_SCRIPT))[0], 'ask')

    def test_large_script_is_fast(self):
        scratch = Path(tempfile.mkdtemp(prefix='gate-db-big-'))
        filler = '# padding line with words: select analyze cluster grant to on from\n'
        (scratch / 'big.py').write_text(FIELD_SCRIPT + filler * (300 * 1024 // len(filler)))
        start = time.perf_counter()
        self.assertEqual(self.decide(f'python3 {scratch}/big.py')[0], 'ask')
        self.assertLess(time.perf_counter() - start, 0.2)


if __name__ == '__main__':
    unittest.main()
