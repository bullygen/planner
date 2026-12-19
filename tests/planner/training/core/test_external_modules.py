"""Контракт внешнего L5: файлы, возобновление и независимая физическая проверка.

JSON-счётчик здесь проверяет передачу состояния, а не качество обучения.
Реальная архитектура проверяется отдельно в учебном внешнем пакете.
"""
import json

import pytest
from msb_arch.errors import HandlerError

from planner import MissionPlanner
from planner.domain import TrainingRun
from planner.errors import PlannerError
from planner.integration import Module, notebook_plugins
from planner.storage.local_project_store import ProjectStore, safe_path
from tests.fixtures.antenna import demo_intent
from tests.fixtures.training_external import PARAMETERS, predict, train


def setup(tmp_path, *, run=train, inference=predict, control=None):
    module = Module('external-learning-test', 'L5', run, ('antennaarray',),
                    parameters=PARAMETERS, predict=inference)
    store = ProjectStore(tmp_path / 'data')
    project = store.create('external-training')
    intent = demo_intent(scan_count=1)
    intent.scenario.config['training_module'] = module.name
    project.add_item(intent)
    store.save(project.name, project)
    planner = MissionPlanner(project, artifact_store=store, run_directory=tmp_path / 'run',
        plugins=notebook_plugins(module), control=control)
    return planner, intent, module


def test_train_load_propose_and_complete_resume(tmp_path):
    planner, intent, _ = setup(tmp_path)
    original = intent.to_dict()
    with pytest.raises(HandlerError, match='0435_EXTERNAL_CHECKPOINT_MISSING'):
        planner.train(intent, resume=True)
    model = planner.train(intent)
    assert isinstance(model, TrainingRun) and model.state == 'COMPLETE'
    assert model.metrics['steps'] == 3
    assert planner.train(intent, resume=True).to_dict() == model.to_dict()
    result = planner.propose(intent, model_entry=model, sandbox=True)
    assert result.feasible and result.science is None
    assert result.twin.success and result.objectives['scheduled_time'] == 20.
    assert result.provenance['external_model']['sandbox'] is True
    from planner.domain import PlanEvaluation
    evaluations = [item for item in planner.project.get_items()
                   if isinstance(item, PlanEvaluation) and item.name.startswith('evaluate-')]
    assert evaluations and all('external_model' not in item.provenance for item in evaluations)
    assert intent.to_dict() == original
    assert not list(planner.run_directory.glob('external-*'))


def test_external_predict_may_return_actions_with_the_declared_schedule_result(tmp_path):
    from planner.domain import Action, ScheduleCandidate
    def actions(source, context):
        goal = source.goals.get_items()[0]
        return [Action(name=goal.name, goal_id=goal.name, target_id=goal.target_id, kind=goal.kind,
                       start_s=60., duration_s=goal.duration_s, resources=goal.resources, parameters=goal.parameters)]
    planner, intent, _ = setup(tmp_path, inference=actions)
    model = planner.train(intent)
    result = planner.propose(intent, model_entry=model, sandbox=True)
    assert isinstance(result, ScheduleCandidate) and result.status == 'FEASIBLE'
    assert result.provenance['external_model']['sandbox'] is True


class Stop:
    stop_after = 1
    stopped = False

    def check(self):
        if self.stopped:
            raise PlannerError('JOB_CANCELLED', 'Contract cancellation')


def test_cancel_keeps_checkpoint_and_new_planner_resumes(tmp_path):
    planner, intent, module = setup(tmp_path, control=Stop())
    with pytest.raises(HandlerError, match='JOB_CANCELLED'):
        planner.train(intent)
    records = list(planner.artifact_store.project_path(planner.project.name).glob('external-training/*/checkpoint.json'))
    assert len(records) == 1
    assert json.loads(records[0].read_text())['metrics']['steps'] == 1
    resumed = MissionPlanner(planner.project, artifact_store=planner.artifact_store,
        run_directory=tmp_path / 'different-job', plugins=notebook_plugins(module))
    model = resumed.train(intent, resume=True)
    assert model.metrics['steps'] == 3 and model.state == 'COMPLETE'


def test_changed_parameters_do_not_reuse_checkpoint(tmp_path):
    planner, intent, _ = setup(tmp_path)
    planner.train(intent)
    with pytest.raises(HandlerError, match='EXTERNAL_CHECKPOINT_MISSING'):
        planner.train(intent, parameters={'steps': 4}, resume=True)


def test_older_weights_require_explicit_compatibility_and_cannot_resume(tmp_path, monkeypatch):
    from dataclasses import replace
    from planner.runtime.engines import functional_modules

    planner, intent, module = setup(tmp_path)
    identity = module.implementation()
    model = planner.train(intent)
    previous = identity['run']['source']
    original = functional_modules._function_identity
    monkeypatch.setattr(functional_modules, '_function_identity', lambda fn: dict(original(fn), source='a'*64))

    def reopen(*sources):
        updated = replace(module, compatible_weight_sources=sources)
        return MissionPlanner(planner.project, artifact_store=planner.artifact_store,
                              run_directory=tmp_path / 'reader', plugins=notebook_plugins(updated))

    with reopen('b'*64) as reader, pytest.raises(HandlerError, match='EXTERNAL_MODEL_INCOMPATIBLE'):
        reader.propose(intent, model_entry=model, sandbox=True)
    with reopen(previous) as reader:
        assert reader.propose(intent, model_entry=model, sandbox=True).feasible
        with pytest.raises(HandlerError, match='EXTERNAL_MODEL_INCOMPATIBLE'):
            reader.train(intent, initial_model=model)
        with pytest.raises(HandlerError, match='EXTERNAL_CHECKPOINT_MISSING'):
            reader.train(intent, resume=True)


def test_corrupted_weights_rejected_before_predict(tmp_path, monkeypatch):
    import shutil
    from pathlib import Path
    planner, intent, _ = setup(tmp_path)
    model = planner.train(intent)
    reference = next(ref for ref in model.artifacts if ref.role.startswith('external-state:'))
    copyfile = shutil.copyfile

    def corrupt_copy(source, destination, **kwargs):
        path = Path(copyfile(source, destination, **kwargs))
        if path.name == 'weights.json':
            path.write_bytes(path.read_bytes().replace(b'20.0', b'21.0'))
        return path

    with monkeypatch.context() as staging:
        staging.setattr(shutil, 'copyfile', corrupt_copy)
        with pytest.raises(HandlerError, match='EXTERNAL_MODEL_CORRUPTED'):
            planner.propose(intent, model_entry=model, sandbox=True)

    safe_path(planner.artifact_store.project_path(planner.project.name), reference.relative_path).write_text('{}')
    with pytest.raises(HandlerError, match='EXTERNAL_MODEL_CORRUPTED'):
        planner.propose(intent, model_entry=model, sandbox=True)


@pytest.mark.parametrize('field,value', [('state', 'PARTIAL'), ('metrics', {'steps': 100}),
                                       ('config', {'external_module': 'external-learning-test', 'parameters': {'steps': 100}})])
def test_training_record_cannot_change_published_contract(tmp_path, field, value):
    planner, intent, _ = setup(tmp_path)
    model = planner.train(intent).clone()
    setattr(model, field, value)
    with pytest.raises(HandlerError, match='EXTERNAL_MODEL_REQUIRED|EXTERNAL_MODEL_CORRUPTED'):
        planner.propose(intent, model_entry=model, sandbox=True)


def test_explicit_sandbox_and_parameter_schema(tmp_path):
    planner, intent, _ = setup(tmp_path)
    with pytest.raises(HandlerError, match='MODULE_PARAMETERS_INVALID'):
        planner.train(intent, parameters={'unknown': 2})
    model = planner.train(intent)
    with pytest.raises(HandlerError, match='EXTERNAL_MODEL_SANDBOX_REQUIRED'):
        planner.propose(intent, model_entry=model)


def forged_training(source, context):
    return TrainingRun(name='fake', state='COMPLETE')


def test_model_must_be_published_through_context(tmp_path):
    planner, intent, _ = setup(tmp_path, run=forged_training)
    with pytest.raises(HandlerError, match='EXTERNAL_MODEL_INVALID'):
        planner.train(intent)


def mutate_source(source, context):
    source.goals.get_items()[0].duration_s = 1
    return train(source, context)


def mutate_parameters(source, context):
    context.parameters['steps'] = 2
    return train(source, context)


@pytest.mark.parametrize('run', [mutate_source, mutate_parameters])
def test_mutation_not_published_as_checkpoint(tmp_path, run):
    planner, intent, _ = setup(tmp_path, run=run)
    before = intent.to_dict()
    with pytest.raises(HandlerError, match='EXTERNAL_SOURCE_CHANGED'):
        planner.train(intent)
    assert intent.to_dict() == before
    assert not list(planner.artifact_store.project_path(planner.project.name).glob('external-training/*/checkpoint.json'))


def test_external_transfer_pins_dataset_parent_and_independent_resume(tmp_path):
    from planner.domain import DataProduct
    def fit(source,context):
        parent=int(context.initial_files['weights'].read_text()) if context.initial_files else 0
        output=context.directory/'fit.txt'
        output.write_text(str(parent+context.training_data.data['value']))
        return context.model({'weights':output},metadata={'parent':parent},steps=1)
    planner,intent,_=setup(tmp_path,run=fit)
    first=DataProduct(name='first',format_id='test-values',data={'value':3})
    second=DataProduct(name='second',format_id='test-values',data={'value':5})
    planner.project.add_item(first)
    with planner:
        base=planner.train(intent,training_data=first.name)
        adapted=planner.train(intent,training_data=second,initial_model=base)
        scratch=planner.train(intent,training_data=second)
        def weights(run):
            ref=next(r for r in run.artifacts if r.role=='external-state:weights')
            return int(planner.artifact_store.read_artifact(planner.project.name,ref))
        assert [weights(r) for r in (base,scratch,adapted)]==[3,5,8]
        assert planner.train(intent,training_data=second,initial_model=base.name,resume=True).name==adapted.name
        changed=second.clone();changed.data['value']=9
        with pytest.raises(HandlerError,match='EXTERNAL_CHECKPOINT_MISSING'):
            planner.train(intent,training_data=changed,initial_model=base,resume=True)


def test_external_training_preflight_selects_engine_and_validates_without_running(tmp_path):
    planner, intent, module = setup(tmp_path)
    world = intent.clone()
    world.scenario.config['training_module'] = 'missing'
    world.scenario.config['module_parameters'] = {module.name: {'steps': 0}}
    before = world.to_dict()
    with pytest.raises(PlannerError, match='ENGINE_UNAVAILABLE'):
        planner.validate_request('train', world)
    with pytest.raises(PlannerError, match='ENGINE_UNAVAILABLE'):
        planner.validate_request('train', intent, {'module': 'missing'})
    with pytest.raises(PlannerError, match='MODULE_PARAMETERS_INVALID'):
        planner.validate_request('train', world, {'module': module.name})
    chosen = {'module': module.name, 'parameters': {'steps': 2}}
    assert planner.validate_request('train', world, chosen) == chosen
    assert world.to_dict() == before
    assert not (planner.artifact_store.project_path(planner.project.name) / 'external-training').exists()
    world.scenario.scenario = 'unsupported'
    with pytest.raises(PlannerError, match='ENGINE_SCENARIO_MISMATCH'):
        planner.validate_request('train', world, chosen)


def test_external_training_preflight_rejects_non_string_world_selection(tmp_path):
    planner, intent, module = setup(tmp_path)
    world = intent.clone()
    world.scenario.config['training_module'] = [module.name]
    with pytest.raises(PlannerError, match='MODULE_INVALID'):
        planner.validate_request('train', world)
    assert planner.validate_request('train', world, {'module': module.name})['module'] == module.name


def test_training_pipeline_preflight_checks_explicit_step_module(tmp_path):
    from planner.domain import EngineProfile, PipelineDefinition

    planner, intent, module = setup(tmp_path)
    graph = PipelineDefinition(name='training', profile=EngineProfile(name='explicit'), steps={
        'learn': {'operation': 'train', 'obj': '@world', 'module': 'missing'}})
    request = {'bindings': {'world': intent.name}}
    with pytest.raises(PlannerError, match='ENGINE_UNAVAILABLE'):
        planner.validate_request('run_training_pipeline', graph, request)
    graph.steps['learn']['module'] = module.name
    assert planner.validate_request('run_training_pipeline', graph, request) == request
