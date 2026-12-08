"""Та же схема и контекстная проверка работают при сохранении формы через MSB."""
from tests.planner.antenna.system_program_cases import observing_system
from tests.planner.spacecraft.system_program_cases import spacecraft_observing_system


def test_form_saves_explicit_zero_and_false_without_starting_a_calculation():
    planner, _, original = spacecraft_observing_system()
    value = original.to_dict()
    value['name'] = 'individual-values'
    value['data']['observations'][0].update(scientific_value=0., urgency=2., partial_science_allowed=False)
    saved = planner.configure(planner.project, entity=value)
    assert saved.data['observations'][0]['scientific_value'] == 0.
    assert saved.data['observations'][0]['partial_science_allowed'] is False
    properties = saved.data_schema['properties']['observations']['items']['properties']
    assert properties['scientific_value']['x-unit'] == '1'
    assert 'default' not in properties['partial_science_allowed']
    assert 'simulate' not in planner.metrics.snapshot()


def test_form_rejects_a_requirement_ignored_by_its_model_without_saving_a_project():
    planner, _, original = observing_system()
    before = planner.project.to_dict()
    value = original.to_dict()
    value['name'] = 'unsupported-science'
    value['data']['observations'][0]['partial_science_allowed'] = True
    result = planner.configure(planner.project, entity=value, raise_on_error=False)
    assert not result.ok and '1414_SYSTEM_OBSERVATION_REQUIREMENT_UNSUPPORTED' in result.error
    assert planner.project.to_dict() == before
