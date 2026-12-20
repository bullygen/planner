"""Recover interrupted tutorial chains without changing the model or the guard."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.planner import check_tutorials as runner


def lesson(file, *args):
    return {'file': file, 'args': list(args), **runner.source_record(runner.ROOT / file),
            'nominal_only': False}


@pytest.fixture
def chain(tmp_path):
    rows = [lesson(runner.GRAPH), lesson('tutorials/scenarios/S07/main.py')]
    (tmp_path / 'plan.json').write_text(json.dumps({'python': sys.executable, 'tutorials': rows}))
    return rows


def test_s07_has_its_own_inputs_without_an_s06_run(tmp_path, chain):
    assert runner.ready(tmp_path, chain, chain[1])


@pytest.mark.parametrize('cause,progress,expected', [
    ('timeout', 'once', [0, 0, 1]),
    ('timeout', 'none', [0, 1]),
    ('timeout', 'always', [0, 0, 0, 1]),
    ('exit-code', 'once', [0, 1]),
])
def test_guarded_recovery(tmp_path, chain, monkeypatch, cause, progress, expected):
    monkeypatch.setenv('MISSION_PLANNER_SOAP_ROOT', str(tmp_path / 'selected-soap'))
    calls = []

    def launch(cmd, **kwargs):
        assert Path(cmd[1]).name == 'local_check.py' and cmd[2:4] == ['--tutorial', '--']
        assert 'MISSION_PLANNER_SOAP_ROOT=' + str(tmp_path / 'selected-soap') in cmd
        index = int(cmd[-1])
        calls.append(index)
        if index == 0 and (len(calls) == 1 or progress == 'always'):
            if progress != 'none':
                points = tmp_path / 'S06/projects/graph-schedule/runs/calculation/teacher-checkpoints'
                points.mkdir(parents=True, exist_ok=True)
                (points / f'point-{len(calls)}.json').write_text('{}')
            return subprocess.CompletedProcess(cmd, 1, '', f'Finished with result: {cause}\n')
        receipt = tmp_path / f'result-{index:03d}.json'
        receipt.write_text(json.dumps(dict(chain[index], exit_code=0)))
        return subprocess.CompletedProcess(cmd, 0, '', '')

    monkeypatch.setattr(subprocess, 'run', launch)
    monkeypatch.setattr(sys, 'argv', ['check_tutorials.py', 'batch', '--directory', str(tmp_path)])
    with pytest.raises(SystemExit) as result:
        runner.main()
    assert calls == expected
    assert result.value.code == (expected != [0, 0, 1])


@pytest.mark.parametrize('code,attempts', [('0044_ALMA_UNAVAILABLE', 2), ('ALMA_QUERY_INVALID', 1)])
def test_retry_only_unavailable_alma(tmp_path, monkeypatch, code, attempts):
    row = lesson('tutorials/astrometry/01_alma_flux_snapshot.py', '--source', 'J1924-2914')
    (tmp_path / 'plan.json').write_text(json.dumps({'python': sys.executable, 'tutorials': [row]}))
    receipt = tmp_path / 'result-000.json'
    calls = []

    def launch(cmd, **kwargs):
        assert not receipt.exists()
        calls.append(cmd)
        rc = int(len(calls) == 1)
        receipt.write_text(json.dumps(dict(row, exit_code=rc)))
        return subprocess.CompletedProcess(cmd, rc, '', f'HandlerError: {code}: unavailable\n' if rc else '')

    monkeypatch.setattr(subprocess, 'run', launch)
    monkeypatch.setattr(sys, 'argv', ['check_tutorials.py', 'batch', '--directory', str(tmp_path), '--index', '0'])
    with pytest.raises(SystemExit) as result:
        runner.main()
    assert calls == [calls[0]] * attempts
    assert result.value.code == json.loads(receipt.read_text())['exit_code'] == (attempts == 1)
    if attempts == 2:
        assert json.loads((tmp_path / 'attempts/result-000.json').read_text())['exit_code'] == 1


@pytest.fixture
def standalone_project(tmp_path, monkeypatch):
    root = tmp_path / 'checkout'
    project = root / 'tutorials/scenarios/S08'
    project.mkdir(parents=True)
    (project / 'main.py').write_text("def run_experiment(planner, project): pass")
    for name in ('world.py', 'variants.py'):
        (project / name).write_text('pass')
    monkeypatch.setattr(runner, 'ROOT', root)
    row = lesson('tutorials/scenarios/S08/main.py')
    (tmp_path / 'plan.json').write_text(json.dumps({'python': sys.executable, 'tutorials': [row]}))
    return project, row


def test_project_runs_outside_checkout_without_the_analysis_script(tmp_path, monkeypatch, standalone_project):
    project, row = standalone_project

    def launch(cmd, cwd, env, **kwargs):
        assert cmd[1] == '-I' and 'PYTHONPATH' not in env
        path = Path(cmd[2])
        assert path.name == 'main.py' and not path.is_relative_to(runner.ROOT)
        assert not Path(cwd).is_relative_to(runner.ROOT)
        assert {p.name: runner.checksum(p) for p in path.parent.iterdir()} == {
            name: row['project_files'][name] for name in ('main.py', 'world.py')}
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(sys, 'argv', ['check_tutorials.py', 'run', '--directory', str(tmp_path), '--index', '0'])
    monkeypatch.setattr(subprocess, 'check_output', lambda *a, **kw: 'planner')
    monkeypatch.setattr(subprocess, 'run', launch)
    with pytest.raises(SystemExit) as result:
        runner.main()
    assert result.value.code == 0
    assert runner.success(tmp_path, 0, row)
    (project / 'world.py').write_text('value = 3')
    assert not runner.success(tmp_path, 0, row)


@pytest.mark.parametrize('modified', ['world.py', 'main.py', 'variants.py', 'added.py', 'added.json'])
def test_report_rejects_stale_snapshot_files(tmp_path, monkeypatch, standalone_project, modified):
    project, row = standalone_project
    (tmp_path / 'result-000.json').write_text(json.dumps(dict(row, exit_code=0)))
    (project / modified).write_text('{}\n')
    monkeypatch.setattr(sys, 'argv', ['check_tutorials.py', 'report', '--directory', str(tmp_path)])
    with pytest.raises(SystemExit) as result:
        runner.main()
    assert result.value.code == 1
    assert json.loads((tmp_path / 'summary.json').read_text())['changed'] == [row['file']]


def test_reject_stale_external_input_before_running_consumer(tmp_path, standalone_project):
    _, row = standalone_project
    ephemeris = tmp_path / 'ephemeris'
    ephemeris.write_bytes(b'original')
    row['ephemeris'] = str(ephemeris)
    inputs = {str(ephemeris): {'sha256': runner.checksum(ephemeris), 'size_bytes': ephemeris.stat().st_size}}
    (tmp_path / 'result-000.json').write_text(json.dumps(dict(row, exit_code=0, inputs=inputs)))
    assert runner.success(tmp_path, 0, row)
    ephemeris.write_bytes(b'modified')
    assert not runner.success(tmp_path, 0, row)


def test_geometry_waits_for_current_image_project(tmp_path):
    image = lesson(runner.IMAGE)
    consumer = lesson(runner.GEOMETRY)
    rows = [image, consumer]
    assert not runner.ready(tmp_path, rows, consumer)
    (tmp_path / 'result-000.json').write_text(json.dumps(dict(image, exit_code=0)))
    assert runner.ready(tmp_path, rows, consumer)
    saved = tmp_path / 'S01/projects/svlbi-image'
    saved.mkdir(parents=True)
    file = saved / 'project.json'
    file.write_text('saved')
    consumer = lesson(runner.GEOMETRY, '--project', str(saved))
    receipt = dict(consumer, exit_code=0, inputs={str(file): {'sha256': runner.checksum(file)}})
    (tmp_path / 'result-001.json').write_text(json.dumps(receipt))
    assert runner.success(tmp_path, 1, consumer)
    file.write_text('replaced')
    assert not runner.success(tmp_path, 1, consumer)
