"""Регистрация автономных форм произвольных предметных областей."""
import pytest

from planner.runtime.extensions import ApplicationPlugin, validate_plugins
from planner.runtime.catalogue.input_forms import InputForm, prepare_input, validate_input
from planner.runtime.registry import EngineRegistry
from planner.errors import PlannerError


def test_another_domain_can_supply_a_form_without_core_domain_branches():
    form = InputForm('Собственный детектор', {'type': 'object', 'required': ['counts'],
        'properties': {'counts': {'type': 'integer', 'minimum': 0}}}, {})
    plugin = ApplicationPlugin(name='detector', input_forms={'detector': form})
    validate_plugins((plugin,))
    validate_input((plugin,), 'detector', {'counts': 3})
    published = EngineRegistry().describe_inputs((plugin,))['input_forms']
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


def test_preparation_is_isolated_and_domain_validation_sees_derived_fields():
    calls = []
    def prepare(data):
        data['count'] = len(data['components'])
        return data
    def validate(data):
        calls.append(data['count'])
        data['components'].clear()
    form = InputForm('Состав', {'type':'object', 'required':['name','type','components'],
        'properties':{'components':{'type':'array','items':{'type':'number'}},
                      'count':{'type':'integer','minimum':0}}}, {}, validate=validate, prepare=prepare)
    plugins = (ApplicationPlugin(name='test', input_forms={'form':form}),)
    value = {'name':'input', 'type':'DataProduct', 'components':[1.,2.]}
    assert prepare_input(iter(plugins), 'form', value) == {**value, 'count':2}
    assert value == {'name':'input','type':'DataProduct','components':[1.,2.]}
    assert calls == [2]


@pytest.mark.parametrize('patch,code', [({'name':'another'},'0507_INPUT_FORM_PREPARATION_INVALID'),
    ({'type':'another'},'0507_INPUT_FORM_PREPARATION_INVALID'), ({'count':-1},'0510_INPUT_FORM_VALUE_INVALID')])
def test_preparation_cannot_change_identity_or_evade_validation(patch, code):
    form = InputForm('Состав', {'type':'object','properties':{'count':{'type':'integer','minimum':0}}},
                     {}, prepare=lambda data: {**data, **patch})
    with pytest.raises(PlannerError, match=code):
        prepare_input((ApplicationPlugin(name='test', input_forms={'form':form}),),
                      'form', {'name':'original','type':'DataProduct','count':0})


def test_choices_can_refer_to_observations_and_transfers_without_merging_their_data():
    form = InputForm('Общая программа', {'type':'object','properties':{
        'chosen':{'type':'string','x-options-from':{'paths':[['observations'],['transfers']],'value':'id'}}}}, {})
    plugins = (ApplicationPlugin(name='common', input_forms={'common':form}),)
    for identity in ('observe', 'send'):
        validate_input(plugins, 'common', {'observations':[{'id':'observe'}], 'transfers':[{'id':'send'}], 'chosen':identity})
    with pytest.raises(PlannerError, match='INPUT_FORM_REFERENCE_INVALID'):
        validate_input(plugins, 'common', {'observations':[], 'transfers':[], 'chosen':'send'})


@pytest.mark.parametrize('paths', [[], [[]], ['observations'], [['observations'], None]])
def test_invalid_multiple_choice_paths_are_rejected(paths):
    form = InputForm('Bad', {'type':'object','properties':{
        'chosen':{'type':'string','x-options-from':{'paths':paths,'value':'id'}}}}, {})
    with pytest.raises(PlannerError, match='INPUT_FORM_INVALID'):
        validate_plugins((ApplicationPlugin(name='bad', input_forms={'bad':form}),))


def test_catalogue_checks_each_form_once_per_snapshot():
    from unittest.mock import patch
    from planner import MissionPlanner
    from planner.domain import MissionProject
    from planner.runtime.catalogue import input_forms
    from planner.runtime.system import inputs

    with MissionPlanner(MissionProject(name="forms")) as planner:
        with (patch.object(input_forms, "validate_declaration", wraps=input_forms.validate_declaration) as check,
              patch.object(inputs, "adapters", wraps=inputs.adapters) as adapters):
            for _ in range(2):
                catalogue = planner.get_catalogue()
                assert check.call_count == len(catalogue["input_forms"]) > 0
                assert adapters.call_count == 1
                adapters.reset_mock()
                check.reset_mock()
