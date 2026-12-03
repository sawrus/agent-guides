#!/usr/bin/env python3
"""Check that the Claude Code plugin matches its sources (docs/claude-code/plugin.md).

The plugin copy of gate.py must equal extensions/codex/hooks/gate/gate.py, and plugin.json must carry the
version of Cargo.toml. `--write-version` rewrites the plugin version (used by `make plugin-sync`).
"""
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / 'plugins/agentic-gate'
SOURCE = ROOT / 'extensions/codex/hooks/gate/gate.py'


def cargo_version():
    return re.search(r'^version = "([^"]+)"', (ROOT / 'Cargo.toml').read_text(), re.M).group(1)


def main():
    manifest = PLUGIN / '.claude-plugin/plugin.json'
    if '--write-version' in sys.argv:
        text = re.sub(r'("version"\s*:\s*")[^"]*(")', rf'\g<1>{cargo_version()}\2', manifest.read_text(), count=1)
        manifest.write_text(text)
        return 0
    errors = []
    if (PLUGIN / 'hooks/gate.py').read_bytes() != SOURCE.read_bytes():
        errors.append('plugins/agentic-gate/hooks/gate.py differs from the gate source: run `make plugin-sync`')
    version = json.loads(manifest.read_text())['version']
    if version != cargo_version():
        errors.append(f'plugin version {version} differs from Cargo.toml {cargo_version()}: run `make plugin-sync`')
    for error in errors:
        print(f'[agentic][error] {error}')
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
