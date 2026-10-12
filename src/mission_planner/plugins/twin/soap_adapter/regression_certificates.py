"""L3 spacecraft/svlbi: серверная приёмка SOAP reference и console/adapter.

Это проверки конкретной сборки, не оценка точности физической модели.
Модуль ничего не запускает при импорте. Реальная динамика вызывается только
из стадии сертификации сборки; локальные тесты используют заданные строки.
"""

from contextlib import closing
from copy import deepcopy
import hashlib
from importlib.resources import files
from itertools import zip_longest
import json
from pathlib import Path
import subprocess

from mission_planner.app.provenance import content_hash
from mission_planner.plugins.twin.soap_adapter.issues import parse_soap_issues
from mission_planner.plugins.twin.soap_adapter.output_info import parse_output_info
from mission_planner.plugins.twin.soap_adapter.outputs import inspect_artifacts, iter_table_rows
from mission_planner.plugins.twin.soap_adapter.payload import load_payload, prepare_payload
from mission_planner.plugins.twin.soap_adapter.provenance import external_data_manifest


def reference_from_checkout(source, release):
    """Сверить test.json с Git blob exact commit до применения локальных patches."""
    source = Path(source)
    blob = subprocess.run(['git', 'show', release.commit + ':test.json'], cwd=source,
                          capture_output=True, check=True, timeout=10).stdout
    digest = hashlib.sha256(blob).hexdigest()
    if content_hash(source / 'test.json') != digest:
        raise ValueError('SOAP_REFERENCE_CHANGED: test.json отличается от Git commit')
    reference = {'commit': release.commit, 'release': release.tag, 'path': 'test.json',
                 'sha256': digest, 'size_bytes': len(blob)}
    lock = json.loads(files('mission_planner').joinpath('data/sources.lock.json').read_text())
    soap = lock['repositories']['soap']
    expected = soap.get('reference_inputs', {}).get('test.json', {})
    if soap['commit'] == release.commit:
        if any(reference[key] != expected.get(key) for key in ('sha256', 'size_bytes')):
            raise ValueError('SOAP_REFERENCE_CHANGED: test.json отличается от source lock')
        if 'expected_validation' in expected:
            reference['expected_validation'] = expected['expected_validation']
    return reference


def compare_table_files(left, right):
    """Сравнить все отсчёты при atol=rtol=0, память O(числа столбцов).

Одна сборка/одни inputs должны дать одинаковые опубликованные числа. Это
строгая проверка воспроизводимости, а не произвольно выбранный физический
допуск. Сетка UTC и имена/порядок колонок также должны совпасть.
"""
    rows = 0
    columns = None
    with closing(iter_table_rows(left)) as first, closing(iter_table_rows(right)) as second:
        for rows, pair in enumerate(zip_longest(first, second), 1):
            a, b = pair
            if a is None or b is None:
                raise ValueError(f'SOAP_REGRESSION_ROWS: {Path(left).name}, row {rows}')
            columns, stamp, values = a
            if columns != b[0]:
                raise ValueError(f'SOAP_REGRESSION_COLUMNS: {Path(left).name}, row {rows}')
            if stamp != b[1]:
                raise ValueError(f'SOAP_REGRESSION_TIME: {Path(left).name}, row {rows}')
            for name, value, other in zip(columns[1:], values, b[2], strict=True):
                if value != other:
                    raise ValueError(f'SOAP_REGRESSION_VALUE: {Path(left).name}, row {rows}, '
                                     f'{name}: {value!r} != {other!r}')
    return {'rows': rows, 'columns': columns, 'absolute_tolerance': 0,
            'relative_tolerance': 0, 'timestamps': 'exact_utc'}


def _write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + '\n')


def _physical_input(payload):
    result = deepcopy(payload)
    result['filenames']['output'] = '<isolated run directory>'
    return result


class _StagedLifecycle:
    """Read-only доступ к ещё не активированной сборке для публичного adapter."""

    def __init__(self, executable, reference):
        self.executable = Path(executable).resolve()
        self.state = {'state': 'STAGED_CERTIFICATION', 'active': {
            'commit': reference['commit'], 'release': reference['release'], 'certified': False}}

    def status(self):
        return deepcopy(self.state)

    def ensure_ready(self, *, check_updates=False):
        if check_updates:
            raise RuntimeError('Сертификация не обновляет сборку')
        return self.status()


def _console_run(executable, payload, directory, *, timeout_seconds):
    """Независимый console entry: без SoapRunner и мониторинга adapter outputs."""
    from mission_planner.ports.runtime_budget import consume_simulator_call
    from mission_planner.plugins.twin.soap_adapter.runner import SoapRunner

    input_path = directory / 'input.json'
    _write(input_path, payload)
    consume_simulator_call()
    with (directory / 'stdout.txt').open('wb') as stdout, (directory / 'stderr.txt').open('wb') as stderr:
        process = subprocess.Popen([str(Path(executable).resolve()), input_path.name], cwd=directory,
                                   stdin=subprocess.PIPE, stdout=stdout, stderr=stderr,
                                   shell=False, start_new_session=True)
        try:
            process.communicate((input_path.name + '\n').encode(), timeout=timeout_seconds)
        finally:
            if process.poll() is None:
                # Общая только очистка process group, не путь запуска/приёмки.
                SoapRunner._terminate(process)
            process.wait()
    issues = parse_soap_issues((directory / 'stdout.txt').read_text(errors='replace'),
                              (directory / 'stderr.txt').read_text(errors='replace'),
                              exit_code=process.returncode)
    report = inspect_artifacts(directory, payload)
    if any(issue.severity == 'error' for issue in issues) or not report.complete:
        raise ValueError(f'SOAP_CONSOLE_FAILED: {issues + report.issues}')
    return {'command': [str(Path(executable).resolve()), input_path.name],
            'exit_code': process.returncode}


def certify_regressions(executable, source, files_dir, directory, reference, fixtures):
    """Reference validate и три независимых запуска каждой короткой fixture.

fixtures: имена → исходные JSON файлы уже пройденных native certificates.
Сохраняются inputs, outputs и отчёт; ошибка запрещает активацию кандидата.
"""
    from mission_planner.plugins.twin.soap_adapter.simulator import SoapSimulator

    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=False)
    report = {'schema': 'soap-regression-certification-1.0', 'status': 'running',
              'reference': reference, 'cases': {}, 'comparison': 'same_build_exact_numeric_output'}
    try:
        if not fixtures:
            raise ValueError('SOAP_REGRESSION_FIXTURES: требуется хотя бы одна certified fixture')
        if reference['path'] != 'test.json':
            raise ValueError('SOAP_REFERENCE_CHANGED: требуется upstream test.json')
        original = Path(source) / reference['path']
        if (original.stat().st_size != reference['size_bytes'] or
                content_hash(original) != reference['sha256']):
            raise ValueError('SOAP_REFERENCE_CHANGED: staged test.json отличается от exact commit')
        binary_hash = content_hash(executable)
        report['executable_sha256'] = binary_hash
        simulator = SoapSimulator(root=directory / 'adapter', auto_update=False,
                                  lifecycle=_StagedLifecycle(executable, reference))
        payload, source_dir = load_payload(original)
        prepared, _ = prepare_payload(payload, source_dir=source_dir, run_dir=directory,
                                      files_dir=files_dir)
        reference_result = simulator.validate(prepared, native=True)
        report['reference_validation'] = reference_result.to_dict()
        report['reference_archive_path'] = reference_result.run_directory.relative_to(directory).as_posix()
        report['reference_requirement_met'] = reference_result.ok
        expected = reference.get('expected_validation', {'status': 'SUCCESS', 'errors': []})
        actual_errors = [{'code': issue.code, 'message': issue.message}
                         for issue in reference_result.issues if issue.severity == 'error']
        # Явный отрицательный контроль только exact upstream fixture из lock.
        # Он не превращается в успешную native validation и не правит физику.
        if (reference_result.status.value != expected['status'] or
                actual_errors != expected['errors']):
            raise ValueError(f'SOAP_REFERENCE_INVALID: {reference_result.issues}')
        for name, fixture in fixtures.items():
            case_dir = directory / name
            case_dir.mkdir()
            case = report['cases'][name] = {'fixture_sha256': content_hash(fixture)}
            payload, source_dir = load_payload(fixture)
            prepared, _ = prepare_payload(payload, source_dir=source_dir, run_dir=case_dir,
                                          files_dir=files_dir)
            case['physical_input'] = _physical_input(prepared)
            before = external_data_manifest(prepared)
            if any(value['sha256'] is None for value in before.values()):
                raise ValueError('SOAP_REGRESSION_INPUT_MISSING: внешние inputs недоступны')
            case['external_data'] = before
            first = simulator.run(prepared, timeout_seconds=120)
            case['adapter'] = first.to_dict()
            if not first.ok:
                raise ValueError(f'SOAP_ADAPTER_FAILED: {first.issues}')
            second = simulator.rerun(first.run_id)
            case['repeat'] = second.to_dict()
            if not second.ok:
                raise ValueError(f'SOAP_REPEAT_FAILED: {second.issues}')
            console_dir = case_dir / 'console'
            console_dir.mkdir()
            console, _ = prepare_payload(prepared, source_dir=source_dir, run_dir=console_dir,
                                        files_dir=files_dir)
            case['console'] = _console_run(executable, console, console_dir, timeout_seconds=120)
            case['archive_paths'] = {
                label: path.relative_to(directory).as_posix() for label, path in (
                    ('adapter', first.run_directory), ('repeat', second.run_directory), ('console', console_dir))}
            # Сравниваются реально переданные native JSON; игнорируются только
            # три output path, необходимые для изоляции файлов процессов.
            for result in (first, second):
                actual = json.loads(Path(result.artifacts['input']).read_text())
                if _physical_input(actual) != case['physical_input']:
                    raise ValueError('SOAP_REGRESSION_PAYLOAD: adapter изменил физические inputs')
            actual_console = json.loads((console_dir / 'input.json').read_text())
            if (_physical_input(actual_console) != case['physical_input'] or
                    content_hash(executable) != binary_hash or external_data_manifest(prepared) != before):
                raise ValueError('SOAP_REGRESSION_INPUT_CHANGED: сборка или inputs изменились')
            for label, other in (('repeatability', second.run_directory), ('console_vs_adapter', console_dir)):
                comparisons = {}
                for filename in ('ephemeris.txt', 'telemetry.txt'):
                    comparisons[filename] = compare_table_files(first.run_directory / filename, other / filename)
                a = parse_output_info(first.run_directory / 'output_info.txt')
                b = parse_output_info(other / 'output_info.txt')
                if a != b:
                    raise ValueError(f'SOAP_REGRESSION_ACTIONS: {name}, {label}')
                comparisons['output_info.txt'] = {'rows': len(a['records']), 'comparison': 'exact_parsed_fields'}
                case[label] = comparisons
            case['artifacts_sha256'] = {
                label: {filename: content_hash(directory / path / filename) for filename in (
                    'input.json', 'ephemeris.txt', 'telemetry.txt', 'output_info.txt')}
                for label, path in case['archive_paths'].items()}
        if content_hash(executable) != binary_hash:
            raise ValueError('SOAP_REGRESSION_INPUT_CHANGED: executable изменился')
        report['status'] = 'passed' if reference_result.ok else 'reference_rejected_as_expected'
    except Exception as exc:
        report.update(status='failed', error=f'{type(exc).__name__}: {exc}')
        raise
    finally:
        _write(directory / 'report.json', report)
    return report
