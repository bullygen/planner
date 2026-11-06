"""БКНА: небесное поле и L1 roll, без расчёта часового SOAP scan."""

from copy import deepcopy
import math

import astropy.units as u
from astropy.coordinates import SkyCoord
import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from mission_planner.domain import Goals, TimeWindow
from mission_planner.errors import PlannerError
from mission_planner.physics.spacecraft.sky_field import field_axis_body
from mission_planner.plugins.outer.optimization.nsga import DecisionCodec
from mission_planner.plugins.twin.spacecraft.spacecraft_instrument import InstrumentAdapter
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent
from mission_planner.scenarios.spacecraft.spacecraft_mission import observation_goal
from spacecraft.test_spacecraft_mission import contract
from spacecraft.test_spacecraft_mission import action_for
from spacecraft.test_spacecraft_mission import ORIENTATION


@pytest.mark.parametrize('ra,dec,pa', [(0., 0., 0.), (0., 0., math.pi / 2),
    (6.28, -.8, -2.), (1.2, math.pi / 2 - 1e-4, 2.4), (4., -1.5, .3)])
def test_field_axis_matches_astropy_great_circle_offset(ra, dec, pa):
    center = SkyCoord(ra=ra * u.rad, dec=dec * u.rad, frame='icrs')
    separation = .01
    endpoint = center.directional_offset_by(pa * u.rad, separation * u.rad).cartesian.xyz.value
    tangent = (endpoint - center.cartesian.xyz.value * math.cos(separation)) / math.sin(separation)
    q = Rotation.from_euler('xyz', [.5, -.6, .7])
    axis = field_axis_body([ra, dec], pa, q.as_quat(scalar_first=True))
    assert np.allclose(q.apply(axis), tangent, rtol=0, atol=2e-10)


def bkna_intent():
    source = dict(source_id='field', frame='ICRF', mode='scan_bkna', ra_rad=1.2, dec_rad=.4,
                  priority=1., scientific_value=1., urgency=0.)
    value = contract()
    value['roll_rad'] = .6
    value['instrument']['exclusive_resources'].append('bkna')
    value['instrument_contract'] = {'model': 'duration_resource_contract', 'provenance': {'synthetic': True},
        'duration_range_s': [3601., 7200.], 'exclusive_resources': ['bkna'],
        'scan': {'trajectory': 'caller-specified-raster', 'height_rad': .01, 'width_rad': .02,
                 'position_angle_rad': .8, 'rate_rad_s': 1e-5}}
    goal = observation_goal(source, duration_s=3660., windows=[TimeWindow(name='w', start_s=0., end_s=7200.)],
                            contract=value, orientation=ORIENTATION)
    intent = demo_intent(exposure_s=2., scan_count=1)
    intent.scenario.horizon_s = 7200.
    intent.goals = Goals(name='bkna-goals')
    intent.goals.add(goal)
    return intent, goal.name


def test_roll_preserves_bkna_sky_field_and_rejects_stale_body_axis():
    intent, name = bkna_intent()
    initial = intent.to_dict()
    spec = {'kind': 'roll', 'goal_id': name, 'bounds': [-math.pi, math.pi]}
    before = intent.goals.get(name).parameters
    original = deepcopy(before['instrument_contract']['scan'])
    for offset in (.3, -.9, math.pi):
        candidate = DecisionCodec(intent, [spec]).decode([offset])
        goal = candidate.goals.get(name)
        InstrumentAdapter.validate(action_for(goal))
        after = goal.parameters
        scan = after['instrument_contract']['scan']
        assert {k: v for k, v in scan.items() if k != 'field_axis_body'} == {
            k: v for k, v in original.items() if k != 'field_axis_body'}
        first = Rotation.from_quat(before['target_quaternion_wxyz'], scalar_first=True)
        second = Rotation.from_quat(after['target_quaternion_wxyz'], scalar_first=True)
        assert np.allclose(first.apply(original['field_axis_body']), second.apply(scan['field_axis_body']))
        assert np.allclose(first.apply([1., 0., 0.]), second.apply([1., 0., 0.]))
        restored = type(candidate).from_dict(candidate.to_dict())
        repeated = DecisionCodec(restored, [spec]).decode([offset])
        assert repeated.goals.get(name).parameters == after
        scan['field_axis_body'] = original['field_axis_body']
        with pytest.raises(PlannerError, match='INSTRUMENT_CONTRACT_INVALID'):
            InstrumentAdapter.validate(action_for(goal))
    assert intent.to_dict() == initial


def test_raw_bkna_requires_explicit_sky_frame():
    intent, name = bkna_intent()
    goal = intent.goals.get(name)
    goal.parameters['instrument_contract']['scan']['position_angle_frame'] = 'body'
    with pytest.raises(PlannerError, match='INSTRUMENT_CONTRACT_INVALID'):
        InstrumentAdapter.validate(action_for(goal))


def test_observation_report_carries_celestial_frame_and_units():
    from mission_planner.scenarios.spacecraft.spacecraft_observations import observations_report
    intent, name = bkna_intent()
    report = observations_report(intent)['observations'][0]
    scan = report['coords']['scan']['kwargs']
    assert scan['position_angle_frame'] == 'ICRF_north_through_east'
    assert scan['center_icrf_rad'] == [1.2, .4]
    assert scan['pos_angle'] == .8
    assert report['units']['coords.scan.kwargs.pos_angle'] == 'rad'
