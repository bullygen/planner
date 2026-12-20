"""Контракт серверной приёмки: только 1–3 заданные строки, без динамики SOAP."""

from copy import deepcopy
import hashlib
from importlib.resources import files
import json
import math
from pathlib import Path
from types import SimpleNamespace

import pytest

from soap_adapter import regression_certificates as certificates
from soap_adapter.payload import DEFAULT_INPUT_FILES, validate_payload
from tests.planner.spacecraft.soap.test_outputs_and_runner import write_table
from tests.planner.spacecraft.soap.test_simulator_history import FAKE_SOAP


UPSTREAM = Path(__file__).parent / 'fixtures/upstream-test.json'


def reference():
    lock = json.loads(files('planner').joinpath('sources.lock.json').read_text())
    soap = lock['repositories']['soap']
    return {'commit': soap['commit'], 'release': soap['tag'], 'path': 'test.json',
            **soap['reference_inputs']['test.json']}


def setup_case(tmp_path, program=FAKE_SOAP, *, pinned=False):
    executable = tmp_path / 'fake-soap'
    executable.write_text(program)
    executable.chmod(0o755)
    source = tmp_path / 'source'
    source.mkdir()
    assets = tmp_path / 'Files'
    assets.mkdir()
    for name in DEFAULT_INPUT_FILES.values():
        (assets / name).write_text('opaque fixture; not a physical input')
    payload = json.loads(files('soap_adapter').joinpath('examples/spectrr_short.json').read_text())
    payload['simulation']['interval'] = 3.
    fixture = tmp_path / 'physical.json'
    fixture.write_text(json.dumps(payload))
    data = UPSTREAM.read_bytes() if pinned else fixture.read_bytes()
    (source / 'test.json').write_bytes(data)
    manifest = reference() if pinned else {
        'commit': 'literal-test-fixture', 'release': 'test', 'path': 'test.json',
        'sha256': hashlib.sha256(data).hexdigest(), 'size_bytes': len(data)}
    return executable, source, assets, tmp_path / 'certificate', manifest, {'short': fixture}


def table(path, values=('1', '2'), times=('2026-01-01T00:00:00', '2026-01-01T00:00:01'), column='value'):
    write_table(path, ('timestamp', column), [f'{time} {value}' for time, value in zip(times, values)], '#End of header')


def test_pinned_upstream_bytes_and_exact_known_validation_errors():
    data = UPSTREAM.read_bytes()
    expected = reference()
    assert len(data) == expected['size_bytes']
    assert hashlib.sha256(data).hexdigest() == expected['sha256']
    errors = [{'code': issue.code, 'message': issue.message}
              for issue in validate_payload(json.loads(data)) if issue.severity == 'error']
    assert errors == expected['expected_validation']['errors']
    assert len(errors) == 9  # 1 группа маховиков + 8 двигателей, не native запуск


@pytest.mark.parametrize('changed', [False, True])
def test_reference_comes_from_exact_git_blob_not_working_copy(tmp_path, monkeypatch, changed):
    original = UPSTREAM.read_bytes()
    (tmp_path / 'test.json').write_bytes(original + (b' ' if changed else b''))
    calls = []
    def git(arguments, **kwargs):
        calls.append((arguments, kwargs))
        return SimpleNamespace(stdout=original)
    monkeypatch.setattr(certificates.subprocess, 'run', git)
    release = SimpleNamespace(commit=reference()['commit'], tag=reference()['release'])
    if changed:
        with pytest.raises(ValueError, match='SOAP_REFERENCE_CHANGED'):
            certificates.reference_from_checkout(tmp_path, release)
    else:
        assert certificates.reference_from_checkout(tmp_path, release) == reference()
    assert calls[0][0] == ['git', 'show', release.commit + ':test.json']
    assert calls[0][1]['cwd'] == tmp_path


def test_numeric_comparison_is_streaming_and_normalizes_text_only(tmp_path, monkeypatch):
    from tests.planner.spacecraft.soap.test_soap_table_streaming import streaming_only
    a, b = tmp_path / 'a.txt', tmp_path / 'b.txt'
    table(a)
    table(b, values=('1.000e0', '2.0'), times=('2026-1-1T0:0:0', '2026-01-01T03:00:01+03:00'))
    opened = streaming_only(monkeypatch, [a, b])
    result = certificates.compare_table_files(a, b)
    assert result['rows'] == 2 and result['absolute_tolerance'] == result['relative_tolerance'] == 0
    assert len(opened) == 2 and all(item.stream.closed for item in opened)


@pytest.mark.parametrize('values,times,column,error', [
    (('1', '2.0000000001'), None, 'value', 'SOAP_REGRESSION_VALUE'),
    (('1',), None, 'value', 'SOAP_REGRESSION_ROWS'),
    (('1', '2'), None, 'other', 'SOAP_REGRESSION_COLUMNS'),
    (('1', '2'), ('2026-01-01T00:00:00', '2026-01-01T00:00:02'), 'value', 'SOAP_REGRESSION_TIME'),
    (('1', 'nan'), None, 'value', 'non-finite'),
    (('1', 'inf'), None, 'value', 'non-finite'),
    (('1', '2'), ('2026-01-01T00:00:00', '2026-01-01T00:00:00'), 'value', 'strictly increasing'),
])
def test_mismatch_or_invalid_late_row_is_not_accepted(tmp_path, values, times, column, error):
    a, b = tmp_path / 'a.txt', tmp_path / 'b.txt'
    table(a)
    options = {'values': values, 'column': column}
    if times:
        options['times'] = times
    table(b, **options)
    with pytest.raises(ValueError, match=error):
        certificates.compare_table_files(a, b)


def test_reference_and_repeated_requests_use_python_adapter(tmp_path, monkeypatch):
    from soap_adapter.runner import SoapRunner
    args = setup_case(tmp_path)
    calls = []
    native = SoapRunner.run
    def wrapped(self, input_path, *positional, **kwargs):
        calls.append((Path(input_path), kwargs.get('validation_only')))
        return native(self, input_path, *positional, **kwargs)
    monkeypatch.setattr(SoapRunner, 'run', wrapped)
    result = certificates.certify_regressions(*args)
    assert result['status'] == 'passed'
    # Все три обращения проходят единый adapter runner: validate + два propagate.
    assert len(calls) == 3 and calls[0][1] is True
    case = result['cases']['short']
    assert case['adapter']['run_id'] != case['repeat']['run_id']
    for name in ('repeatability',):
        assert case[name]['ephemeris.txt']['rows'] == case[name]['telemetry.txt']['rows'] == 2
        assert case[name]['output_info.txt']['rows'] == 0
    validation = result['reference_validation']
    prepared = json.loads(Path(validation['artifacts']['input']).read_text())
    original = json.loads((args[1] / 'test.json').read_bytes())
    assert prepared['simulation']['interval'] == 0 and not prepared['simulation']['input_statistics']
    original['simulation'].update(interval=0, input_statistics=False)
    original['filenames'] = deepcopy(prepared['filenames'])
    q = original['spacecraft']['quaternion']
    original['spacecraft']['quaternion'] = pytest.approx([x / math.hypot(*q) for x in q], abs=1e-15)
    assert original == prepared  # Нормализация сохраняет ориентацию; остальные входы точные.
    report = json.loads((args[3] / 'report.json').read_text())
    assert report['status'] == 'passed'
    assert not list(args[3].rglob('*.bsp'))  # большие inputs не копируются в сертификат


def test_known_invalid_upstream_does_not_claim_native_validation(tmp_path, monkeypatch):
    from soap_adapter.runner import SoapRunner
    args = setup_case(tmp_path, pinned=True)
    native = SoapRunner.run
    calls = []
    def wrapped(self, input_path, *positional, **kwargs):
        assert not kwargs.get('validation_only')
        calls.append(Path(input_path))
        return native(self, input_path, *positional, **kwargs)
    monkeypatch.setattr(SoapRunner, 'run', wrapped)
    result = certificates.certify_regressions(*args)
    assert len(calls) == 2
    assert result['status'] == 'reference_rejected_as_expected'
    assert result['reference_requirement_met'] is False
    assert result['reference_validation']['status'] == 'INPUT_INVALID'
    assert result['cases']['short']['repeatability']['telemetry.txt']['rows'] == 2


def test_unexpected_validation_outcome_stops_certificate(tmp_path):
    args = list(setup_case(tmp_path, pinned=True))
    args[4] = {key: value for key, value in args[4].items() if key != 'expected_validation'}
    with pytest.raises(ValueError, match='SOAP_REFERENCE_INVALID'):
        certificates.certify_regressions(*args)
    result = json.loads((args[3] / 'report.json').read_text())
    assert result['status'] == 'failed' and result['cases'] == {}


def test_changed_reference_fails_before_process_launch(tmp_path, monkeypatch):
    args = setup_case(tmp_path)
    (args[1] / 'test.json').write_text('{}')
    monkeypatch.setattr(certificates.subprocess, 'Popen', lambda *a, **k: pytest.fail('must not launch'))
    with pytest.raises(ValueError, match='SOAP_REFERENCE_CHANGED'):
        certificates.certify_regressions(*args)
    report = json.loads((args[3] / 'report.json').read_text())
    assert report['status'] == 'failed' and report['cases'] == {}


@pytest.mark.parametrize('damage,error', [
    ("p = Path(outputs['telemetry_path']); p.write_text(p.read_text().rsplit(' 0', 1)[0] + ' 1\\n')", 'SOAP_REGRESSION_VALUE'),
    ("Path(outputs['output_info_path']).write_text('START_TIME MODE FLAG DURATION ACTUAL_DURATION MOMENTUM FUEL\\n2026-01-01T00:00:00 stop 1 1 1 0\\n')", 'SOAP_REGRESSION_ACTIONS'),
    ("print('#1110_interval failure', file=sys.stderr)", 'SOAP_REPEAT_FAILED'),
    ("Path(payload['filenames']['input']['eop_path']).write_text('changed')", 'SOAP_REPEAT_FAILED'),
])
def test_repeat_difference_or_changed_input_is_recorded(tmp_path, damage, error):
    program = FAKE_SOAP + '\nif payload["simulation"]["interval"] > 0:\n    marker = Path.cwd().parent / "repeat-marker"\n    if marker.exists():\n        ' + damage + '\n    marker.touch()\n'
    args = setup_case(tmp_path, program)
    with pytest.raises(ValueError, match=error):
        certificates.certify_regressions(*args)
    report = json.loads((args[3] / 'report.json').read_text())
    assert report['status'] == 'failed' and error in report['error']


def test_physical_failures_are_detected_with_python_optimization():
    import subprocess
    import sys

    result = subprocess.run([sys.executable, "-I", "-B", "-O", "-c", """
from soap_adapter.native_certificates import _check_propulsion_residuals
for value, fuel in ((1e-8, (1., 1.)), (0., (1., 1.1)), (0., (1., 1.))):
    try:
        _check_propulsion_residuals(value, *fuel)
    except RuntimeError as error:
        print(str(error).split(':')[0])
    else:
        print('ok')
"""], text=True, capture_output=True, check=True)
    assert result.stdout.splitlines() == ['2269_SOAP_WHEEL_RESIDUAL', '2237_SOAP_FUEL_STEP_DEPENDENCE', 'ok']
