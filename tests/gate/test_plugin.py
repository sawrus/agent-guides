"""Tests of the Claude Code plugin (plugins/agentic-gate, .claude-plugin/marketplace.json)."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / 'plugins/agentic-gate'
MARKETPLACE = ROOT / '.claude-plugin/marketplace.json'
GATE = ROOT / 'extensions/codex/hooks/gate/gate.py'
AUTHOR = ['-c', 'user.name=t', '-c', 'user.email=t@localhost']


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def hook_commands():
    hooks = load(PLUGIN / 'hooks/hooks.json')['hooks']
    return {event: [h['command'] for group in groups for h in group['hooks']] for event, groups in hooks.items()}


class Manifests(unittest.TestCase):
    def test_marketplace_points_to_the_plugin(self):
        market = load(MARKETPLACE)
        self.assertEqual(market['name'], 'agentic')
        self.assertTrue(market['owner']['name'])
        (entry,) = market['plugins']
        self.assertEqual(entry['source'], './plugins/agentic-gate')
        manifest = load(ROOT / entry['source'] / '.claude-plugin/plugin.json')
        self.assertEqual(entry['name'], manifest['name'])

    def test_plugin_version_is_the_release_version(self):
        cargo = re.search(r'^version = "([^"]+)"', (ROOT / 'Cargo.toml').read_text(), re.M).group(1)
        manifest = load(PLUGIN / '.claude-plugin/plugin.json')
        self.assertEqual(manifest['version'], cargo)
        self.assertEqual(manifest['license'], 'MIT')

    def test_hooks_cover_the_gate_events_and_reference_existing_files(self):
        commands = hook_commands()
        self.assertEqual(set(commands), {'Stop', 'PreToolUse', 'SessionStart'})
        for event, name in (('Stop', 'stop'), ('PreToolUse', 'guard'), ('SessionStart', 'start')):
            (command,) = commands[event]
            self.assertIn(f'--event {name}', command)
            self.assertIn('"${CLAUDE_PLUGIN_ROOT}/hooks/gate.py"', command)
            # One interpreter is picked, never `python3 ... || python ...`: that would rerun a gate that blocks.
            self.assertTrue(command.startswith('"$(command -v python3 || command -v python || echo python3)" '))
            self.assertEqual(command.count('gate.py'), 1)
            self.assertNotIn(') || ', command)
            self.assertTrue(command.endswith('--project-dir "${CLAUDE_PROJECT_DIR:-.}"'))
            relative = re.search(r'\$\{CLAUDE_PLUGIN_ROOT\}/([^"]+)', command).group(1)
            self.assertTrue((PLUGIN / relative).is_file(), relative)

    def test_plugin_copy_equals_the_source(self):
        self.assertEqual((PLUGIN / 'hooks/gate.py').read_bytes(), GATE.read_bytes())


class WithInstalledGate(unittest.TestCase):
    """A project with the plugin and `agentic install` has two Stop hooks. The gate must run its checks once."""

    def run_stop(self, script, root, out):
        result = subprocess.run([sys.executable, str(script), '--host', 'claude', '--event', 'stop',
                                 '--project-dir', str(root)], input=json.dumps({'session_id': 's'}),
                                capture_output=True, text=True, timeout=60,
                                env={**os.environ, 'AGENTIC_GATE_STOP_REUSE_SECONDS': '10'})
        out.append(result)

    def test_parallel_stops_run_the_checks_once(self):
        root = Path(tempfile.mkdtemp(prefix='plugin-'))
        self.addCleanup(shutil.rmtree, root, True)
        (root / 'Makefile').write_text('test:\n\t@echo run >> runs.log; sleep 1; echo boom; exit 1\nlint:\n\t@true\n')
        (root / 'app.py').write_text('x = 1\n')
        subprocess.run(['git', 'init', '-q'], cwd=root, check=True)
        subprocess.run(['git', 'add', '-A'], cwd=root, check=True)
        subprocess.run(['git', *AUTHOR, 'commit', '-q', '-m', 'init'], cwd=root, check=True)
        (root / 'app.py').write_text('x = 2\n')
        installed = root / '.agent/gate/gate.py'
        installed.parent.mkdir(parents=True)
        shutil.copy(GATE, installed)
        out = []
        threads = [threading.Thread(target=self.run_stop, args=(script, root, out))
                   for script in (PLUGIN / 'hooks/gate.py', installed)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(out), 2)
        replies = [json.loads(r.stdout) for r in out]
        self.assertEqual(replies[0], replies[1])
        self.assertEqual(replies[0]['decision'], 'block')
        self.assertEqual((root / 'runs.log').read_text().count('run'), 1)
        state = json.loads((root / '.agentic/gate/state.json').read_text())
        self.assertEqual(state['s']['blocks'], 1)

    def test_guard_denies_once_per_hook(self):
        root = Path(tempfile.mkdtemp(prefix='plugin-'))
        self.addCleanup(shutil.rmtree, root, True)
        payload = {'tool_name': 'Bash', 'tool_input': {'command': 'git push --force origin main'}}
        for script in (PLUGIN / 'hooks/gate.py', GATE):
            result = subprocess.run([sys.executable, str(script), '--host', 'claude', '--event', 'guard',
                                     '--project-dir', str(root)], input=json.dumps(payload),
                                    capture_output=True, text=True, timeout=30)
            reply = json.loads(result.stdout)['hookSpecificOutput']
            self.assertEqual(reply['permissionDecision'], 'deny')


if __name__ == '__main__':
    unittest.main()
