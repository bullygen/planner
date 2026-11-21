"""Assemble the Workbench and portable manuals in a container image or bounded local build."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.app.build_reference import build
from scripts.app.check_web import WEB, run_action


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manual', required=True, type=Path)
    args = parser.parse_args()
    if ('aps-local-check-' not in Path('/proc/self/cgroup').read_text()
            and not any(p.exists() for p in (Path('/run/.containerenv'), Path('/.dockerenv')))):
        raise SystemExit('Local builds run through scripts/local_check.py')
    for action in ('bootstrap', 'install', 'schemas', 'build'):
        run_action(action, planner_python=Path(sys.executable))
    build()
    version = json.loads((WEB/'toolchain.json').read_text())['version']
    node = ROOT/'build/tools'/f'node-{version}-linux-x64/bin/node'
    subprocess.run([node, WEB/'build-guide.mjs', '--portable', args.manual.resolve()], check=True)


if __name__ == '__main__':
    main()
