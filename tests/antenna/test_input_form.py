"""Новая постановка сети без фабрики примера: ограничения и настоящий L2/L3."""
from copy import deepcopy

import pytest
from msb_arch.errors import HandlerError

from antenna.input_form_cases import custom_network
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject


def test_empty_form_has_no_catalogue_or_eop_and_cannot_be_saved():
    project = MissionProject(name='empty')
    planner = MissionPlanner(project)
    form = planner.get_catalogue()['input_forms']['antennaarray']
    assert form['draft']['scenario']['config'] == {}
    assert form['draft']['goals']['items'] == {}
    before = project.to_dict()
    with pytest.raises(HandlerError, match='INPUT_FORM_VALUE_INVALID'):
        planner.configure(project, entity=form['draft'], input_form='antennaarray')
    assert project.to_dict() == before


def test_new_physical_input_uses_msb_and_real_l2_l3_without_example(monkeypatch):
    from mission_planner.app.registry import EngineRegistry
    def forbidden(*args, **kwargs):
        raise AssertionError('A custom input must not call an example factory')
    monkeypatch.setattr(EngineRegistry, 'make_example', forbidden)
    project = MissionProject(name='own-project')
    planner = MissionPlanner(project)
    data = custom_network(planner.get_catalogue())
    before = deepcopy(data)
    intent = planner.configure(project, entity=data)
    assert data == before
    result = planner.evaluate(intent, repair_limit=0)
    assert result.feasible and result.twin.success and result.science is None
    assert result.objectives['exposure'] == 25.
    assert {a.target_id for a in result.twin.executed_actions if a.kind == 'science_scan'} == {'my-source'}


@pytest.mark.parametrize('bad', [True, float('nan'), None, -1.])
def test_form_rejects_unknown_or_nonphysical_required_value_before_mutation(bad):
    project = MissionProject(name='bad-input')
    planner = MissionPlanner(project)
    data = custom_network(planner.get_catalogue())
    data['scenario']['config']['stations'][0]['max_az_speed_deg_s'] = bad
    before = project.to_dict()
    with pytest.raises(HandlerError, match='OPERATION_DATA_INVALID' if bad != bad else 'INPUT_FORM_VALUE_INVALID'):
        planner.configure(project, entity=data)
    assert project.to_dict() == before



@pytest.mark.parametrize('change', ['missing_source', 'missing_station', 'duplicate_source', 'duplicate_station'])
def test_catalogue_references_are_checked_before_saving(change):
    project = MissionProject(name='references')
    planner = MissionPlanner(project)
    data = custom_network(planner.get_catalogue())
    config = data['scenario']['config']
    goal = data['goals']['items']['my-scan']
    if change == 'missing_source':
        goal['target_id'] = 'absent'
    elif change == 'missing_station':
        goal['resources'][1] = 'absent'
    elif change == 'duplicate_source':
        config['sources'].append(deepcopy(config['sources'][0]))
    else:
        config['stations'][1]['station_id'] = config['stations'][0]['station_id']
    before = project.to_dict()
    with pytest.raises(HandlerError, match='INPUT_FORM_REFERENCE_INVALID'):
        planner.configure(project, entity=data)
    assert project.to_dict() == before
