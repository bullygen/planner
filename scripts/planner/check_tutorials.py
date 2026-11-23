"""Execute each open tutorial with explicit inputs against the installed wheel.

Preparation may reuse a command list, but never inherits its previous statuses,
times or outputs. Each run produces new evidence under the chosen directory.
Run each tutorial separately through local_check.py --tutorial.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
IMAGE = 'tutorials/scenarios/11_svlbi_image_example.py'
GEOMETRY = 'tutorials/scenarios/08_svlbi_geometry.py'
INPUT_FLAGS = {'--ephemeris', '--eop', '--catalogue-file', '--orbit', '--benchmark-config',
               '--project-bundle', '--icrf3', '--intent', '--dataset'}
COMMANDS = Path(__file__).with_name('tutorial_commands.json')


def checksum(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def input_files(row):
    flags = INPUT_FLAGS | {'--execution'} if row['file'] == GEOMETRY else INPUT_FLAGS
    options = row['args']
    return {str(Path(value).resolve()) for flag, value in zip(options, options[1:]) if flag in flags}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('prepare', 'run', 'report'))
    parser.add_argument('--directory', type=Path, required=True)
    parser.add_argument('--commands', type=Path, default=COMMANDS)
    parser.add_argument('--replace-root')
    parser.add_argument('--model-inputs', type=Path, default=ROOT / 'build/aps/projects/model-inputs/models')
    parser.add_argument('--icrf3', type=Path, help='Local IERS ICRF3 S/X catalogue')
    parser.add_argument('--eop', type=Path, help='IERS C04 table matching the installed ARIADNA catalogues')
    parser.add_argument('--python', type=Path)
    parser.add_argument('--index', type=int)
    args = parser.parse_args()
    work = args.directory.resolve()
    plan = work / 'plan.json'
    if args.mode == 'prepare':
        if plan.exists():
            raise SystemExit('Refusing to overwrite a tutorial plan')
        if args.python is None:
            parser.error('prepare requires --python pointing to the installed planner')
        document = json.loads(args.commands.read_text())
        commands = document['results'] if isinstance(document, dict) else document
        standard = args.commands.resolve() == COMMANDS.resolve()
        paths = {'{work}': str(work), '{models}': str(args.model_inputs.resolve())}
        if standard:
            if not args.icrf3 or not args.icrf3.is_file():
                parser.error('The standard set requires --icrf3 with the IERS S/X catalogue')
            paths['{icrf3}'] = str(args.icrf3.resolve())
            eop = args.eop or Path(subprocess.check_output([args.python, '-I', '-c',
                "import ariadna_data; print(ariadna_data.catalogue_directory()/'EOPC04_14_IAU2000_62-now.cat')"],
                text=True).strip())
            paths['{eop}'] = str(eop.resolve(strict=True))
        if args.replace_root:
            paths[args.replace_root] = str(work)
        rows = []
        for item in commands:
            source = ROOT / item['file']
            assert source.is_relative_to(ROOT / 'tutorials') and source.is_file()
            options = list(item['args'])
            for token, path in paths.items():
                options = [value.replace(token, path) for value in options]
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
        fixed_inputs = {}
        runtime = None
        if standard:
            for row in rows:
                if row['file'] != GEOMETRY:
                    for name in sorted(input_files(row)):
                        if name not in fixed_inputs:
                            fixed_inputs[name] = checksum(Path(name))
            (work / 'out').mkdir(exist_ok=True)
            runtime = Path(tempfile.mkdtemp(prefix='runtime-data-', dir=work))
            try:
                shutil.copytree(args.model_inputs / 'soap/Files', runtime / 'projects/model-inputs/models/soap/Files')
            except BaseException:
                shutil.rmtree(runtime)
                raise
            for row in rows:
                row['args'] = [s.replace('{soap_data}', str(runtime / 'projects/model-inputs/models/soap')) for s in row['args']]
        plan.write_text(json.dumps({'python': str(args.python.absolute()), 'tutorials': rows,
                                   'private_runtime': standard, 'runtime_directory': runtime.name if runtime else None,
                                   'input_hashes': fixed_inputs,
                                   'commands_source': str(args.commands), 'previous_results_reused': False},
                                  ensure_ascii=False, indent=2) + '\n')
        print(json.dumps({'tutorials': len(rows), 'status': 'PREPARED'}))
        return
    specification = json.loads(plan.read_text())
    if args.mode == 'report':
        rows = specification['tutorials']
        current = {str(path.relative_to(ROOT)) for path in (ROOT/'tutorials').rglob('*.py') if path.name!='__init__.py'}
        expected = [row['file'] for row in rows]
        missing, failed, nominal, changed = [], [], [], []
        passed = 0
        for index, row in enumerate(rows):
            name = row['file']
            path = work / f'result-{index:03d}.json'
            if not path.is_file():
                missing.append(name)
                continue
            observed = json.loads(path.read_bytes())
            if (name not in current or checksum(ROOT/name) != row['source_sha256'] or
                    any(observed.get(key) != row[key] for key in ('file', 'args', 'source_sha256', 'nominal_only'))):
                changed.append(name)
            elif observed['exit_code'] != 0:
                failed.append(name)
            elif observed['nominal_only']:
                nominal.append(name)
            else:
                passed += 1
        coverage = len(expected)==len(current) and set(expected)==current
        report = {'total':len(current), 'observed':len(rows)-len(missing), 'passed':passed, 'failed':failed,
                  'missing':missing, 'nominal_only':nominal, 'changed':changed, 'current_source_coverage':coverage,
                  'status':'PASS' if coverage and passed==len(current) else 'INCOMPLETE'}
        (work / 'summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps(report, ensure_ascii=False))
        raise SystemExit(0 if report['status'] == 'PASS' else 1)
    row = specification['tutorials'][args.index]
    receipt = work / f'result-{args.index:03d}.json'
    if receipt.exists():
        raise SystemExit('Refusing to replace an executed tutorial receipt')
    assert checksum(ROOT / row['file']) == row['source_sha256'], 'Tutorial source changed after planning'
    environment = {key: value for key, value in os.environ.items() if key != 'PYTHONPATH'}
    cwd = ROOT
    if specification.get('private_runtime'):
        cwd = work
        environment['MISSION_PLANNER_DATA'] = str(work / specification.get('runtime_directory', 'runtime-data'))
        environment.setdefault('MISSION_PLANNER_SOAP_ROOT', str(ROOT / 'external/spacecraft/soap_runtime'))
    python = specification['python']
    location = subprocess.check_output([python, '-I', '-c',
        ('import planner, sys; from pathlib import Path; '
        'assert Path(planner.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()); '
        'print(planner.__file__)')], env=environment, text=True).strip()
    inputs = {}
    for name in sorted(input_files(row)):
        path = Path(name)
        inputs[name] = {'sha256': checksum(path), 'size_bytes': path.stat().st_size}
        if name in specification.get('input_hashes', {}) and inputs[name]['sha256'] != specification['input_hashes'][name]:
            raise ValueError(f'Tutorial input changed after planning: {path.name}')
    if row['file'] == GEOMETRY:
        producer = next(i for i, other in enumerate(specification['tutorials']) if other['file'] == IMAGE)
        derived = json.loads((work / f'result-{producer:03d}.json').read_text())['geometry_input']
        if inputs[derived['file']]['sha256'] != derived['sha256']:
            raise ValueError('Geometry input differs from the execution published by the imaging tutorial')
    started = time.monotonic()
    result = subprocess.run([python, '-I', str(ROOT / row['file']), *row['args']], cwd=cwd, env=environment, check=False)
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
