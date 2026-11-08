"""Регистрация автономных форм произвольных предметных областей."""
import pytest

from mission_planner.app.extensions import ApplicationPlugin, validate_plugins
from mission_planner.app.input_forms import InputForm, describe_forms, validate_input
from mission_planner.errors import PlannerError


def test_another_domain_can_supply_a_form_without_core_domain_branches():
    form = InputForm('Собственный детектор', {'type': 'object', 'required': ['counts'],
        'properties': {'counts': {'type': 'integer', 'minimum': 0}}}, {})
    plugin = ApplicationPlugin(name='detector', input_forms={'detector': form})
    validate_plugins((plugin,))
    validate_input((plugin,), 'detector', {'counts': 3})
    published = describe_forms((plugin,))
    published['detector']['draft']['counts'] = 7
    assert form.draft == {}
    with pytest.raises(PlannerError, match='INPUT_FORM_INVALID'):
        validate_plugins((plugin, ApplicationPlugin(name='other', input_forms={'detector': form})))


@pytest.mark.parametrize('schema', [{'type': 'object', '$ref': 'https://example.invalid/schema'},
                                  {'type': 'object', 'properties': {'x': {'type': 'broken'}}}])
def test_bad_form_declaration_is_rejected(schema):
    with pytest.raises(PlannerError, match='INPUT_FORM_INVALID'):
        validate_plugins((ApplicationPlugin(name='bad', input_forms={'bad': InputForm('Bad', schema, {})}),))



def test_reference_choices_are_not_specific_to_antennas():
    plugin = ApplicationPlugin(name='detector', input_forms={'scene': InputForm('Прибор и носитель', {
        'type': 'object', 'required': ['objects','instrument'], 'properties': {
            'objects': {'type': 'array', 'x-unique-key': 'id', 'items': {'type': 'object'}},
            'instrument': {'type': 'object', 'properties': {'carrier': {'type': 'string', 'title': 'Носитель',
                'x-options-from': {'path': ['objects'], 'value': 'id', 'label': 'title'}}}},
        }}, {})})
    value = {'objects': [{'id':'laboratory','title':'Оптический стол'}], 'instrument': {'carrier':'laboratory'}}
    validate_input((plugin,), 'scene', value)
    value['objects'][0]['id'] = 'different-object'
    with pytest.raises(PlannerError, match='INPUT_FORM_REFERENCE_INVALID') as error:
        validate_input((plugin,), 'scene', value)
    assert error.value.details['field'] == ['instrument', 'carrier']


@pytest.mark.parametrize('options', [{}, {'path':'objects','value':'id'}, {'path':['objects'],'value':[]},
                                    {'path':['objects'],'value':'id','callback':'code'}])
def test_reference_annotations_are_validated(options):
    form = InputForm('Bad reference', {'type':'object', 'properties': {
        'owner': {'type':'string', 'x-options-from':options}}}, {})
    with pytest.raises(PlannerError, match='INPUT_FORM_INVALID'):
        validate_plugins((ApplicationPlugin(name='bad', input_forms={'bad': form}),))
