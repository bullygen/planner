"""Prepare or run small sequential pytest groups through scripts/local_check.py.

Historical durations are used only to partition work under the 60-second guard.
Acceptance is derived from new JUnit files, never from those timing estimates.
"""

import argparse
from collections import Counter
import json
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def junit_id(node):
    path, _, test = node.partition('::')
    base, bracket, parameters = test.partition('[')
    *classes, name = base.split('::')
    return '.'.join([path.removesuffix('.py').replace('/', '.'), *classes]), name + bracket + parameters


def main(owner):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('prepare', 'run', 'report'))
    parser.add_argument('--directory', required=True, type=Path)
    parser.add_argument('--collection', type=Path)
    parser.add_argument('--timings', action='append', default=[], type=Path)
    parser.add_argument('--index', type=int)
    parser.add_argument('--python', type=Path, default=Path(sys.executable))
    parser.add_argument('--test-mode', choices=('source', 'installed'), default='installed')
    parser.add_argument('--migration-map', type=Path, help='Translate historical timing IDs, never their pass/fail results')
    args = parser.parse_args()
    root = args.directory
    plan = root / 'batches.json'
    if args.mode == 'prepare':
        if plan.exists():
            raise SystemExit('Refusing to overwrite a test plan')
        nodes = [line.strip() for line in args.collection.read_text().splitlines()
                 if line.startswith('tests/') and '::' in line]
        assert nodes and len(nodes) == len(set(nodes))
        assert all(node.startswith('tests/' + owner + '/') for node in nodes), 'The collection must belong to this suite'
        durations = {}
        for source in args.timings:
            paths = source.glob('*.xml') if source.is_dir() else [source]
            for path in paths:
                for case in ET.parse(path).iter('testcase'):
                    if any(case.find(tag) is not None for tag in ('failure', 'error', 'skipped')):
                        continue
                    key = case.attrib.get('classname', ''), case.attrib['name']
                    durations[key] = max(durations.get(key, 0.), float(case.attrib.get('time', 0.)))
        timing_map = json.loads(args.migration_map.read_text())['nodes'] if args.migration_map else {}
        reverse = {new: old for old, new in timing_map.items()}
        batches, batch, seconds = [], [], 0.
        for node in nodes:
            parts = node.split('::')
            key = '.'.join([parts[0].removesuffix('.py').replace('/', '.'), *parts[1:-1]]), parts[-1]
            address = parts[0] + '::' + parts[1].split('[', 1)[0]
            old = reverse.get(address)
            if old:
                old_parts = (old + node[len(address):]).split('::')
                old_key = '.'.join([old_parts[0].removesuffix('.py').replace('/', '.'), *old_parts[1:-1]]), old_parts[-1]
            else:
                old_key = key
            cost = durations.get(key, durations.get(old_key, .25))
            if batch and (seconds + cost > 18 or len(batch) >= (15 if owner == 'app' else 35)):
                batches.append(batch)
                batch, seconds = [], 0.
            batch.append(node)
            seconds += cost
        if batch:
            batches.append(batch)
        root.mkdir(parents=True, exist_ok=True)
        plan.write_text(json.dumps({'suite': owner, 'mode': args.test_mode, 'python': str(args.python.absolute()),
                                   'collection': str(args.collection), 'nodes': nodes, 'batches': batches,
                                   'timing_estimates_only': list(map(str, args.timings))}, indent=2) + '\n')
        print(json.dumps({'tests': len(nodes), 'batches': len(batches)}))
        return
    record = json.loads(plan.read_text())
    assert record['suite'] == owner
    if args.mode == 'run':
        nodes = record['batches'][args.index]
        prefix = root / f'batch-{args.index:03d}'
        if prefix.with_suffix('.json').exists():
            raise SystemExit('Refusing to overwrite a completed batch')
        started = time.monotonic()
        result = subprocess.run([record['python'], '-I', str(ROOT / 'scripts' / owner / 'check_tests.py'),
            '--mode', record['mode'], '--', '-q', *nodes, '--junitxml=' + str(prefix.with_suffix('.xml'))],
            cwd=ROOT, check=False)
        prefix.with_suffix('.json').write_text(json.dumps({'nodes': nodes, 'exit_code': result.returncode,
                                                          'wall_s': time.monotonic() - started}, indent=2) + '\n')
        raise SystemExit(result.returncode)
    completed, failed, absent, skipped = [], [], [], []
    for index, nodes in enumerate(record['batches']):
        path = root / f'batch-{index:03d}.json'
        if not path.is_file() or not path.with_suffix('.xml').is_file():
            absent.extend(nodes)
            continue
        receipt = json.loads(path.read_text())
        suite = ET.parse(path.with_suffix('.xml'))
        cases = list(suite.iter('testcase'))
        coverage_matches = (receipt['nodes'] == nodes and
                            Counter(junit_id(node) for node in nodes) ==
                            Counter((case.get('classname'), case.get('name')) for case in cases))
        problems = [case.attrib for case in cases
                    if any(case.find(tag) is not None for tag in ('failure', 'error'))]
        skipped.extend(case.attrib for case in cases if case.find('skipped') is not None)
        if receipt['exit_code'] or problems or not coverage_matches:
            failed.append({'batch': index, 'exit_code': receipt['exit_code'], 'failures': problems,
                           'coverage_matches': coverage_matches})
        else:
            successful = {(case.get('classname'), case.get('name')) for case in cases if case.find('skipped') is None}
            completed.extend(node for node in nodes if junit_id(node) in successful)
    covered = Counter(node for batch in record['batches'] for node in batch)
    plan_matches = covered == Counter(record['nodes']) and len(covered) == len(record['nodes'])
    report = {'total': len(record['nodes']), 'passed_batch_nodes': len(completed), 'plan_matches': plan_matches,
              'failed_batches': failed, 'missing_nodes': absent, 'skipped': skipped,
              'status': 'PASS' if plan_matches and not (failed or absent or skipped) else 'INCOMPLETE'}
    (root / 'summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(report, ensure_ascii=False))
    raise SystemExit(0 if report['status'] == 'PASS' else 1)
