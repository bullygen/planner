"""Execute each open tutorial with explicit inputs against the installed wheel.

Preparation may reuse a command list, but never inherits its previous statuses,
times or outputs. Each run produces new evidence under the chosen directory.
Batch invokes local_check.py --tutorial separately for each attempt.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.checks.tutorials import entries, project_entry, project_files, project_issues

IMAGE = 'tutorials/scenarios/S01/main.py'
GEOMETRY = 'tutorials/workflows/08_svlbi_geometry.py'
GRAPH = 'tutorials/scenarios/S06/main.py'
DECISION = 'tutorials/scenarios/S07/main.py'
ALMA = 'tutorials/astrometry/01_alma_flux_snapshot.py'
INPUT_FLAGS = {'--ephemeris', '--eop', '--catalogue-file', '--orbit', '--benchmark-config',
               '--project-bundle', '--icrf3', '--intent', '--dataset'}
COMMANDS = Path(__file__).with_name('tutorial_commands.json')


def checksum(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def project_hashes(folder):
    return {str(name): checksum(folder / name) for name in project_files(folder)}


def source_record(source):
    record = {'source_sha256': checksum(source)}
    if project_entry(source.relative_to(ROOT / 'tutorials')):
        record['project_files'] = project_hashes(source.parent)
    return record


def source_unchanged(row):
    try:
        record = source_record(ROOT / row['file'])
    except (OSError, ValueError):
        return False
    return all(row.get(key) == value for key, value in record.items())


def execute(python, row, work, cwd, environment):
    source = ROOT / row['file']
    if 'project_files' not in row:
        return subprocess.run([python, '-I', str(source), *row['args']], cwd=cwd, env=environment, check=False)
    with tempfile.TemporaryDirectory(prefix='tutorial-', dir=work) as directory:
        copy = Path(directory) / source.parent.name
        shutil.copytree(source.parent, copy, ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '*.pyo'))
        if project_hashes(copy) != row['project_files']:
            raise ValueError(f'Tutorial copy differs from plan: {copy.name}')
        return subprocess.run([python, '-I', str(copy / source.name), *row['args']],
                              cwd=work, env=environment, check=False)


def input_files(row, work):
    flags = INPUT_FLAGS | {'--execution'} if row['file'] == GEOMETRY else INPUT_FLAGS
    options = row['args']
    directory = work if 'project_files' in row else ROOT
    return {str((directory / value).resolve()) for flag, value in zip(options, options[1:]) if flag in flags}


def learning_project(row, cwd):
    """Project produced by S06 or explicitly requested as input by S07."""
    opts = row['args']
    if row['file'] == GRAPH:
        root, name, default = '--data-root', '--project', 'graph-schedule'
    elif row['file'] == DECISION and '--source-root' in opts:
        root, name, default = '--source-root', '--source-project', 's06-graph-transformer'
    else:
        return None
    project = opts[opts.index(name) + 1] if name in opts else default
    return (cwd / opts[opts.index(root) + 1] / 'projects' / project).resolve()


def matches_plan(work, row, observed):
    if any(observed.get(key) != value for key, value in row.items()) or not source_unchanged(row):
        return False
    inputs = observed.get('inputs', {})
    try:
        return all(name in inputs and checksum(Path(name)) == inputs[name]['sha256']
                   for name in input_files(row, work))
    except OSError:
        return False


def success(work, index, row):
    receipt = work / f'result-{index:03d}.json'
    if not receipt.is_file():
        return False
    result = json.loads(receipt.read_bytes())
    return result['exit_code'] == 0 and not row['nominal_only'] and matches_plan(work, row, result)


def ready(work, rows, row, cwd):
    if row['file'] == GEOMETRY:
        return any(success(work, i, producer) for i, producer in enumerate(rows) if producer['file'] == IMAGE)
    if row['file'] != DECISION:
        return True
    source = learning_project(row, cwd)
    return all(success(work, i, producer) for i, producer in enumerate(rows)
               if producer['file'] == GRAPH and learning_project(producer, cwd) == source)


def dependency_error(row):
    required = 'S06' if row['file'] == DECISION else IMAGE
    return f"{row['file']}: требуется успешный результат {required}"


def checkpoints(project):
    # S06 writes immutable files for individual evaluations and weight snapshots.
    return {p for p in (project / 'runs').glob('*/*/*') if p.suffix in {'.json', '.pt'} and p.is_file()}


def batch(specification, work, indices):
    rows = specification['tutorials']
    cwd = work if specification.get('private_runtime') or any('project_files' in row for row in rows) else ROOT
    failed = False
    for index in sorted(set(indices or range(len(rows)))):
        row = rows[index]
        receipt = work / f'result-{index:03d}.json'
        if receipt.exists():
            failed |= not success(work, index, row)
            continue
        if not ready(work, rows, row, cwd):
            print(dependency_error(row), file=sys.stderr)
            failed = True
            continue
        command = [sys.executable, ROOT / 'scripts/local_check.py', '--tutorial', '--',
                   specification['python'], '-I', Path(__file__).resolve(), 'run',
                   '--directory', work, '--index', str(index)]
        for attempt in range(3):
            if row['file'] == GRAPH:
                project = learning_project(row, cwd)
                before = checkpoints(project)
            result = subprocess.run(command, cwd=ROOT, stderr=subprocess.PIPE, text=True)
            print(result.stderr, file=sys.stderr, end='')
            if result.returncode == 0:
                failed |= not success(work, index, row)
                break
            if (row['file'] == GRAPH and attempt < 2 and not receipt.exists()
                    and 'Finished with result: timeout' in result.stderr.splitlines()
                    and checkpoints(project) - before):
                print('Продолжаю S06 с сохранённой точки', file=sys.stderr)
                continue
            if (row['file'] == ALMA and attempt == 0 and receipt.is_file()
                    and re.search(r'\b0044_ALMA_UNAVAILABLE\b', result.stderr)):
                archive = work / 'attempts' / receipt.name
                archive.parent.mkdir(exist_ok=True)
                if not archive.exists() and json.loads(receipt.read_bytes())['exit_code'] != 0:
                    receipt.rename(archive)
                    print('Повторяю запрос ALMA', file=sys.stderr)
                    continue
            failed = True
            break
    return int(failed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('prepare', 'run', 'batch', 'report'))
    parser.add_argument('--directory', type=Path, required=True)
    parser.add_argument('--commands', type=Path, default=COMMANDS)
    parser.add_argument('--replace-root')
    parser.add_argument('--model-inputs', type=Path, default=ROOT / 'build/aps/projects/model-inputs/models')
    parser.add_argument('--icrf3', type=Path, help='Local IERS ICRF3 S/X catalogue')
    parser.add_argument('--eop', type=Path, help='IERS C04 table matching the installed ARIADNA catalogues')
    parser.add_argument('--python', type=Path)
    parser.add_argument('--index', type=int, action='append')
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
        problems = project_issues(ROOT)
        if problems:
            parser.error('\n'.join(problems))
        rows = []
        for item in commands:
            source = ROOT / item['file']
            assert source.is_relative_to(ROOT / 'tutorials') and source.is_file()
            options = list(item['args'])
            for token, path in paths.items():
                options = [value.replace(token, path) for value in options]
            if item['file'] == GEOMETRY:
                options[options.index('--execution') + 1] = str(work / 'inputs/svlbi-execution.json')
            rows.append({'file': item['file'], 'args': options, **source_record(source),
                         'nominal_only': '--nominal' in options})
        # Geometry consumes a newly generated execution; no old numerical result
        # from an earlier verification run is accepted as this run's input.
        image_row, = [row for row in rows if row['file'] == IMAGE]
        rows.remove(image_row)
        rows.insert(next(index for index, row in enumerate(rows) if row['file'] == GEOMETRY), image_row)
        actual = {str(path.relative_to(ROOT)) for path in entries(ROOT)}
        assert {row['file'] for row in rows} == actual and len(rows) == len(actual)
        work.mkdir(parents=True, exist_ok=True)
        fixed_inputs = {}
        runtime = None
        if standard:
            for row in rows:
                if row['file'] != GEOMETRY:
                    for name in sorted(input_files(row, work)):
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
        current = {str(path.relative_to(ROOT)) for path in entries(ROOT)}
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
            if name not in current or not matches_plan(work, row, observed):
                changed.append(name)
            elif observed['exit_code'] != 0:
                failed.append(name)
            elif observed['nominal_only']:
                nominal.append(name)
            else:
                passed += 1
        coverage = len(expected) == len(current) and set(expected) == current and not project_issues(ROOT)
        report = {'total':len(current), 'observed':len(rows)-len(missing), 'passed':passed, 'failed':failed,
                  'missing':missing, 'nominal_only':nominal, 'changed':changed, 'current_source_coverage':coverage,
                  'status':'PASS' if coverage and passed==len(current) else 'INCOMPLETE'}
        (work / 'summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps(report, ensure_ascii=False))
        raise SystemExit(0 if report['status'] == 'PASS' else 1)
    rows = specification['tutorials']
    if any(not 0 <= i < len(rows) for i in args.index or []):
        parser.error('Invalid tutorial index')
    if args.mode == 'batch':
        raise SystemExit(batch(specification, work, args.index))
    if not args.index or len(args.index) != 1:
        parser.error('run requires exactly one --index')
    index, = args.index
    row = rows[index]
    receipt = work / f'result-{index:03d}.json'
    if receipt.exists():
        raise SystemExit('Refusing to replace an executed tutorial receipt')
    if not source_unchanged(row):
        raise SystemExit('Tutorial source changed after planning')
    environment = {key: value for key, value in os.environ.items() if key != 'PYTHONPATH'}
    cwd = work if 'project_files' in row else ROOT
    if specification.get('private_runtime'):
        cwd = work
        environment['MISSION_PLANNER_DATA'] = str(work / specification.get('runtime_directory', 'runtime-data'))
        environment.setdefault('MISSION_PLANNER_SOAP_ROOT', str(ROOT / 'external/spacecraft/soap_runtime'))
    if not ready(work, rows, row, cwd):
        raise SystemExit(dependency_error(row))
    python = specification['python']
    location = subprocess.check_output([python, '-I', '-c',
        ('import planner, sys; from pathlib import Path; '
        'assert Path(planner.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()); '
        'print(planner.__file__)')], env=environment, text=True).strip()
    inputs = {}
    for name in sorted(input_files(row, work)):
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
    result = execute(python, row, work, cwd, environment)
    completed = {**row, 'python': python, 'package': location, 'inputs': inputs,
                 'exit_code': result.returncode, 'seconds': time.monotonic() - started,
                 'scientific_acceptance': False}
    if result.returncode == 0 and row['file'] == IMAGE:
        output = (cwd / row['args'][row['args'].index('--output') + 1]).with_suffix('.result.json')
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
