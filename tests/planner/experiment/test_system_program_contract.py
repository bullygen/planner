"""Общий компилятор не скрывает пропущенные цели, изменение физики или координацию."""
from copy import deepcopy
from dataclasses import replace

import pytest
from tests.fixtures.observing_system import observing_system

from planner import MissionPlanner
from planner.runtime.system.programs import compile_system_program
from planner.errors import PlannerError
from planner.plugins.experiment.experiment_system import system_product
from planner.plugins.experiment.design.bindings import bind_system
from planner.plugins.experiment.antenna.system_program import prepare_antenna_program


def with_prepare(planner, function):
    plugins=[]
    for item in planner.registry.application_plugins():
        plugins.append(replace(item,system_inputs=tuple(
            replace(adapter,prepare=function) if adapter.name=='antenna_input' else adapter
            for adapter in item.system_inputs)))
    return MissionPlanner(planner.project,plugins=tuple(plugins))


@pytest.mark.parametrize('failure,code',[
    ('missing','1427_SYSTEM_PROGRAM_COVERAGE'),('old','1427_SYSTEM_PROGRAM_COVERAGE'),
    ('physics','1436_SYSTEM_PROGRAM_PHYSICS_CHANGED'),('source','1430_SYSTEM_PROGRAM_INPUT_CHANGED'),
    ('context','1430_SYSTEM_PROGRAM_INPUT_CHANGED')])
def test_common_boundary_rejects_bad_compiler_result(failure,code):
    planner,source,system=observing_system()
    def incorrect(input_value, context):
        result=prepare_antenna_program(input_value,context)
        if failure=='missing': result['observation_goals'].pop('common-second')
        elif failure=='old': result['observation_goals']['common-first']=['scan-0']
        elif failure=='physics': result['intent'].snapshot.config['eop']['dut1_s']=1.
        elif failure=='source': input_value.snapshot.config['eop']['dut1_s']=1.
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
    for index,station in enumerate(other.snapshot.config['stations']):
        identity=f'second-{index}'
        value['components'].append({'id':identity,'title':identity,'kind':'antenna','roles':['carrier']})
        value['model_bindings'].append({'component_id':identity,'input_ref':other.name,
                                        'object_id':'station:'+station['station_id']})
    bound=bind_system(planner,system_product('multi-input',value))
    with pytest.raises(PlannerError,match='SYSTEM_OBJECTIVES_REQUIRED'):
        compile_system_program(planner,bound)


@pytest.mark.parametrize('code,model,world,domain', [
    ('S02', 'spacecraft-demo', 'radiometer-world', 'spacecraft'),
    ('S03', 'earth-rotation-session', 'network-world', 'antennaarray'),
])
def test_prepare_retains_training_module_and_parameters(code, model, world, domain):

    from planner.integration import Module, notebook_plugins
    from tests.fixtures.training_external import PARAMETERS, predict, train

    from planner.world_source import load_world_project
    project = load_world_project(f'tutorials/scenarios/{code}/main.py')
    source = project.get_item(model)
    module = Module('test-training', 'L5', train, (domain,), predict=predict, parameters=PARAMETERS)
    module.use(source, steps=4)
    before = source.to_dict()
    with MissionPlanner(project, plugins=notebook_plugins(module)) as planner:
        prepared = planner.prepare(project.get_item(world))
    assert prepared.snapshot.config['training_module'] == module.name
    assert prepared.snapshot.config['module_parameters'][module.name] == {'steps': 4}
    assert source.to_dict() == before
