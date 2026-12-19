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
    rows = [
        lesson('tutorials/scenarios/S06/main.py', '--data-root', str(tmp_path), '--project', 'train'),
        lesson('tutorials/scenarios/S07/main.py', '--data-root', str(tmp_path),
               '--source-root', str(tmp_path), '--source-project', 'train'),
    ]
    (tmp_path / 'plan.json').write_text(json.dumps({'python': sys.executable, 'tutorials': rows}))
    return rows


def test_unfinished_graph_blocks_only_its_consumer(tmp_path, chain, monkeypatch):
    monkeypatch.setattr(sys, 'argv', ['check_tutorials.py', 'run', '--directory', str(tmp_path), '--index', '1'])
    monkeypatch.setattr(subprocess, 'check_output', lambda *a, **kw: 'planner')
    monkeypatch.setattr(subprocess, 'run', lambda *a, **kw: pytest.fail('S07 started before S06 published'))
    with pytest.raises(SystemExit, match='S06'):
        runner.main()
    assert not (tmp_path / 'result-001.json').exists()


@pytest.mark.parametrize('cause,progress,expected', [
    ('timeout', 'once', [0, 0, 1]),
    ('timeout', 'none', [0]),
    ('timeout', 'always', [0, 0, 0]),
    ('exit-code', 'once', [0]),
])
def test_guarded_recovery(tmp_path, chain, monkeypatch, cause, progress, expected):
    calls = []

    def launch(cmd, **kwargs):
        assert Path(cmd[1]).name == 'local_check.py' and cmd[2:4] == ['--tutorial', '--']
        index = int(cmd[-1])
        calls.append(index)
        if len(calls) == 1 or progress == 'always':
            if progress != 'none':
                points = tmp_path / 'projects/train/runs/experiment/teacher-checkpoints'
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
    assert result.value.code == (1 not in expected)


def test_standalone_decision_can_use_another_project(tmp_path, chain):
    chain[1]['args'][-1] = 'published'
    assert runner.ready(tmp_path, chain, chain[1], tmp_path)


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
    for name in ('main.py', 'world.py', 'reference_world.py', 'world_inputs.json', 'aps-project.json'):
        (project / name).write_text('{}' if name.endswith('.json') else 'pass')
    monkeypatch.setattr(runner, 'ROOT', root)
    row = lesson('tutorials/scenarios/S08/main.py')
    row['project_files'] = {p.name: runner.checksum(p) for p in project.iterdir()}
    (tmp_path / 'plan.json').write_text(json.dumps({'python': sys.executable, 'tutorials': [row]}))
    return project, row


def test_project_runs_outside_checkout_with_all_local_files(tmp_path, monkeypatch, standalone_project):
    project, row = standalone_project

    def launch(cmd, cwd, env, **kwargs):
        assert cmd[1] == '-I' and 'PYTHONPATH' not in env
        path = Path(cmd[2])
        assert path.name == 'main.py' and not path.is_relative_to(runner.ROOT)
        assert not Path(cwd).is_relative_to(runner.ROOT)
        assert {p.name: runner.checksum(p) for p in path.parent.iterdir()} == row['project_files']
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(sys, 'argv', ['check_tutorials.py', 'run', '--directory', str(tmp_path), '--index', '0'])
    monkeypatch.setattr(subprocess, 'check_output', lambda *a, **kw: 'planner')
    monkeypatch.setattr(subprocess, 'run', launch)
    with pytest.raises(SystemExit) as result:
        runner.main()
    assert result.value.code == 0
    assert runner.success(tmp_path, 0, row)
    (project / 'world_inputs.json').write_text('{"value":3}')
    assert not runner.success(tmp_path, 0, row)


@pytest.mark.parametrize('modified', ['world.py', 'reference_world.py', 'world_inputs.json',
                                      'aps-project.json', 'added.json'])
def test_report_rejects_stale_scenario_files(tmp_path, monkeypatch, standalone_project, modified):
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
    row['args'] = ['--ephemeris', str(ephemeris)]
    inputs = {str(ephemeris): {'sha256': runner.checksum(ephemeris), 'size_bytes': ephemeris.stat().st_size}}
    (tmp_path / 'result-000.json').write_text(json.dumps(dict(row, exit_code=0, inputs=inputs)))
    assert runner.success(tmp_path, 0, row)
    ephemeris.write_bytes(b'modified')
    assert not runner.success(tmp_path, 0, row)


def test_geometry_waits_for_current_image_project(tmp_path):
    image = lesson(runner.IMAGE)
    consumer = lesson(runner.GEOMETRY)
    rows = [image, consumer]
    assert not runner.ready(tmp_path, rows, consumer, tmp_path)
    (tmp_path / 'result-000.json').write_text(json.dumps(dict(image, exit_code=0)))
    assert runner.ready(tmp_path, rows, consumer, tmp_path)
