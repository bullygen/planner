"""L3 orbit adapter и геометрический prefilter, отдельно от flight science."""

import json
from pathlib import Path

import erfa
import numpy as np
import pytest

from mission_planner.plugins.twin.spacecraft.soap_adapter.orbit_files import prepare_orbit_file
from mission_planner.plugins.twin.spacecraft.soap_adapter.orbit_files import with_orbit_file
from soap_adapter.payload import prepare_payload, validate_payload
from mission_planner.errors import PlannerError
from mission_planner.physics.spacecraft.orbits import OrbitTable


def orbit_fixture(tmp_path):
    """Линейная GCRS траектория, записанная как EME2000 OEM; аналитическое среднее известно."""
    bias, _, _ = erfa.bp00(2451545., 0.)
    rows = ['CENTER_NAME = EARTH', 'REF_FRAME = EME2000', 'TIME_SYSTEM = UTC', 'META_STOP']
    for t in (0., 10., 20., 30.):
        position = np.array([2000. + 100. * t, 0., 0.]) @ bias.T / 1000.
        velocity = np.array([100., 0., 0.]) @ bias.T / 1000.
        rows.append(' '.join([f'2020-01-01T00:00:{int(t):02d}', *map(str, [*position, *velocity])]))
    path = tmp_path / 'original.oem'
    path.write_text('\n'.join(rows))
    return OrbitTable(path, max_gap_s=11.)


def test_orbit_derivative_frame_dates_short_final_step_and_provenance(tmp_path):
    orbit = orbit_fixture(tmp_path)
    result = prepare_orbit_file(orbit, tmp_path, epoch_utc='2020-01-01T00:00:00Z', horizon_s=7.25, step_s=.5)
    assert result['provenance']['frame'] == 'GCRF'
    assert result['provenance']['rows'] == 16
    lines = Path(result['path']).read_text().splitlines()
    assert lines[-1].split()[0] == '2020-01-01T00:00:07.250000000'
    np.testing.assert_allclose([float(v) for v in lines[-1].split()[1:]], [2.725, 0, 0, .1, 0, 0], atol=1e-12)
    np.testing.assert_allclose(result['initial_state_vector'], [2, 0, 0, .1, 0, 0], atol=1e-12)
    assert json.loads(Path(result['path']).with_suffix('.json').read_text()) == result
    assert prepare_orbit_file(orbit, tmp_path, epoch_utc='2020-01-01T00:00:00Z', horizon_s=7.25, step_s=.5) == result
    payload = {'simulation': {'start_time': '2020-01-01T00:00:00', 'interval': 7.25, 'step': .5}, 'spacecraft': {}}
    configured = with_orbit_file(payload, result)
    assert 'orbit_file' not in payload['simulation']
    assert configured['simulation']['orbit_file'] == result['path']
    payload['simulation']['interval'] = 2.25
    with pytest.raises(PlannerError, match='ORBIT_GRID_MISMATCH'):
        with_orbit_file(payload, result)
    payload['simulation']['interval'] = 2.5
    assert with_orbit_file(payload, result)['simulation']['interval'] == 2.5
    Path(result['path']).write_text('changed')
    with pytest.raises(PlannerError, match='ORBIT_ARTIFACT_CHANGED'):
        with_orbit_file(payload, result)


def test_orbit_guard_budget_extrapolation_maneuver_and_leap_second(tmp_path):
    orbit = orbit_fixture(tmp_path)
    parameters = {'epoch_utc': '2020-01-01T00:00:00Z', 'horizon_s': 10., 'step_s': 1.}
    with pytest.raises(PlannerError, match='ORBIT_GRID_BUDGET'):
        prepare_orbit_file(orbit, tmp_path, **parameters, max_rows=3)
    with pytest.raises(PlannerError, match='ORBIT_TIME_OUTSIDE'):
        prepare_orbit_file(orbit, tmp_path, **(parameters | {'horizon_s': 31.}))
    orbit.maneuvers = [{'offset_s': 5.}]
    with pytest.raises(PlannerError, match='ORBIT_MANEUVER_UNSUPPORTED'):
        prepare_orbit_file(orbit, tmp_path, **parameters)
    with pytest.raises(PlannerError, match='ORBIT_TIME_SCALE_UNSUPPORTED'):
        prepare_orbit_file(orbit, tmp_path, **(parameters | {'epoch_utc': '2016-12-31T23:59:55Z'}))
    assert not list(tmp_path.glob('orbit-*.oem'))


def test_projection_quadrature_uses_exact_window_and_explicit_search_interval(tmp_path):
    orbit = orbit_fixture(tmp_path)
    windows = orbit.projected_windows({'frame': 'ICRF', 'ra_rad': 0., 'dec_rad': np.pi / 2}, window_s=7.25,
        max_mean_projected_baseline_m=1e5, step_s=5., start_offset_s=5., end_offset_s=25.)
    assert [w['start_offset_s'] for w in windows] == [5., 10., 15.]
    for window in windows:
        assert window['end_offset_s'] - window['start_offset_s'] == 7.25
        assert window['mean_projected_baseline_m'] == pytest.approx(2000. + 100. * (window['start_offset_s'] + 7.25 / 2))
    assert orbit.interpolation_diagnostics(stride=1)['max_position_m'] < 1e-8


def test_orbit_payload_resolves_relative_to_json_and_validates_type(tmp_path):
    payload = {'simulation': {'start_time': '2020-01-01T00:00:00', 'interval': 0., 'step': 1., 'orbit_file': 'relative.oem'}}
    prepared, _ = prepare_payload(payload, source_dir=tmp_path, run_dir=tmp_path / 'run', files_dir=tmp_path / 'Files')
    assert prepared['simulation']['orbit_file'] == str(tmp_path / 'relative.oem')
    payload['simulation']['orbit_file'] = []
    assert '1121_orbit_file' in [i.code for i in validate_payload(payload)]
