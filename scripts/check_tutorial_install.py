"""Execute each open tutorial with explicit inputs against the installed wheel.

Preparation may reuse a command list, but never inherits its previous statuses,
times or outputs. Each run produces new evidence under the chosen directory.
Run each tutorial separately through local_check.py --tutorial.
"""

import argparse
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMAGE = 'tutorials/scenarios/11_svlbi_image_example.py'
GEOMETRY = 'tutorials/scenarios/08_svlbi_geometry.py'
INPUT_FLAGS = {'--ephemeris', '--eop', '--catalogue-file', '--orbit', '--execution', '--benchmark-config'}


def checksum(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('prepare', 'run', 'report'))
    parser.add_argument('--directory', type=Path, required=True)
    parser.add_argument('--commands', type=Path)
    parser.add_argument('--replace-root')
    parser.add_argument('--python', type=Path)
    parser.add_argument('--index', type=int)
    args = parser.parse_args()
    work = args.directory.resolve()
    plan = work / 'plan.json'
    if args.mode == 'prepare':
        if plan.exists():
            raise SystemExit('Refusing to overwrite a tutorial plan')
        document = json.loads(args.commands.read_text())
        commands = document['results'] if isinstance(document, dict) else document
        rows = []
        for item in commands:
            source = ROOT / item['file']
            assert source.is_relative_to(ROOT / 'tutorials') and source.is_file()
            options = [value.replace(args.replace_root, str(work)) for value in item['args']]
            if item['file'] == GEOMETRY:
                options[options.index('--execution') + 1] = str(work / 'inputs/svlbi-execution.json')
            rows.append({'file': item['file'], 'args': options, 'source_sha256': checksum(source),
                         'nominal_only': '--nominal' in options})
        # Geometry consumes a newly generated execution; no old numerical result
        # from an earlier verification run is accepted as this run's input.
        image_row, = [row for row in rows if row['file'] == IMAGE]
        rows.remove(image_row)
        rows.insert(next(index for index, row in enumerate(rows) if row['file'] == GEOMETRY), image_row)
        actual = {str(path.relative_to(ROOT)) for path in (ROOT / 'tutorials').rglob('*.py')
                  if path.name != '__init__.py'}
        assert {row['file'] for row in rows} == actual and len(rows) == len(actual)
        work.mkdir(parents=True, exist_ok=True)
        plan.write_text(json.dumps({'python': str(args.python.absolute()), 'tutorials': rows,
                                   'commands_source': str(args.commands), 'previous_results_reused': False},
                                  ensure_ascii=False, indent=2) + '\n')
        print(json.dumps({'tutorials': len(rows), 'status': 'PREPARED'}))
        return
    specification = json.loads(plan.read_text())
    if args.mode == 'report':
        receipts = [work / f'result-{index:03d}.json' for index in range(len(specification['tutorials']))]
        present = [json.loads(path.read_text()) for path in receipts if path.is_file()]
        report = {'total': len(receipts), 'observed': len(present),
                  'passed': sum(row['exit_code'] == 0 for row in present),
                  'failed': [row['file'] for row in present if row['exit_code'] != 0],
                  'nominal_only': [row['file'] for row in present if row['nominal_only']],
                  'scientific_acceptance': False}
        report['status'] = 'PASS' if len(present) == len(receipts) and not report['failed'] else 'INCOMPLETE'
        (work / 'summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps(report, ensure_ascii=False))
        raise SystemExit(0 if report['status'] == 'PASS' else 1)
    row = specification['tutorials'][args.index]
    receipt = work / f'result-{args.index:03d}.json'
    if receipt.exists():
        raise SystemExit('Refusing to replace an executed tutorial receipt')
    assert checksum(ROOT / row['file']) == row['source_sha256'], 'Tutorial source changed after planning'
    environment = {key: value for key, value in os.environ.items() if key != 'PYTHONPATH'}
    python = specification['python']
    location = subprocess.check_output([python, '-I', '-c',
        ('import planner, sys; from pathlib import Path; '
        'assert Path(planner.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()); '
        'print(planner.__file__)')], env=environment, text=True).strip()
    inputs = {}
    for index, option in enumerate(row['args'][:-1]):
        if option in INPUT_FLAGS:
            path = Path(row['args'][index + 1]).resolve()
            inputs[str(path)] = {'sha256': checksum(path), 'size_bytes': path.stat().st_size}
    started = time.monotonic()
    result = subprocess.run([python, '-I', str(ROOT / row['file']), *row['args']], cwd=ROOT, env=environment, check=False)
    completed = {**row, 'python': python, 'package': location, 'inputs': inputs,
                 'exit_code': result.returncode, 'seconds': time.monotonic() - started,
                 'scientific_acceptance': False}
    if result.returncode == 0 and row['file'] == IMAGE:
        output = Path(row['args'][row['args'].index('--output') + 1]).with_suffix('.result.json')
        value = json.loads(output.read_text())
        assert value['twin']['success']
        destination = work / 'inputs/svlbi-execution.json'
        destination.parent.mkdir(exist_ok=True)
        destination.write_text(json.dumps(value['twin'], ensure_ascii=False, indent=2) + '\n')
        completed['geometry_input'] = {'file': str(destination), 'sha256': checksum(destination),
                                       'source_result_sha256': checksum(output)}
    receipt.write_text(json.dumps(completed, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'file': row['file'], 'exit_code': result.returncode, 'seconds': completed['seconds']}))
    raise SystemExit(result.returncode)


if __name__ == '__main__':
    main()
