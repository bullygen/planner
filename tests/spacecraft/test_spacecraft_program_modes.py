"""КА §1: границы шести режимов и календаря; без исполнения длинных наблюдений."""

import pytest
from scipy.spatial.transform import Rotation

from mission_planner.domain import TimeWindow
from mission_planner.errors import PlannerError
from mission_planner.physics.spacecraft.orientation import attitude_for_target
from mission_planner.plugins.outer.spacecraft.mission import validate_calendar
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent
from mission_planner.scenarios.spacecraft.spacecraft_mission import observation_goal
from spacecraft.test_spacecraft_mission import ORIENTATION
from spacecraft.test_spacecraft_mission import contract


def source(mode):
    return dict(source_id='literal-source', mode=mode, frame='ICRF', enabled=True,
                ra_rad=0., dec_rad=0., priority=1., scientific_value=1., urgency=0.)


def goal(mode, duration, settings=None):
    return observation_goal(source(mode), duration_s=duration,
        windows=[TimeWindow(name='literal-window', start_s=0., end_s=8000.)],
        contract=contract() if settings is None else settings,
        orientation=ORIENTATION, time_quantum_s=1.)


@pytest.mark.parametrize('duration,accepted', [(1199., False), (1200., True), (3600., True), (3601., False)])
def test_point_duration_boundaries_apply_before_any_planning(duration, accepted):
    if accepted:
        result = goal('point', duration)
        assert result.duration_s == duration and result.parameters['soap']['kind'] == 'stop'
        assert result.parameters['produces_observations']
    else:
        with pytest.raises(PlannerError, match='POINT_DURATION_INVALID'):
            goal('point', duration)


@pytest.mark.parametrize('mode', ['scan_bkna', 'scan_spacecraft'])
@pytest.mark.parametrize('duration,accepted', [(3600., False), (3601., True)])
def test_scan_modes_require_more_than_hour_and_distinct_body_commands(mode, duration, accepted):
    settings = contract()
    if mode == 'scan_bkna':
        settings['instrument']['exclusive_resources'].append('bkna')
        settings['instrument_contract'] = dict(model='duration_resource_contract', provenance={'synthetic': True},
            duration_range_s=[3600., 8000.], exclusive_resources=['bkna'],
            scan=dict(trajectory='literal-raster', height_rad=.01, width_rad=.02, position_angle_rad=0., rate_rad_s=1e-5))
    else:
        initial = Rotation.from_quat(attitude_for_target([1., 0., 0.], ORIENTATION['telescope_axis_body'],
                                    ORIENTATION['reference_axis_body'], 0.), scalar_first=True)
        end = initial * Rotation.from_rotvec([0., 0., .02])
        settings.update(velocity_rad_s=[0., 0., .02/duration], max_angular_rate_rad_s=[.001]*3,
            attitude_trajectory={'offset_s':[0., duration],
                'quaternion_wxyz':[initial.as_quat(scalar_first=True).tolist(), end.as_quat(scalar_first=True).tolist()]})
    if not accepted:
        with pytest.raises(PlannerError, match='SCAN_DURATION_INVALID'):
            goal(mode, duration, settings)
    else:
        result = goal(mode, duration, settings)
        assert result.parameters['soap']['kind'] == ('stop' if mode == 'scan_bkna' else 'scan')
        assert ('bkna' in result.resources) == (mode == 'scan_bkna')
        assert ('attitude_trajectory' in result.parameters) == (mode == 'scan_spacecraft')


def test_calibration_does_not_count_as_independent_science_and_svlbi_requires_block():
    calibration = goal('calibration', 30.)
    assert not calibration.parameters['produces_observations']
    assert calibration.parameters['soap']['kind'] == 'stop'
    with pytest.raises(PlannerError, match='SURVEY_BLOCK_REQUIRED'):
        goal('spectral_survey', 600.)
    with pytest.raises(PlannerError, match='OBSERVATION_MODE_UNKNOWN'):
        goal('svlbi', 30.)


@pytest.mark.parametrize('count,accepted', [(0, False), (1, False), (2, True), (5, True), (6, False)])
def test_production_calendar_requires_two_to_five_locked_external_sessions(count, accepted):
    intent = demo_intent(exposure_s=3., scan_count=1)
    intent.scenario.sandbox = False
    intent.scenario.horizon_s = 120.
    sessions = [{'session_id':str(index), 'mission_year':1, 'start_s':20.+10.*index,
                 'end_s':25.+10.*index, 'locked':True} for index in range(count)]
    intent.scenario.config['fixed_svlbi_sessions'] = sessions
    windows = [dict(window_id='science', campaign_id='cold', mission_year=1,
                    start_s=0., end_s=10., quantum_s=1., allowed_modes=['point'])]
    before = intent.to_dict()
    if accepted:
        assert validate_calendar(intent, windows)[0]['start_s'] == 0.
        assert intent.scenario.config['fixed_svlbi_sessions'] == sessions
    else:
        with pytest.raises(PlannerError, match='FIXED_SESSION_INVALID'):
            validate_calendar(intent, windows)
    assert intent.to_dict() == before
