"""Календарные контракты КА: две короткие записи, без миссионного расчёта."""

from copy import deepcopy

import pytest

from mission_planner.errors import PlannerError
from mission_planner.scenarios.spacecraft.spacecraft import validate_mission_events


def calendar():
    """Числа относятся только к формальному тесту согласованных окон."""
    return {'fixed_svlbi_sessions': [
        {'session_id': 'first', 'mission_year': 1, 'start_s': 10., 'end_s': 20., 'locked': True},
        {'session_id': 'second', 'mission_year': 1, 'start_s': 30., 'end_s': 40., 'locked': True}]}


@pytest.mark.parametrize('field,value', [
    ('session_id', ''), ('session_id', ' '), ('session_id', 'second'), ('session_id', 1),
    ('mission_year', 0), ('mission_year', True), ('mission_year', '1'),
    ('locked', 1), ('locked', False), ('start_s', -1.), ('start_s', float('nan')),
    ('end_s', float('inf')), ('end_s', 10.), ('end_s', 31.),
])
def test_invalid_calendar_rejected_before_import_or_allocation(field, value):
    config = calendar()
    config['fixed_svlbi_sessions'][0][field] = value
    with pytest.raises(PlannerError, match='FIXED_SESSION_INVALID'):
        validate_mission_events(config, horizon_s=50.)


def test_half_open_boundaries_counts_and_all_windows_inside_horizon():
    config = calendar()
    original = deepcopy(config)
    assert validate_mission_events(config, horizon_s=40.)['fixed_sessions'] == 2
    assert config == original
    config['fixed_svlbi_sessions'][1]['start_s'] = 20.
    assert validate_mission_events(config)['fixed_sessions'] == 2
    with pytest.raises(PlannerError, match='FIXED_SESSION_INVALID'):
        validate_mission_events(config, horizon_s=39.)
    with pytest.raises(PlannerError, match='FIXED_SESSION_INVALID'):
        validate_mission_events({'fixed_svlbi_sessions': config['fixed_svlbi_sessions'][:1]})
    with pytest.raises(PlannerError, match='FIXED_SESSION_INVALID'):
        validate_mission_events({'fixed_svlbi_sessions': {}})
