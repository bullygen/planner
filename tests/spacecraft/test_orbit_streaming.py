"""SVLBI §13: потоковая OEM, 16 строк, без миссии, native SOAP или нагрузки."""

import hashlib
from pathlib import Path

import numpy as np
import pytest

from mission_planner.errors import PlannerError
from mission_planner.physics.spacecraft.orbits import OrbitTable
from mission_planner.plugins.twin.spacecraft.soap_adapter import orbit_files
from spacecraft.test_orbit_files import orbit_fixture


PARAMETERS = {'epoch_utc': '2020-01-01T00:00:00Z', 'horizon_s': 7.25, 'step_s': .5}


def test_chunk_size_does_not_change_bytes_hash_or_initial_state(tmp_path, monkeypatch):
    orbit = orbit_fixture(tmp_path)
    sizes = []
    original = orbit.sample
    def sample(times):
        sizes.append(len(times))
        return original(times)
    monkeypatch.setattr(orbit, 'sample', sample)
    monkeypatch.setattr(orbit_files, '_ORBIT_WRITE_CHUNK_ROWS', 3)
    small = orbit_files.prepare_orbit_file(orbit, tmp_path, **PARAMETERS)
    content = Path(small['path']).read_bytes()
    assert max(sizes) <= 3 and sum(sizes[1:]) == 16
    assert small['sha256'] == hashlib.sha256(content).hexdigest()
    lines = content.decode().split('META_STOP\n')[1].splitlines()
    assert len(lines) == 16 and lines[-1].split()[0] == '2020-01-01T00:00:07.250000000'
    rows = np.array([[float(x) for x in line.split()[1:]] for line in lines])
    times = [i * .5 for i in range(15)] + [7.25]
    np.testing.assert_allclose(rows[:, 0], [2. + .1*t for t in times], atol=1e-12)
    np.testing.assert_allclose(rows[:, 1:], [[0., 0., .1, 0., 0.]] * 16, atol=1e-12)
    np.testing.assert_allclose(small['initial_state_vector'], [2., 0., 0., .1, 0., 0.], atol=1e-12)
    monkeypatch.setattr(orbit_files, '_ORBIT_WRITE_CHUNK_ROWS', 100)
    assert orbit_files.prepare_orbit_file(orbit, tmp_path, **PARAMETERS) == small
    assert Path(small['path']).read_bytes() == content


@pytest.mark.parametrize('existing', [False, True])
def test_failed_later_chunk_never_publishes_partial_or_replaces_existing_orbit(tmp_path, monkeypatch, existing):
    orbit = orbit_fixture(tmp_path)
    monkeypatch.setattr(orbit_files, '_ORBIT_WRITE_CHUNK_ROWS', 3)
    old = None
    if existing:
        result = orbit_files.prepare_orbit_file(orbit, tmp_path, **PARAMETERS)
        old = {path: path.read_bytes() for path in (Path(result['path']), Path(result['path']).with_suffix('.json'))}
    original = orbit.sample
    calls = []
    def sample(times):
        calls.append(len(times))
        if len(calls) == 3:
            assert list(tmp_path.glob('orbit-*.tmp'))
            if not existing: assert not list(tmp_path.glob('orbit-*.oem'))
            raise PlannerError('LITERAL_SAMPLE_FAILURE', 'Заданный отказ второй порции')
        return original(times)
    monkeypatch.setattr(orbit, 'sample', sample)
    with pytest.raises(PlannerError, match='LITERAL_SAMPLE_FAILURE'):
        orbit_files.prepare_orbit_file(orbit, tmp_path, **PARAMETERS)
    assert not list(tmp_path.glob('orbit-*.tmp'))
    if old:
        assert all(path.read_bytes() == content for path, content in old.items())
    else:
        assert not list(tmp_path.glob('orbit-*.oem')) and not list(tmp_path.glob('orbit-*.json'))


def test_budget_is_checked_before_sampling_or_output_allocation(tmp_path, monkeypatch):
    orbit = orbit_fixture(tmp_path)
    monkeypatch.setattr(orbit, 'sample', lambda *args: pytest.fail('Budget must precede sampling'))
    directory = tmp_path / 'not-created'
    with pytest.raises(PlannerError, match='ORBIT_GRID_BUDGET'):
        orbit_files.prepare_orbit_file(orbit, directory, **PARAMETERS, max_rows=15)
    assert not directory.exists()


def test_input_is_read_linewise_and_provenance_hashes_original_crlf_bytes(tmp_path, monkeypatch):
    orbit_fixture(tmp_path)
    source = tmp_path / 'original.oem'
    raw = source.read_bytes().replace(b'\n', b'\r\n')
    source.write_bytes(raw)
    original = Path.read_text
    def read(path, *args, **kwargs):
        if path == source: pytest.fail('OEM parser must not copy the whole source text')
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', read)
    orbit = OrbitTable(source, max_gap_s=11.)
    assert orbit.provenance['sha256'] == hashlib.sha256(raw).hexdigest()
    assert orbit.provenance['rows'] == 4


def test_tiny_last_step_across_chunk_boundary_cannot_publish(tmp_path, monkeypatch):
    orbit = orbit_fixture(tmp_path)
    monkeypatch.setattr(orbit_files, '_ORBIT_WRITE_CHUNK_ROWS', 3)
    with pytest.raises(PlannerError, match='ORBIT_GRID_INVALID'):
        orbit_files.prepare_orbit_file(orbit, tmp_path, **(PARAMETERS | {'horizon_s': 1.000001}))
    assert not list(tmp_path.glob('orbit-*.oem')) and not list(tmp_path.glob('orbit-*.tmp'))


def test_l4_projection_uses_external_ariadna_and_declared_wavelength():
    from astropy.time import Time
    from mission_planner.plugins.science.astrometry.ariadna import PolynomialResult
    from mission_planner.plugins.science.astrometry.ariadna_cfx import instant
    from mission_planner.plugins.science.svlbi import VisibilityObservationEngine
    from interferometry.svlbi_cases import scientific_execution
    run = scientific_execution(station_count=3)
    dataset = VisibilityObservationEngine().generate(run)
    polynomials = PolynomialResult(dataset.arrays['delay_polynomials'], dataset.provenance['delay_model'])
    assert len(dataset.records) == 6
    names = {key: value['name'] for key, value in run.schedule.scenario.config['science']['delay_model']['stations'].items()}
    assert {row['ground_station_id'] for row in dataset.records} == set(names)
    epoch = Time(run.schedule.scenario.epoch_utc)
    for row in dataset.records:
        mjd, utc, *_ = instant(epoch, row['time_s'])
        expected = polynomials.baseline(names[row['ground_station_id']], 'RASTRON', 'source0', mjd=mjd, utc=utc)
        actual = np.array([row[key] for key in ('u_lambda', 'v_lambda', 'w_lambda')])
        np.testing.assert_array_equal(actual, np.array([expected[key] for key in ('u_s', 'v_s', 'w_s')]) * row['frequency_hz'])
        assert row['delay_s'] == expected['delay_s']
