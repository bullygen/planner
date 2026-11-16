"""Training §47: запрет смены версий до подставных вычислений и чтения кэша."""

from copy import deepcopy

import pytest

from mission_planner.domain import ScenarioGeneratorConfig
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import by_role, iter_records, read_json
from mission_planner.plugins.training.graph_transformer.data import rollouts as evaluation
from mission_planner.plugins.training.graph_transformer.data.episodes import episode_record
from mission_planner.plugins.training.graph_transformer.data.instance_contract import (
    read_instance,
    restore_intent,
)
from mission_planner.plugins.training.graph_transformer.data.version_policy import (
    VersionGate,
    capture_policy,
    validate_policy,
)
from mission_planner.plugins.training.graph_transformer.environment.registry import training_domain
from mission_planner.plugins.training.graph_transformer.metrics.rollout_provenance import passport
from mission_planner.storage.local_project_store import digest
from training.graph_transformer.data.test_dataset_manifest import manifest_factory
from training.graph_transformer.data.test_training_evaluation_contract import ready_evaluation
from training.graph_transformer.data.test_training_instance_contract import LaboratoryDomain, input_factory
from training.graph_transformer.environment.test_training_teacher_contract import teacher_fixture
from training.graph_transformer.workflow.test_training_active_learning import collect
from training.graph_transformer.workflow.test_training_workflow_contract import workflow


def fixture_policy(data):
    """Закрепить фактические тестовые factories, без вызова их методов расчёта."""
    registry = evaluation._registry(data.planner)
    adapter = training_domain('laboratory', plugins=data.planner.registry.application_plugins())
    return {'mode': 'pinned', 'adapters': {'laboratory': digest(passport(adapter))},
            'engines': {kind: {engine.spec.plugin_id: digest(passport(engine))}
                        for (kind, _), engine in registry.engines.items()}}


@pytest.mark.parametrize('kind,change', [('twin', 'version'), ('twin', 'inputs'),
    ('observation', 'version'), ('observation', 'inputs'), ('science', 'version'), ('science', 'inputs')])
def test_pinned_actual_factory_blocks_changes_before_calls_even_with_cache(ready_evaluation, kind, change):
    data = ready_evaluation
    data.selected.configuration['version_policy'] = fixture_policy(data)
    simulated = evaluation.simulate_batch(data.planner, data.selected)
    evaluated = evaluation.run_science_batch(data.planner, simulated)
    before = deepcopy(data.calls)
    assert evaluation.simulate_batch(data.planner, data.selected).to_dict() == simulated.to_dict()
    assert evaluation.run_science_batch(data.planner, simulated).to_dict() == evaluated.to_dict()
    target = data.engine_versions if change == 'version' else data.engine_inputs
    target[kind] = 'different'
    with pytest.raises(PlannerError, match='PROVENANCE_INPUT_CHANGED') as caught:
        if kind == 'twin':
            evaluation.simulate_batch(data.planner, data.selected)
        else:
            evaluation.run_science_batch(data.planner, simulated)
    assert caught.value.details['reason'] == 'training_version_policy'
    assert data.calls == before


@pytest.mark.parametrize('change', ['missing_engine', 'missing_adapter', 'adapter_version', 'software'])
def test_pins_fail_before_first_l3_without_physical_failure_label(ready_evaluation, monkeypatch, change):
    data = ready_evaluation
    policy = fixture_policy(data)
    if change == 'missing_engine': del policy['engines']['twin']
    elif change == 'missing_adapter': policy['adapters'] = {'another-instrument': '0' * 64}
    elif change == 'adapter_version': monkeypatch.setattr(LaboratoryDomain, 'VERSION', 'unexpected')
    else: policy['software_sha256'] = '0' * 64
    data.selected.configuration['version_policy'] = policy
    with pytest.raises(PlannerError, match='PROVENANCE_INPUT_CHANGED'):
        evaluation.simulate_batch(data.planner, data.selected)
    assert data.calls == []
    assert not list((data.planner.run_directory / 'simulation-checkpoints').glob('*.json'))


def test_saved_l3_from_other_version_is_rejected_before_l4(ready_evaluation):
    data = ready_evaluation
    old = evaluation.simulate_batch(data.planner, data.selected)
    data.engine_versions['twin'] = 'new-release'
    old.configuration['version_policy'] = fixture_policy(data)
    before = deepcopy(data.calls)
    with pytest.raises(PlannerError, match='PROVENANCE_INPUT_CHANGED'):
        evaluation.run_science_batch(data.planner, old)
    assert data.calls == before


def test_policy_and_mix_reach_actual_episode_builder_and_keep_negative_label(ready_evaluation, monkeypatch):
    from mission_planner.plugins.training.graph_transformer.data import episodes
    from mission_planner.plugins.training.graph_transformer.data.production import select_simulation_batch
    data = ready_evaluation
    monkeypatch.setattr(episodes, 'episode_record', episode_record)
    policy = fixture_policy(data)
    data.selected.configuration['version_policy'] = policy
    source = select_simulation_batch(data.planner, data.selected, max_rollouts=2, per_instance=2,
        sampling_mix={'REFERENCE_SOLVER': {'dataset': 1, 'simulation': 1}})
    data.success = False
    simulated = data.planner.simulate_training(source)
    evaluated = data.planner.run_science_generator(simulated)
    result = data.planner.build_dataset(evaluated)
    assert result.manifest['episode_count'] == 1 and result.manifest['prefix_count'] == 3
    assert result.manifest['sampling_policy']['version_policy'] == policy
    row = next(iter_records(data.planner, by_role(result, 'episodes-index')))
    assert read_json(data.planner, row['reference'])['simulation_success'] is False
    assert [call[0] for call in data.calls] == ['twin', 'observation', 'science']
    evaluated = evaluated.clone()
    evaluated.configuration['version_policy']['engines']['twin']['fixture-twin'] = '0' * 64
    with pytest.raises(Exception, match='PROVENANCE_INPUT_CHANGED'):
        data.planner.build_dataset(evaluated)


def test_nested_rollout_gate_stops_unpinned_engine_before_invocation(ready_evaluation):
    from mission_planner.plugins.training.graph_transformer.data.production import restore_plan
    from mission_planner.plugins.training.graph_transformer.metrics.rollout_records import RolloutRecorder
    data = ready_evaluation
    policy = fixture_policy(data)
    row = next(iter_records(data.planner, by_role(data.selected, 'plans-index')))
    plan_record = read_json(data.planner, row['reference'])
    _, _, schedule = restore_plan(data.planner, plan_record)
    source = {'instance_hash': plan_record['instance_ref']['sha256'], 'instance_ref': plan_record['instance_ref']}
    recorder = RolloutRecorder(data.planner, source, evaluation.BatchControl(data.planner),
        split='train', version_gate=VersionGate(policy))
    data.engine_inputs['twin'] = 'changed-after-preflight'
    twin = evaluation._registry(data.planner).resolve('twin', schedule.scenario)
    with recorder:
        with pytest.raises(PlannerError, match='PROVENANCE_INPUT_CHANGED'):
            with recorder.open(schedule, 42, {'phase': 'fixture'}) as call:
                call.call(twin, 'simulate_nominal', schedule, 42)
    assert data.calls == [] and recorder.twin_calls == 0
    saved = next(iter_records(data.planner, recorder.reference))
    assert read_json(data.planner, saved['reference'])['error']['code'] == 'PROVENANCE_INPUT_CHANGED'


def test_teacher_policy_precedes_cache_and_is_inherited(teacher_fixture):
    data = teacher_fixture
    source = data.instances()
    source.configuration['version_policy'] = capture_policy(data.planner, [data.intent])
    result = data.planner.solve_teacher(source, restarts=2)
    assert result.configuration['version_policy'] == source.configuration['version_policy']
    data.engine.variant = 'changed'
    with pytest.raises(Exception, match='PROVENANCE_INPUT_CHANGED'):
        data.planner.solve_teacher(source, restarts=2)
    assert len(data.engine.calls) == 2


def test_on_policy_collection_preserves_pins_and_rejects_changed_teacher(collect):
    data = collect.data
    source = data.instances()
    source.configuration['version_policy'] = capture_policy(data.planner, [data.intent])
    result, _, _ = collect.run(instances=source)
    assert result.configuration['version_policy'] == source.configuration['version_policy']
    count = len(data.engine.calls)
    data.engine.variant = 'unapproved'
    with pytest.raises(PlannerError, match='PROVENANCE_INPUT_CHANGED'):
        collect.run(instances=source)
    assert len(data.engine.calls) == count


def test_generator_policy_saved_transferred_and_enforced_before_graph(input_factory, monkeypatch, tmp_path):
    planner, make = input_factory
    intent, _ = make()
    policy = capture_policy(planner, [intent])
    config = {'max_instances': 1, 'version_policy': policy, 'families': [{
        'family_id': 'literal', 'instances': 1, 'split': 'train', 'seed': 7, 'intent': intent.to_dict()}]}
    source = planner.configure(planner.project, entity=ScenarioGeneratorConfig(name='pinned-inputs', config={'generation': config}).to_dict())
    result = planner.generate_training_instances(source)
    assert result.configuration['version_policy'] == policy
    planner.artifact_store.save(planner.project.name, planner.project)
    archive = planner.artifact_store.export_bundle(planner.project.name, tmp_path / 'pins.tar.gz')
    imported = planner.artifact_store.import_bundle('pins-copy', archive)
    assert imported.get_item(source.name).config['generation']['version_policy'] == policy
    calls = []
    monkeypatch.setattr(LaboratoryDomain, 'build_graph', lambda *args: calls.append('graph'))
    planner.registry.get('twin', 'fixture-twin').spec.plugin_version = 'different'
    with pytest.raises(Exception, match='PROVENANCE_INPUT_CHANGED'):
        planner.generate_training_instances(source)
    assert calls == []


@pytest.mark.parametrize('policy', [{}, [], {'mode': 'latest'}, {'mode': 'record', 'engines': {}},
    {'mode': 'pinned'}, {'mode': 'pinned', 'adapters': {}, 'engines': {}},
    {'mode': 'pinned', 'adapters': {'x': 'A' * 64}, 'engines': {'twin': {'x': '0' * 64}}}])
def test_bad_policy_rejected_before_pipeline_generation(workflow, policy):
    planner, source, calls = workflow
    source.config['generation']['version_policy'] = policy
    with pytest.raises(Exception, match='TRAINING_VERSION_POLICY_INVALID'):
        planner.dataset(source)
    assert calls == []
