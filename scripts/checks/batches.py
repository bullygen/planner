"""Prepare or run small sequential pytest groups through scripts/local_check.py.

Historical durations are used only to partition work under the 60-second guard.
Acceptance is derived from new JUnit files, never from those timing estimates.
"""

import argparse
import json
import os
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('prepare', 'run', 'report'))
    parser.add_argument('--directory', required=True, type=Path)
    parser.add_argument('--collection', type=Path)
    parser.add_argument('--timings', action='append', default=[], type=Path)
    parser.add_argument('--index', type=int)
    args = parser.parse_args()
    root = args.directory
    plan = root / 'batches.json'
    if args.mode == 'prepare':
        if plan.exists():
            raise SystemExit('Refusing to overwrite a test plan')
        nodes = [line.strip() for line in args.collection.read_text().splitlines()
                 if line.startswith('tests/') and '::' in line]
        assert nodes and len(nodes) == len(set(nodes))
        durations = {}
        for source in args.timings:
            paths = source.glob('*.xml') if source.is_dir() else [source]
            for path in paths:
                for case in ET.parse(path).iter('testcase'):
                    if any(case.find(tag) is not None for tag in ('failure', 'error', 'skipped')):
                        continue
                    key = case.attrib.get('classname', ''), case.attrib['name']
                    durations[key] = max(durations.get(key, 0.), float(case.attrib.get('time', 0.)))
        batches, batch, seconds = [], [], 0.
        for node in nodes:
            parts = node.split('::')
            key = '.'.join([parts[0].removesuffix('.py').replace('/', '.'), *parts[1:-1]]), parts[-1]
            cost = durations.get(key, .25)
            if batch and (seconds + cost > 18 or len(batch) >= 35):
                batches.append(batch)
                batch, seconds = [], 0.
            batch.append(node)
            seconds += cost
        if batch:
            batches.append(batch)
        root.mkdir(parents=True, exist_ok=True)
        plan.write_text(json.dumps({'collection': str(args.collection), 'nodes': nodes, 'batches': batches,
                                   'timing_estimates_only': list(map(str, args.timings))}, indent=2) + '\n')
        print(json.dumps({'tests': len(nodes), 'batches': len(batches)}))
        return
    record = json.loads(plan.read_text())
    if args.mode == 'run':
        nodes = record['batches'][args.index]
        prefix = root / f'batch-{args.index:03d}'
        if prefix.with_suffix('.json').exists():
            raise SystemExit('Refusing to overwrite a completed batch')
        environment = dict(os.environ, PYTHONPATH=os.pathsep.join(map(str, (
            Path('src').resolve(), Path('src/app/backend').resolve()))))
        started = time.monotonic()
        result = subprocess.run([sys.executable, '-m', 'pytest', '-q', *nodes,
                                 '--junitxml=' + str(prefix.with_suffix('.xml'))], env=environment, check=False)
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
        problems = [case.attrib for case in suite.iter('testcase')
                    if any(case.find(tag) is not None for tag in ('failure', 'error'))]
        skipped.extend(case.attrib for case in suite.iter('testcase') if case.find('skipped') is not None)
        if receipt['exit_code'] or problems:
            failed.append({'batch': index, 'exit_code': receipt['exit_code'], 'failures': problems})
        else:
            completed.extend(nodes)
    report = {'total': len(record['nodes']), 'passed_batch_nodes': len(completed),
              'failed_batches': failed, 'missing_nodes': absent, 'skipped': skipped,
              'status': 'PASS' if not (failed or absent or skipped) else 'INCOMPLETE'}
    (root / 'summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
