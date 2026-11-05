"""Spacecraft §29: disabled/schema и отказ до L2/L3; без расчёта орбиты."""

from copy import deepcopy

import pytest

from mission_planner.errors import PlannerError
from mission_planner.scenarios.spacecraft.spacecraft import validate_mission_events
from mission_planner.scenarios.spacecraft.spacecraft_post_cryo import disabled_program
from mission_planner.scenarios.spacecraft.spacecraft_post_cryo import validate_post_cryo


def test_disabled_contract_and_implicit_default_are_independent_and_immutable():
    value = disabled_program(); original = deepcopy(value)
    assert validate_post_cryo({}) == value
    assert validate_post_cryo({'post_cryo': value}) == value
    assert validate_mission_events({'post_cryo': value})['post_cryo'] == 'disabled'
    assert value == original
    value['blockers'].clear()
    assert len(disabled_program()['blockers']) == 2


@pytest.mark.parametrize('program', [None, [], {}, {'enabled': False},
    {**disabled_program(), 'enabled': 0}, {**disabled_program(), 'enabled': 'false'},
    {**disabled_program(), 'program': 'cold'}, {**disabled_program(), 'blockers': []},
    {**disabled_program(), 'blockers': ['target_catalog_missing']*2},
    {**disabled_program(), 'orbit_artifact': 'current-orbit'}])
def test_invalid_or_invented_post_cryo_configuration_is_not_silently_ignored(program):
    with pytest.raises(PlannerError, match='POST_CRYO_CONFIG_INVALID'):
        validate_post_cryo({'post_cryo': program})


@pytest.mark.parametrize('references', [{}, {'orbit_artifact': 'pretend-orbit', 'catalogue_artifact': 'pretend-agn'}])
def test_enabled_program_is_rejected_before_calendar_or_transition_probe(references):
    from spacecraft.test_spacecraft_scheduler import intent
    from mission_planner.plugins.scheduler.spacecraft.spacecraft_callbacks import SpacecraftCallbacks
    source = intent()
    source.scenario.config['post_cryo'] = {**disabled_program(), **references, 'enabled': True}
    with pytest.raises(PlannerError, match='POST_CRYO_DISABLED'):
        validate_mission_events(source.scenario.config)
    with pytest.raises(PlannerError, match='POST_CRYO_DISABLED'):
        SpacecraftCallbacks(source.scenario, source.goals.get_items())


def test_manual_schedule_is_infeasible_and_never_reaches_soap():
    from spacecraft.test_spacecraft_thermal_contract import plan
    from spacecraft.test_spacecraft_thermal_contract import NoNative
    from mission_planner.plugins.scheduler.checker import check_schedule
    from mission_planner.plugins.twin.spacecraft.soap_twin import SoapTwin
    candidate = plan()
    candidate.scenario.config['post_cryo']['enabled'] = True
    checked = check_schedule(candidate)
    assert checked.status == 'INFEASIBLE'
    assert 'POST_CRYO_DISABLED' in {v.code for v in checked.violations}
    with pytest.raises(PlannerError):
        SoapTwin(simulator=NoNative()).simulate_nominal(checked)
