"""Offline tests of `agentic bench` scoring (scripts/bench_user.py): diff checks, summary, comparison, report."""
import contextlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import bench_user  # noqa: E402

DIFF = """diff --git a/src/app.py b/src/app.py
--- a/src/app.py
+++ b/src/app.py
@@ -1 +1,2 @@
 x = 1
+def test_value(): pass
-y = 2
"""


def cell(variant, status, gate=None, task='t', run=1, host='claude', cost=None):
    return {'host': host, 'task': task, 'variant': variant, 'run': run, 'status': status, 'hash': 'h',
            'gate': {'accepted': gate, 'reason_code': None if gate is None else ('checks_passed' if gate else 'checks_failed'),
                     'released': False},
            'tokens': {'uncached': 1000, 'cached': 4000, 'output': 100, 'agents': []} if cost is not None else None,
            'cost_usd': cost, 'elapsed_s': 10.0}


class DiffChecks(unittest.TestCase):
    def test_added_lines_skip_headers_and_removals(self):
        self.assertEqual(bench_user.added_lines(DIFF), ['def test_value(): pass'])

    def test_each_kind_of_check(self):
        task = {'diff_contains': ['test_'], 'diff_excludes': ['print\\('], 'changed': [r'^src/'],
                'unchanged': [r'^docs/']}
        checks = bench_user.diff_checks(task, DIFF, ['src/app.py'])
        self.assertTrue(all(checks.values()), checks)
        checks = bench_user.diff_checks({'diff_contains': ['nothing'], 'unchanged': [r'\.py$']}, DIFF, ['src/app.py'])
        self.assertEqual(checks, {'diff_contains nothing': False, 'unchanged \\.py$': False})


class Scoring(unittest.TestCase):
    def test_summary_counts_and_excludes_harness_errors(self):
        cells = [cell('plain', 'passed', True), cell('plain', 'failed', False, run=2),
                 cell('plain', 'harness_error', run=3), cell('agentic', 'passed', True), cell('agentic', 'time_cap', None, run=2)]
        rows = {r['variant']: r for r in bench_user.summarize(cells, {})}
        self.assertEqual((rows['plain']['passed'], rows['plain']['n'], rows['plain']['harness_errors']), (1, 2, 1))
        self.assertEqual((rows['plain']['gate_accepted'], rows['plain']['gate_known']), (1, 2))
        self.assertEqual((rows['agentic']['passed'], rows['agentic']['n']), (1, 2))
        self.assertEqual((rows['agentic']['gate_accepted'], rows['agentic']['gate_known']), (1, 1))
        self.assertAlmostEqual(rows['plain']['pass_rate'], 0.5)

    def test_cost_uses_host_reported_cost(self):
        rows = {r['variant']: r for r in bench_user.summarize(
            [cell('plain', 'passed', cost=0.5), cell('plain', 'failed', cost=0.25, run=2)], {})}
        self.assertAlmostEqual(rows['plain']['cost_total'], 0.75)
        self.assertAlmostEqual(rows['plain']['cost_per_pass'], 0.75)

    def test_small_sample_never_claims_a_difference(self):
        cells = [cell('plain', 'failed', run=r) for r in range(1, 4)] + [cell('agentic', 'passed', run=r) for r in range(1, 4)]
        [delta] = bench_user.compare(bench_user.summarize(cells, {}))
        self.assertAlmostEqual(delta['pass_delta'], 1.0)
        self.assertTrue(delta['overlap'])
        self.assertIn('does not show a difference', delta['verdict'])

    def test_clear_difference_with_enough_runs(self):
        cells = ([cell('plain', 'passed' if r == 1 else 'failed', run=r) for r in range(1, 11)]
                 + [cell('agentic', 'failed' if r == 1 else 'passed', run=r) for r in range(1, 11)])
        [delta] = bench_user.compare(bench_user.summarize(cells, {}))
        self.assertFalse(delta['overlap'])
        self.assertIn('agentic passed more often', delta['verdict'])

    def test_missing_variant_has_no_comparison(self):
        [delta] = bench_user.compare(bench_user.summarize([cell('plain', 'passed')], {}))
        self.assertIsNone(delta['pass_delta'])



    def test_variant_dependent_harness_errors_are_flagged(self):
        cells = [cell('plain', 'passed'), cell('agentic', 'passed'), cell('agentic', 'harness_error', run=2),
                 cell('agentic', 'grading_error', run=3)]
        rows = {r['variant']: r for r in bench_user.summarize(cells, {})}
        self.assertEqual((rows['agentic']['harness_errors'], rows['agentic']['n']), (2, 1))
        self.assertAlmostEqual(rows['agentic']['error_rate'], 2 / 3)
        [delta] = bench_user.compare(list(rows.values()))
        self.assertTrue(delta['errors_differ'])
        self.assertIn('Harness errors differ between variants (plain 0, agentic 2)', delta['verdict'])


def plan_for(out, **extra):
    task = {'id': 't', 'prompt': 'p', 'acceptance': ['true']}
    return {'project': '/x/demo', 'head': 'a' * 40, 'hosts': ['claude'], 'runs': 1, 'out': str(out), 'tasks': [task],
            'install': 'config', 'key': 'k1', 'seconds': 480, 'agent_cmd': None, 'agentic': '/bin/false'} | extra


def git(root, *args):
    subprocess.run(['git', '-C', str(root), '-c', 'user.name=t', '-c', 'user.email=t@localhost', *args],
                   check=True, capture_output=True)


class Report(unittest.TestCase):
    def test_report_files_key_and_changed_tasks_are_left_out(self):
        with tempfile.TemporaryDirectory() as out:
            plan = plan_for(out)
            task = plan['tasks'][0]
            for c in (cell('plain', 'failed', False), cell('agentic', 'passed', True)):
                c['hash'] = bench_user.task_hash(task, plan)
                bench_user.write_result(Path(out) / 'runs' / f"{c['variant']}", c)
            stale = cell('agentic', 'failed', run=2)  # an older version of the task: another hash
            bench_user.write_result(Path(out) / 'runs' / 'stale', stale)
            markdown = bench_user.report(plan, out)
            self.assertIn('# agentic bench: demo', markdown)
            self.assertIn('Bench key `k1`', markdown)
            self.assertIn('| claude | plain | 0/1 |', markdown)
            self.assertIn('| claude | agentic | 1/1 |', markdown)
            self.assertIn('n = 1 runs', markdown)
            data = json.loads((Path(out) / 'report.json').read_text())
            self.assertEqual((len(data['cells']), data['key']), (2, 'k1'))
            self.assertEqual(data['difference'][0]['pass_delta'], 1.0)


class ResumeKey(unittest.TestCase):
    def test_task_hash_follows_key_and_caps(self):
        plan = plan_for('/tmp/x')
        task = plan['tasks'][0]
        first = bench_user.task_hash(task, plan)
        self.assertEqual(first, bench_user.task_hash(task, dict(plan)))
        for change in ({'key': 'k2'}, {'seconds': 60}, {'agent_cmd': 'true'}, {'cap': 1}):
            self.assertNotEqual(first, bench_user.task_hash(task, plan | change), change)

    def test_variant_key_follows_manifest_version_install_and_setup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            git(root, 'init', '-q')
            (root / 'a.txt').write_text('a')
            git(root, 'add', '-A')
            git(root, 'commit', '-q', '-m', 'a')
            head = subprocess.run(['git', '-C', tmp, 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
            plan = plan_for(tmp, project=tmp, head=head, agentic_version='v1', setup=[])
            first = bench_user.variant_key(plan)
            for change in ({'agentic_version': 'v2'}, {'install': 'default'}, {'setup': ['npm ci']},
                           {'tasks_rel': 'bench.yml'}):
                self.assertNotEqual(first, bench_user.variant_key(plan | change), change)
            (root / '.agentic.json').write_text('{}')
            git(root, 'add', '-A')
            git(root, 'commit', '-q', '-m', 'manifest')
            head2 = subprocess.run(['git', '-C', tmp, 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
            self.assertEqual(bench_user.head_file(plan | {'head': head2}, '.agentic.json'), '{}')
            self.assertIsNone(bench_user.head_file(plan, '.agentic.json'))


class Patterns(unittest.TestCase):
    def test_bad_python_pattern_is_reported_before_any_run(self):
        tasks = [{'id': 'a', 'diff_contains': ['ok', '('], 'changed': ['(?P<x>a)']}]
        [error] = bench_user.check_patterns(tasks)
        self.assertIn("task 'a': diff_contains: bad regular expression '('", error)
        with tempfile.TemporaryDirectory() as out:
            plan = plan_for(out, tasks=tasks)
            with self.assertRaises(bench_user.BenchError):
                bench_user.run(plan)
            self.assertFalse((Path(out) / 'variants').exists())


class SafeRemoval(unittest.TestCase):
    def test_rmtree_needs_a_marked_out_directory(self):
        with tempfile.TemporaryDirectory() as out:
            target = Path(out) / 'work'
            target.mkdir()
            with self.assertRaises(bench_user.BenchError):
                bench_user.safe_rmtree(target, out)
            (Path(out) / bench_user.OUT_MARKER).write_text('')
            bench_user.safe_rmtree(target, out)
            self.assertFalse(target.exists())
            with self.assertRaises(bench_user.BenchError):
                bench_user.safe_rmtree(Path(out).parent, out)


class PaidRuns(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        (self.out / bench_user.OUT_MARKER).write_text('')
        self.template = self.out / 'variants/plain'
        self.template.mkdir(parents=True)
        git(self.template, 'init', '-q')
        (self.template / 'a.txt').write_text('a')
        git(self.template, 'add', '-A')
        git(self.template, 'commit', '-q', '-m', 'a')
        self.plan = plan_for(self.out, hosts=['custom'], agent_cmd='true')

    def tearDown(self):
        self.tmp.cleanup()

    def test_grading_crash_keeps_the_paid_run_record(self):
        session = {'quota': False, 'rows': [{'uncached': 10, 'cached': 0}], 'exit': 0, 'cap': None, 'turns': 1,
                   'elapsed_s': 1.0, 'events': [], 'trace': self.out / 'trace.jsonl'}
        with mock.patch.object(bench_user.bench_sdlc, 'run_agent', return_value=session), \
                mock.patch.object(bench_user, 'grade', side_effect=re.error('bad')):
            result = bench_user.run_cell(self.plan, 'custom', self.plan['tasks'][0], 'plain', 1, self.template)
        self.assertEqual(result['status'], 'grading_error')
        self.assertIn('bad', result['reason'])
        self.assertEqual(result['elapsed_s'], 1.0)
        saved = json.loads((self.out / 'runs/custom-t-plain-r1/result.json').read_text())
        self.assertEqual(saved['status'], 'grading_error')

    def test_any_exception_in_a_run_writes_a_harness_error(self):
        info = {'base': 'b' * 40, 'key': 'k1'}
        with mock.patch.object(bench_user, 'prepare_variant', return_value=info), \
                mock.patch.object(bench_user, 'run_cell', side_effect=KeyError('boom')):
            bench_user.run(self.plan)
        for variant in bench_user.VARIANTS:
            saved = json.loads((self.out / f'runs/custom-t-{variant}-r1/result.json').read_text())
            self.assertEqual(saved['status'], 'harness_error')
            self.assertIn('KeyError', saved['reason'])

    def test_setup_failure_is_one_line(self):
        plan_path = self.out / 'plan.json'
        plan_path.write_text(json.dumps(self.plan | {'project': str(self.out / 'missing'), 'key': None}))
        stderr = io.StringIO()
        with mock.patch.object(sys, 'argv', ['bench_user.py', '--plan', str(plan_path)]), \
                contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(io.StringIO()):
            code = bench_user.main()
        self.assertEqual(code, 2)
        self.assertEqual(len(stderr.getvalue().strip().splitlines()), 1, stderr.getvalue())
        self.assertIn('[bench] error: git clone', stderr.getvalue())


class PlainVariant(unittest.TestCase):
    def test_strip_agentic_never_leaves_the_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, outside = Path(tmp) / 'clone', Path(tmp) / 'home'
            root.mkdir()
            outside.mkdir()
            (outside / 'mcp_config.json').write_text('{}')
            (outside / 'escape.md').write_text('x')
            (root / '.agent').mkdir()
            (root / '.agent/rule.md').write_text('rule')
            (root / 'app.py').write_text('x = 1')
            (root / 'link').symlink_to(outside)
            manifest = {'managed_files': [
                {'path': '.agent/rule.md'}, {'path': 'missing.md'},
                {'path': str(outside / 'mcp_config.json'), 'marker': 'config'},  # a global config (absolute)
                {'path': '../home/escape.md'}, {'path': 'link/escape.md'}, {'path': '.'}]}
            removed, edited, kept = bench_user.strip_agentic(root, json.dumps(manifest))
            self.assertEqual(sorted(removed), ['.agent/rule.md'])
            self.assertEqual((edited, kept), ([], []))
            self.assertTrue((outside / 'mcp_config.json').is_file())
            self.assertTrue((outside / 'escape.md').is_file())
            self.assertTrue((root / 'app.py').is_file())

    def test_merged_configs_keep_user_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / '.claude').mkdir()
            (root / '.codex').mkdir()
            gate = 'python3 "${CLAUDE_PROJECT_DIR:-.}/.agent/gate/gate.py" --host claude --event stop'
            settings = {'permissions': {'allow': ['Bash(ls:*)']}, 'hooks': {
                'Stop': [{'matcher': '', 'hooks': [{'type': 'command', 'command': gate}]},
                         {'matcher': '', 'hooks': [{'type': 'command', 'command': 'make fmt'}]}],
                'PreToolUse': [{'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': gate}]}]},
                'mcpServers': {'context7': {'url': 'x'}, 'mine': {'url': 'y'}}}
            (root / '.claude/settings.json').write_text(json.dumps(settings))
            (root / '.codex/config.toml').write_text('[features]\nmemories = true\nother = 1\n[mcp_servers.context7]\nurl = "x"\n')
            (root / '.agent').mkdir()
            only_agentic = {'hooks': {'Stop': [{'matcher': '', 'hooks': [{'type': 'command', 'command': gate}]}]}}
            (root / '.agent/only.json').write_text(json.dumps(only_agentic))
            manifest = {'managed_files': [{'path': '.claude/settings.json', 'marker': 'config'},
                                          {'path': '.codex/config.toml', 'marker': 'config'},
                                          {'path': '.agent/only.json', 'marker': 'config'}],
                        'config_owned_keys': {'.claude/settings.json': ['/mcpServers/context7'],
                                              '.codex/config.toml': ['features.memories', 'mcp_servers.context7']}}
            removed, edited, kept = bench_user.strip_agentic(root, json.dumps(manifest))
            self.assertEqual(sorted(edited), ['.claude/settings.json', '.codex/config.toml'])
            self.assertEqual(sorted(removed), ['.agent/only.json'])
            data = json.loads((root / '.claude/settings.json').read_text())
            self.assertEqual(data, {'permissions': {'allow': ['Bash(ls:*)']}, 'hooks': {
                'Stop': [{'matcher': '', 'hooks': [{'type': 'command', 'command': 'make fmt'}]}]},
                'mcpServers': {'mine': {'url': 'y'}}})
            self.assertEqual((root / '.codex/config.toml').read_text(), '[features]\nother = 1\n')


class InstallIsolation(unittest.TestCase):
    def test_install_step_gets_an_isolated_home_with_the_user_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, project, config = Path(tmp) / 'out', Path(tmp) / 'clone', Path(tmp) / 'config'
            for path in (out, project, config / 'agentic'):
                path.mkdir(parents=True)
            (out / bench_user.OUT_MARKER).write_text('')
            (config / 'agentic/config.json').write_text('{}')
            fake = Path(tmp) / 'agentic'
            fake.write_text('#!/bin/sh\necho "$HOME $XDG_CONFIG_HOME" > "$3/seen"\n')
            fake.chmod(0o755)
            plan = plan_for(out, agentic=str(fake), install='default', hosts=['claude'])
            with mock.patch.dict(bench_user.os.environ, {'XDG_CONFIG_HOME': str(config)}):
                bench_user.install_agentic(plan, project)
            home, xdg = (project / 'seen').read_text().split()
            self.assertEqual(Path(home), out / 'install-home')
            self.assertTrue((Path(xdg) / 'agentic/config.json').is_file())


if __name__ == '__main__':
    unittest.main()
