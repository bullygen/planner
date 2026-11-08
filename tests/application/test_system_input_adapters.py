"""Один описатель внешнего формата работает без знания его предметной области."""
from copy import deepcopy

import pytest

from mission_planner.app.extensions import ApplicationPlugin, SystemInputAdapter, validate_plugins
from mission_planner.app.system_inputs import describe_system_input
from mission_planner.domain import DataProduct
from mission_planner.errors import PlannerError


def describe_catalogue(source):
    return {'clock':None,'objects':[{'id':'sample','title':'Образец','roles':['target'],
        'stateful':False,'identity':deepcopy(source.data)}]}


def provider(function=describe_catalogue):
    return ApplicationPlugin(name='laboratory',system_inputs=(SystemInputAdapter(
        'catalogue',DataProduct,function,formats=('laboratory-1.0',)),))


def test_unknown_format_has_explicit_objects_and_no_clock_for_static_data():
    source = DataProduct(name='catalogue',format_id='laboratory-1.0',data={'wavelength_m':1e-6})
    result = describe_system_input((provider(),),source)
    assert result['clock'] is None and result['objects'][0]['identity']==source.data
    assert result['adapter']=='catalogue'
    with pytest.raises(PlannerError,match='SYSTEM_INPUT_ADAPTER_UNAVAILABLE'):
        describe_system_input((provider(),),DataProduct(name='wrong',format_id='different'))


def test_mutating_callback_is_rejected_and_original_is_unchanged():
    source = DataProduct(name='original',format_id='laboratory-1.0',data={'value':1})
    before = source.to_dict()
    def changing(value):
        value.data['value'] = 2
        return describe_catalogue(value)
    with pytest.raises(PlannerError,match='SYSTEM_INPUT_CHANGED'):
        describe_system_input((provider(changing),),source)
    assert source.to_dict()==before


def test_bad_signature_and_duplicate_adapter_are_rejected():
    def no_arguments():
        return {}
    with pytest.raises(PlannerError,match='SYSTEM_INPUT_ADAPTER_INVALID'):
        validate_plugins((provider(no_arguments),))
    with pytest.raises(PlannerError,match='SYSTEM_INPUT_ADAPTER_INVALID'):
        validate_plugins((provider(),ApplicationPlugin(name='other',system_inputs=provider().system_inputs)))


def test_stateful_object_cannot_omit_its_clock():
    def missing_clock(source):
        result = describe_catalogue(source)
        result['objects'][0]['stateful'] = True
        return result
    with pytest.raises(PlannerError,match='SYSTEM_INPUT_DESCRIPTION_INVALID'):
        describe_system_input((provider(missing_clock),),DataProduct(name='x',format_id='laboratory-1.0'))


def test_adapter_uses_the_same_input_envelopes_as_the_http_task():
    from mission_planner.domain import TimeWindow
    plugin=ApplicationPlugin(name='unsupported',system_inputs=(SystemInputAdapter('window',TimeWindow,describe_catalogue),))
    with pytest.raises(PlannerError,match='SYSTEM_INPUT_ADAPTER_INVALID'):
        validate_plugins((plugin,))


def test_public_notebook_and_package_helpers_accept_the_same_description():
    from mission_planner.integration import SystemInputAdapter as PublicAdapter
    from mission_planner.integration import notebook_plugins, plugin
    adapter=PublicAdapter('laboratory-catalogue',DataProduct,describe_catalogue,formats=('laboratory-1.0',))
    source=DataProduct(name='x',format_id='laboratory-1.0',data={'value':1})
    notebook=describe_system_input(notebook_plugins(system_inputs=(adapter,)),source)
    packaged=describe_system_input((plugin(name='laboratory',system_inputs=(adapter,)),),source)
    assert notebook==packaged


@pytest.mark.parametrize('failure', ['unknown', 'static_owner', 'own_state', 'no_clock'])
def test_dependent_object_requires_an_existing_state_owner(failure):
    from mission_planner.app.system_inputs import validated_description
    value={'clock':{'epoch_utc':'2026-01-01T00:00:00Z','horizon_s':10.},'objects':[
        {'id':'body','title':'Носитель','roles':['carrier'],'stateful':True,'identity':{}},
        {'id':'feed','title':'Прибор','roles':['instrument'],'stateful':False,
         'state_owner_id':'body','identity':{}}]}
    if failure=='unknown': value['objects'][1]['state_owner_id']='missing'
    elif failure=='static_owner': value['objects'][0]['stateful']=False
    elif failure=='own_state': value['objects'][1]['stateful']=True
    else: value['clock']=None
    with pytest.raises(PlannerError,match='SYSTEM_INPUT_DESCRIPTION_INVALID'):
        validated_description(value)
