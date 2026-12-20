"""Match fresh JUnit observations and explicit reruns to an actual pytest collection."""

import argparse
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path


def identity(node):
    address, separator, parameters = node.partition('[')
    parts = address.split('::')
    return ('.'.join([parts[0].removesuffix('.py').replace('/', '.'), *parts[1:-1]]),
            parts[-1] + (separator + parameters if separator else ''))


def collection(path):
    nodes = [line.strip() for line in path.read_text().splitlines() if line.startswith('tests/') and '::' in line]
    unique = {identity(node): node for node in nodes}
    if not nodes or len(unique) != len(nodes):
        raise ValueError('2646_CHECK_COLLECTION_INVALID: Collection must contain distinct node IDs')
    return unique


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--collection', type=Path, required=True)
    parser.add_argument('--batches', type=Path, required=True)
    parser.add_argument('--rerun', type=Path, action='append', default=[])
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    expected = collection(args.collection)
    nodes = expected.values()
    observations, outside = {}, []
    inputs = [*sorted(args.batches.glob('batch-*.xml')), *args.rerun]
    for path in inputs:
        for case in ET.parse(path).iter('testcase'):
            key = (case.attrib.get('classname', ''), case.attrib['name'])
            status = next((tag for tag in ('failure', 'error', 'skipped') if case.find(tag) is not None), 'passed')
            row = {'status': status, 'evidence': str(path), 'seconds': float(case.attrib.get('time', 0.))}
            if key not in expected:
                outside.append({'identity': list(key), **row})
            else:
                observations.setdefault(expected[key], []).append(row)
    missing = sorted(set(nodes) - observations.keys())
    failed = {node: rows for node, rows in observations.items() if rows[-1]['status'] != 'passed'}
    repaired = {node: rows for node, rows in observations.items()
                if rows[-1]['status'] == 'passed' and any(row['status'] != 'passed' for row in rows[:-1])}
    peaks = []
    for log in args.batches.glob('batch-*.log'):
        peaks.extend(float(value) for value in re.findall(r'Память cgroup по ядру: peak=([0-9.]+) MiB', log.read_text()))
    report = {'status': 'PASS' if not (missing or failed or outside) else 'INCOMPLETE',
              'collected': len(nodes), 'passed': sum(rows[-1]['status'] == 'passed' for rows in observations.values()),
              'missing': missing, 'failed_or_skipped': failed, 'unexpected': outside, 'repaired': repaired,
              'peak_batch_cgroup_mib': max(peaks) if peaks else None,
              'scope': 'exact collection with explicit ordered reruns; no scientific or target-server claim',
              'inputs': list(map(str, inputs))}
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({key: value for key, value in report.items() if key != 'inputs'}, ensure_ascii=False))
    raise SystemExit(0 if report['status'] == 'PASS' else 1)


if __name__ == '__main__':
    main()
