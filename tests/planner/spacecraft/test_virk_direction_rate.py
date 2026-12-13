"""ВИРК-М: результирующая скорость и перенос опоры через пакет; 9 отсчётов."""

import math
from copy import deepcopy

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from planner.domain import Action, ScheduleCandidate
from planner.errors import PlannerError
from planner.physics.astrometry.geometry import earth_matrix
from planner.physics.astrometry.geometry import eop_values
from planner.physics.spacecraft.orientation import direction_rate_lower_bound
from planner.physics.spacecraft.orientation import validate_virk_configuration
from planner.plugins.twin.spacecraft.equipment.geometry import geometry_trace
from tests.fixtures.spacecraft import demo_intent


def ray(azimuth, elevation):
    az, el = map(math.radians, (azimuth, elevation))
    return [math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)]


def mount():
    return dict(mount_to_body_matrix=np.eye(3).tolist(), az_limits_deg=[-360., 360.],
                el_limits_deg=[-90., 270.], ground_min_elevation_deg=-90., beam_deg=.3,
                attitude_knowledge_deg=.1, rate_knowledge_deg_s=.01, max_direction_rate_deg_s=.25)


def test_rate_is_resultant_and_handles_poles_and_azimuth_wrap():
    # Обе компоненты по 0.2 deg/s, результирующая уже больше 0.25.
    assert direction_rate_lower_bound(ray(0., 0.), ray(.2, .2), 1.) > .28
    # У полюса большой поворот азимута не означает большой поворот луча.
    assert direction_rate_lower_bound(ray(0., 89.99), ray(90., 89.99), 1.) < .015
    assert direction_rate_lower_bound(ray(179.99, 0.), ray(-179.99, 0.), 1.) == pytest.approx(.02)
    assert direction_rate_lower_bound([1, 0, 0], [-1, 0, 0], 720.) == pytest.approx(.25)
    assert direction_rate_lower_bound([1, 0, 0], [1, 0, 0], 1.) == 0.
    for value in (0., -1., float('nan'), float('inf'), True):
        with pytest.raises(PlannerError, match='DIRECTION_RATE_INPUT_INVALID'):
            direction_rate_lower_bound([1, 0, 0], [0, 1, 0], value)


@pytest.mark.parametrize('key,value', [('max_direction_rate_deg_s', float('nan')),
    ('max_direction_rate_deg_s', 0.), ('beam_deg', -1.), ('az_limits_deg', [0., 0.]),
    ('mount_to_body_matrix', [[1.000001, 0, 0], [0, 1, 0], [0, 0, 1]])])
def test_invalid_mount_cannot_silently_pass(key, value):
    config = mount()
    config[key] = value
    with pytest.raises(PlannerError, match='VIRK_CONFIGURATION_INVALID'):
        validate_virk_configuration(config)


def test_trace_checks_resultant_across_batch_boundary_and_keeps_links_separate(monkeypatch):
    monkeypatch.setattr('planner.plugins.twin.spacecraft.equipment.geometry.GEOMETRY_BATCH_SIZE', 4)
    intent = demo_intent(exposure_s=2., scan_count=1)
    intent.scenario.horizon_s = 8.
    config = intent.scenario.config
    config['orientation'].update(max_anti_body_angle_deg=dict(Sun=180., Earth=180., Moon=180.),
                                  shield_face_constraints=[], safety_buffer_deg=0.)
    station, position = [6378137., 0., 0.], np.array([1e9, 0., 0.])
    links = [dict(station_ecef_m=station, mount=mount()), dict(station_ecef_m=station, mount=mount())]
    links[1]['mount']['mount_to_body_matrix'] = Rotation.from_euler('x', .2).as_matrix().tolist()
    actions = [Action(name=name, goal_id=name, target_id='ground', kind='downlink_a', start_s=start, duration_s=duration,
                      parameters={'ground_links': deepcopy(links)}) for name, start, duration in [('first', 0., 5.), ('next', 6., 2.)]]
    rows = []
    for t in range(9):
        desired = ray(0., 0.) if t < 4 else ray(.2, .2) if t < 6 else ray(45., 0.)
        los = earth_matrix(intent.scenario.epoch_utc, float(t), *eop_values(config)).T @ station - position
        los /= np.linalg.norm(los)
        q = Rotation.align_vectors([los], [desired])[0].as_quat(scalar_first=True)
        rows.append({'time_s': float(t), **dict(zip(('quat_' + a for a in 'wxyz'), q)),
                     **dict(zip(('coord_' + a for a in 'xyz'), position / 1000.))})
    plan = ScheduleCandidate(name='fixture', scenario=intent.scenario, goals=intent.goals, actions=actions)
    issues = geometry_trace(plan, rows)
    errors = [v for v in issues if v.severity == 'hard']
    assert [(v.code, v.activity_ids, v.observed['link_index']) for v in issues if v.severity == 'unknown'] == [
        ('0742_MOUNT_DYNAMICS_UNKNOWN', [name], i) for name in ('first','next') for i in (0,1)]
    assert [e.code for e in errors] == ['0740_MOUNT_DIRECTION_RATE_LIMIT'] * 2
    assert all(e.time_range == [3., 4.] and e.activity_ids == ['first'] for e in errors)
    assert {e.observed['link_index'] for e in errors} == {0, 1}
    assert all(v['direction_rate_status'] == 'insufficient_samples' for v in rows[6]['downlink_geometry'])
    assert all(v['direction_rate_status'] == 'necessary_bound_satisfied' for v in rows[7]['downlink_geometry'])
    assert all(v['dynamic_status'] == 'unknown_dynamic_margin' for row in rows for v in row['downlink_geometry'])
