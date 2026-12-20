"""Run exactly one suite with explicit paths; no implicit cwd/glob collection."""

import argparse
import json
import os
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path

from scripts.checks.build import app_source

ROOT = Path(__file__).resolve().parents[2]


def main(owner):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=('source', 'installed'), default='installed')
    args, options = parser.parse_known_args()
    if options[:1] == ['--']:
        options = options[1:]
    if 'aps-local-check-' not in Path('/proc/self/cgroup').read_text():
        raise SystemExit('2480_CHECK_GUARD_REQUIRED: Run this local verification through python3 scripts/local_check.py -- ...')
    suite = 'tests/' + owner
    selected = [option for option in options if option.startswith('tests/')]
    if any(not (value.split('::')[0] == suite or value.split('::')[0].startswith(suite + '/')) for value in selected):
        parser.error('2515_CHECK_TEST_OWNER: A suite routine cannot select tests owned by the other package')
    dependency = None
    if owner == 'app' or args.mode == 'installed':
        probe = subprocess.run([sys.executable, '-I', '-c',
            ('import json,planner; from pathlib import Path; from importlib import metadata; '
             'distribution=metadata.distribution("asc-mission-planner"); '
             'assert Path(planner.__file__).resolve()==Path(distribution.locate_file("planner/__init__.py")).resolve(); '
             'print(json.dumps({"version":distribution.version,"package":planner.__file__}))')],
             cwd=ROOT, check=True, capture_output=True, text=True)
        dependency = json.loads(probe.stdout)
        if Path(dependency['package']).resolve().is_relative_to(ROOT / 'src'):
            raise SystemExit('2483_CHECK_IMPORT_SOURCE: Use an installed planner wheel, not checkout/editable planner')
    environment = dict(os.environ)
    environment.pop('PYTHONPATH', None)
    location = app_source() if owner == 'app' and args.mode == 'source' else nullcontext('src')
    with location as source:
        paths = '.'
        if args.mode == 'source':
            paths += ' ' + source
            environment['PYTHONPATH'] = str(ROOT / source)
        print(json.dumps({'suite': owner, 'mode': args.mode, 'planner_dependency': dependency,
            'python': sys.executable, 'source_paths': [source] if args.mode == 'source' else []}), flush=True)
        command = [sys.executable, '-I', '-m', 'pytest', '-c', 'pytest-' + owner + '.ini',
                   '-o', 'pythonpath=' + paths, *([] if selected else [suite]), *options]
        raise SystemExit(subprocess.run(command, cwd=ROOT, env=environment, check=False).returncode)
