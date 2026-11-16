"""Общий компилятор не скрывает пропущенные цели, изменение физики или координацию."""
from copy import deepcopy
from dataclasses import replace

import pytest
from antenna.system_program_cases import observing_system

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.app.system_programs import compile_system_program
from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment.experiment_system import system_product
from mission_planner.plugins.experiment.system_bindings import bind_system
from mission_planner.plugins.experiment.antenna.system_program import prepare_antenna_program


def with_prepare(planner, function):
    plugins=[]
    for item in planner.registry.application_plugins():
        plugins.append(replace(item,system_inputs=tuple(
            replace(adapter,prepare=function) if adapter.name=='antenna_input' else adapter
            for adapter in item.system_inputs)))
    return MissionPlanner(planner.project,plugins=tuple(plugins))


@pytest.mark.parametrize('failure,code',[
    ('missing','SYSTEM_PROGRAM_COVERAGE'),('old','SYSTEM_PROGRAM_COVERAGE'),
    ('physics','SYSTEM_PROGRAM_PHYSICS_CHANGED'),('source','SYSTEM_PROGRAM_INPUT_CHANGED'),
    ('context','SYSTEM_PROGRAM_INPUT_CHANGED')])
def test_common_boundary_rejects_bad_compiler_result(failure,code):
    planner,source,system=observing_system()
    def incorrect(input_value, context):
        result=prepare_antenna_program(input_value,context)
        if failure=='missing': result['observation_goals'].pop('common-second')
        elif failure=='old': result['observation_goals']['common-first']=['scan-0']
        elif failure=='physics': result['intent'].scenario.config['eop']['dut1_s']=1.
        elif failure=='source': input_value.scenario.config['eop']['dut1_s']=1.
        else: context.system['observations'].clear()
        return result
    planner=with_prepare(planner,incorrect)
    bound=bind_system(planner,system)
    before=source.to_dict()
    with pytest.raises(PlannerError,match=code):
        compile_system_program(planner,bound)
    assert source.to_dict()==before


def test_multiple_model_states_require_explicit_common_objectives():
    planner,source,system=observing_system()
    other=source.clone();other.name='second-network'
    planner.project.add_item(other)
    value=deepcopy(system.data)
    for index,station in enumerate(other.scenario.config['stations']):
        identity=f'second-{index}'
        value['components'].append({'id':identity,'title':identity,'kind':'antenna','roles':['carrier']})
        value['model_bindings'].append({'component_id':identity,'input_ref':other.name,
                                        'object_id':'station:'+station['station_id']})
    bound=bind_system(planner,system_product('multi-input',value))
    with pytest.raises(PlannerError,match='SYSTEM_OBJECTIVES_REQUIRED'):
        compile_system_program(planner,bound)
