"""Сохранённый MSB workflow после общего исполнения, включая варианты L1."""

from copy import deepcopy
import pytest

from planner.domain import EngineProfile, PipelineDefinition
from planner.runtime.system_workflow import validate_workflow
from planner.errors import PlannerError
from planner.plugins.experiment.experiment_system import system_product
from planner.plugins.experiment.system_bindings import bind_system
from planner.plugins.science_channels import read_channel_result


def attach_workflow(planner, system):
    definition = PipelineDefinition(name='nominal-processing', profile=EngineProfile(name='steps'), steps={
        'analysis': {'operation':'run_task', 'obj':'@execution', 'task':'analyze_execution_channels',
            'channels':[{'channel_id':'nominal', 'observation':'ariadna_nominal', 'science':'workflow_science'}]},
    })
    planner.project.add_item(definition)
    value = deepcopy(system.data)
    value['workflow_ref'] = definition.name
    return system_product('with-processing', value), planner.project.get_item(definition.name)


def test_constructor_executes_saved_processing_and_preserves_physical_evaluation():
    from tests.planner.experiment.coordinated_cases import coordinated_system
    planner, system = coordinated_system()
    configured, definition = attach_workflow(planner, system)
    original = definition.to_dict()
    result = planner.run_task(configured, task='evaluate_experiment_system', repair_limit=0)
    assert result.feasible and result.twin.success and result.science is None
    assert result.objectives['exposure'] == 40.
    workflow = result.provenance['system_workflow']
    assert workflow['status'] == 'COMPLETE'
    report = read_channel_result(planner.materialize(planner.project.get_item(workflow['outputs']['analysis']['name'])))
    assert report['workflow_status'] == 'COMPLETE' and report['status'] == 'UNKNOWN'
    assert report['source_execution_name'] == result.twin.name
    assert definition.to_dict() == original


def test_bound_workflow_is_immutable_even_if_project_definition_is_changed():
    from tests.planner.antenna.system_program_cases import observing_system
    planner, _, system = observing_system()
    configured, definition = attach_workflow(planner, system)
    bound = bind_system(planner, configured)
    definition.steps = {'broken': {'operation':'absent', 'obj':'@execution'}}
    result = planner.run_task(bound, task='evaluate_experiment_system', repair_limit=0)
    assert result.provenance['system_workflow']['status'] == 'COMPLETE'
    assert 'analysis' in result.provenance['system_workflow']['outputs']


@pytest.mark.parametrize('steps,code', [
    ({'execution': {'operation':'inspect','obj':'@execution'}}, '1476_SYSTEM_WORKFLOW_INVALID'),
    ({'a': {'operation':'inspect','obj':'@missing'}}, '1480_SYSTEM_WORKFLOW_REFERENCE'),
    ({'a': {'operation':'inspect','obj':'@b'}, 'b':{'operation':'inspect','obj':'@a'}}, '1474_SYSTEM_WORKFLOW_CYCLE'),
    ({'a': {'operation':'train','obj':'@execution'}}, '1478_SYSTEM_WORKFLOW_OPERATION'),
])
def test_bad_workflow_rejected_before_any_physical_call(steps, code):
    from tests.planner.antenna.system_program_cases import observing_system
    planner, _, _ = observing_system()
    definition = PipelineDefinition(name='bad', profile=EngineProfile(name='steps'), steps=steps)
    with pytest.raises(PlannerError, match=code):
        validate_workflow(planner, definition)


def test_search_variant_uses_bound_workflow_in_its_own_project(tmp_path):
    from tests.planner.antenna.system_program_cases import observing_system
    from planner.plugins.experiment.system_search import SystemDesignEvaluator
    from planner.plugins.outer.optimization.nsga import DecisionCodec
    planner, _, system = observing_system()
    configured, _ = attach_workflow(planner, system)
    before = planner.project.to_dict()
    search = SystemDesignEvaluator(planner, bind_system(planner, configured),
        [{'name':'exposure', 'bounds':[20.,25.], 'step':5., 'targets':[{'path':['observations',0,'duration_s']}]}],
        tmp_path, repair_limit=0)
    result = search(DecisionCodec(search.intent, search.decisions).decode([20.]))
    assert result.feasible and result.provenance['system_workflow']['status'] == 'COMPLETE'
    _, payload, _ = search.candidate({'schedule': result.schedule.name, 'objectives':result.objectives,
                                     'objective_units':result.objective_units})
    name = result.provenance['system_workflow']['outputs']['analysis']['name']
    assert payload['project']['items'][name]['data']['workflow_status'] == 'COMPLETE'
    assert planner.project.to_dict() == before


def test_incompatible_channel_is_rejected_during_preparation(monkeypatch):
    from tests.planner.experiment.coordinated_cases import coordinated_system
    from planner.runtime.system_programs import compile_system_program
    planner, system = coordinated_system()
    configured, definition = attach_workflow(planner, system)
    definition.steps['analysis']['channels'][0].update(observation='eop', science='fisher')
    monkeypatch.setattr(planner, 'simulate', lambda *a, **k: pytest.fail('Preflight must not run L3'))
    with pytest.raises(PlannerError, match='ENGINE_SCENARIO_MISMATCH'):
        compile_system_program(planner, bind_system(planner, configured))


def test_nested_msb_arguments_and_after_string_remain_supported():
    from tests.planner.antenna.system_program_cases import observing_system
    planner, _, system = observing_system()
    configured, definition = attach_workflow(planner, system)
    step = definition.steps['analysis']
    step['attributes'] = {'task':step.pop('task'), 'channels':step.pop('channels')}
    step['after'] = 'execution'
    result = planner.run_task(configured, task='evaluate_experiment_system', repair_limit=0)
    assert result.provenance['system_workflow']['status'] == 'COMPLETE'


def test_training_queue_cannot_be_hidden_in_nested_workflow_arguments():
    from tests.planner.antenna.system_program_cases import observing_system
    planner, _, _ = observing_system()
    definition = PipelineDefinition(name='trainer', profile=EngineProfile(name='steps'), steps={
        'training':{'operation':'run_task','obj':'@execution','attributes':{'task':'training_project'}}})
    with pytest.raises(PlannerError, match='SYSTEM_WORKFLOW_QUEUE'):
        validate_workflow(planner, definition)


def test_selected_design_restores_the_workflow_used_by_the_search(tmp_path):
    from tests.planner.antenna.system_program_cases import observing_system
    from planner.domain import OptimizationResult
    from planner.plugins.experiment.system_search import SystemDesignEvaluator
    from planner.plugins.outer.optimization.nsga import DecisionCodec
    planner, _, system = observing_system()
    planner.run_directory = tmp_path
    configured, definition = attach_workflow(planner, system)
    key = 'a' * 64
    search = SystemDesignEvaluator(planner, bind_system(planner, configured),
        [{'name':'exposure','bounds':[20.,25.],'step':5.,'targets':[{'path':['observations',0,'duration_s']}]}],
        tmp_path / 'system-design' / key, repair_limit=0)
    evaluated = search(DecisionCodec(search.intent, search.decisions).decode([20.]))
    point = {'schedule':evaluated.schedule.name, 'objectives':evaluated.objectives,
             'objective_units':evaluated.objective_units}
    _, _, sha = search.candidate(point)
    result = OptimizationResult(name='one-computed-point',mode='pareto',
        results={'front':[{**point,'candidate_sha256':sha}]},provenance={'system_design':{'directory':key}})
    definition.steps = {'changed':{'operation':'unknown','obj':'@execution'}}
    selected = planner.run_task(result,task='select_experiment_design',index=0)
    restored = planner.project.get_item(selected.data['workflow_ref'])
    assert restored.name != definition.name and 'analysis' in restored.steps
    assert definition.steps == {'changed':{'operation':'unknown','obj':'@execution'}}
    repeated = planner.run_task(selected,task='evaluate_experiment_system',repair_limit=0)
    assert repeated.feasible and repeated.provenance['system_workflow']['status'] == 'COMPLETE'
