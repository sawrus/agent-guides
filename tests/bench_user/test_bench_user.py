"""Offline tests of `agentic bench` scoring (scripts/bench_user.py): diff checks, summary, comparison, report."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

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


class Report(unittest.TestCase):
    def test_report_files_and_changed_tasks_are_left_out(self):
        with tempfile.TemporaryDirectory() as out:
            task = {'id': 't', 'prompt': 'p', 'acceptance': ['true']}
            plan = {'project': '/x/demo', 'head': 'a' * 40, 'hosts': ['claude'], 'runs': 1, 'out': out, 'tasks': [task]}
            for c in (cell('plain', 'failed', False), cell('agentic', 'passed', True)):
                c['hash'] = bench_user.task_hash(task, plan)
                bench_user.write_result(Path(out) / 'runs' / f"{c['variant']}", c)
            stale = cell('agentic', 'failed', run=2)  # an older version of the task: another hash
            bench_user.write_result(Path(out) / 'runs' / 'stale', stale)
            markdown = bench_user.report(plan, out)
            self.assertIn('# agentic bench: demo', markdown)
            self.assertIn('| claude | plain | 0/1 |', markdown)
            self.assertIn('| claude | agentic | 1/1 |', markdown)
            self.assertIn('n = 1 runs', markdown)
            data = json.loads((Path(out) / 'report.json').read_text())
            self.assertEqual(len(data['cells']), 2)
            self.assertEqual(data['difference'][0]['pass_delta'], 1.0)


class PlainVariant(unittest.TestCase):
    def test_strip_agentic_removes_managed_files_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / '.agent').mkdir()
            (root / '.agent/rule.md').write_text('rule')
            (root / 'app.py').write_text('x = 1')
            (root / '.agentic.json').write_text(json.dumps({'managed_files': [{'path': '.agent/rule.md'},
                                                                              {'path': 'missing.md'}]}))
            self.assertEqual(sorted(bench_user.strip_agentic(root)), ['.agent/rule.md', '.agentic.json'])
            self.assertTrue((root / 'app.py').is_file())


if __name__ == '__main__':
    unittest.main()
