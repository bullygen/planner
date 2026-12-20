"""Training §40: MSB/JSON/journal с малыми подставными результатами, без расчётов."""

import json

import pytest
from msb_arch import RequestJournal

from planner import MissionPlanner
from planner.domain import DatasetManifest, TeacherPlans, TrainingInstances
from planner.errors import PlannerError
from planner.plugins.training.graph_transformer.workflow.pipelines import dataset_pipeline
from tests.fixtures.training_workflow import OPERATIONS, workflow as workflow


def test_saved_json_uses_public_msb_resolution_and_preserves_options(workflow):
    planner, source, calls = workflow
    before = source.to_dict()
    steps = json.loads(json.dumps(dataset_pipeline(source.config, source=source.name)))
    result = planner.pipeline(steps).output
    assert isinstance(result, DatasetManifest)
    assert [name for name, _ in calls] == OPERATIONS
    assert [options for _, options in calls] == [source.config[key] for key in
        ("generation", "teacher", "perturbations", "selection", "simulation", "science", "dataset")]
    assert source.to_dict() == before
    journal = json.loads(planner.journal.path.read_text())
    assert [row['operation'] for row in journal] == ['inspect', *OPERATIONS]
    assert all(row['status'] for row in journal)
    # Повторяется прочитанный JSON, промежуточные сущности имеют прежние hashes.
    project_before = planner.project.to_dict()
    assert planner.pipeline(steps).output.to_dict() == result.to_dict()
    assert planner.project.to_dict() == project_before


def test_dataset_python_entry_accepts_unstored_source(workflow):
    planner, source, calls = workflow
    detached = source.clone(); detached.name = "detached"
    result = planner.dataset(detached)
    assert isinstance(result, DatasetManifest)
    assert [name for name, _ in calls] == OPERATIONS
    assert detached.name not in {item.name for item in planner.project.get_items()}


@pytest.mark.parametrize('restarts', [0, 1.0])
@pytest.mark.parametrize('entry', ['solve_teacher', 'dataset', 'pipeline'])
def test_invalid_restarts_rejected_before_generating_instances(workflow, restarts, entry):
    planner, source, calls = workflow
    source.config['teacher']['restarts'] = restarts
    with pytest.raises(PlannerError, match='TEACHER_CONFIG_INVALID'):
        if entry == 'pipeline':
            dataset_pipeline(source.config, source=source.name)
        elif entry == 'dataset':
            planner.validate_request(entry, source)
        else:
            planner.validate_request(entry, TrainingInstances(name='instances'), source.config['teacher'])
    assert calls == []


@pytest.mark.parametrize("section", ["generation", "teacher", "perturbations", "selection", "simulation", "science", "dataset"])
def test_stage_configuration_cannot_redirect_pipeline(workflow, section):
    planner, source, calls = workflow
    reserved = ("after", "attributes", "method", "obj", "operation")
    source.config[section].update(dict.fromkeys(reserved, "injected"))
    with pytest.raises(Exception, match="TRAINING_PIPELINE_CONFIG_INVALID") as error:
        planner.dataset(source)
    assert f"{section}: неизвестные поля {list(reserved)}" in str(error.value)
    assert calls == []


@pytest.mark.parametrize("section,value", [("dataset", None), ("teacher", {}), ("selection", []),
                                            ("perturbations", {"per_plan": 0})])
def test_invalid_late_configuration_fails_before_generation(workflow, section, value):
    planner, source, calls = workflow
    source.config[section] = value
    with pytest.raises(Exception, match="TRAINING_PIPELINE_CONFIG_INVALID"):
        planner.dataset(source)
    assert not calls


@pytest.mark.parametrize('function,operation,failed,completed', [
    ('simulate_batch', 'simulate_training', ['simulated', 'evaluated', 'dataset'], 4),
    ('run_science_batch', 'run_science_generator', ['evaluated', 'dataset'], 5)])
def test_stage_failure_skips_dependents_and_preserves_completed_results(workflow, monkeypatch, function, operation, failed, completed):
    from planner.plugins.training.graph_transformer.data.batches import rollouts as evaluation
    planner, source, calls = workflow
    def fail(*args, **kwargs):
        raise RuntimeError("fixture simulation failure")
    monkeypatch.setattr(evaluation, function, fail)
    result = planner.pipeline(dataset_pipeline(source.config, source=source.name), raise_on_error=False)
    assert result.failed == failed
    assert "skip" in result["dataset"]["error"].lower()
    assert [name for name, _ in calls] == OPERATIONS[:completed]
    assert any(isinstance(item, TeacherPlans) for item in planner.project.get_items())
    assert not any(isinstance(item, DatasetManifest) for item in planner.project.get_items())
    journal = json.loads(planner.journal.path.read_text())
    assert journal[-1]['operation'] == operation and journal[-1]['status'] is False


def test_public_journal_replays_stages_after_project_reopen(workflow, tmp_path):
    planner, source, calls = workflow
    store = planner.artifact_store
    store.save(planner.project.name, planner.project)
    before = store.open(planner.project.name)
    planner.pipeline(dataset_pipeline(source.config, source=source.name))
    expected = planner.project.to_dict()
    entries = json.loads(planner.journal.path.read_text())
    restarted = MissionPlanner(before, artifact_store=store, run_directory=tmp_path / "replay")
    calls.clear()
    # MSB разрешает пути объектов до DAG: каждое последующее input создаётся
    # предыдущей записью. Это тот же публичный порядок, что в app.replay_run.
    for entry in entries:
        result = restarted.replay(RequestJournal.from_entries([entry], fingerprints=True))
        assert not result.failed
    assert [name for name, _ in calls] == OPERATIONS
    assert restarted.project.to_dict() == expected


@pytest.mark.parametrize('role', ['l1', 'l2'])
@pytest.mark.parametrize('outcome', ['passed', 'failed', 'error'])
def test_complete_pipeline_passes_produced_dataset_to_benchmark(workflow, monkeypatch, tmp_path, role, outcome):
    """Настоящие DAG/register/gates/replay; только расчётные стадии подставлены."""
    from planner.domain import ModelRegistryEntry, TrainingRun
    from planner.plugins.training.core.storage import publish_json
    from planner.plugins.training.graph_transformer.data import episodes
    from planner.plugins.training.graph_transformer.evaluation import production_comparison
    from planner.plugins.training.graph_transformer.learning import trainer as learning
    from planner.plugins.training.graph_transformer.model.contracts import build_model_contract
    from planner.plugins.training.graph_transformer.workflow import results
    from tests.fixtures.benchmark import benchmark_for_training
    from tests.fixtures.training import contract_inputs
    planner, source, calls = workflow
    manifest, config, arguments = contract_inputs()
    weights = planner.artifact_store.put_artifact(planner.project.name, b'opaque workflow fixture', role='model-weights')
    contract = build_model_contract(manifest, **{**arguments, 'weights_sha256': weights.sha256})
    run = TrainingRun(name='literal-run', state='COMPLETE', config=config, dataset_manifest=manifest,
        metrics={'history': [{'epoch': 1, 'stage': 'gds_imitation_pretrain', 'train': {'label_counts': {'policy': 1}}}]},
        artifacts=[weights, publish_json(planner, 'model-contract', contract), publish_json(planner, 'dataset-manifest', manifest)])
    def build(context, plans, **options):
        calls.append(('build_dataset', options))
        return DatasetManifest(name='dataset', manifest=manifest, artifacts=run.artifacts[-1:])
    def train(context, dataset, settings):
        assert dataset.manifest == manifest and settings == config
        calls.append(('train', {}))
        return run.clone()
    def compare(context, entry, dataset, settings):
        assert entry.state == 'EXPERIMENTAL' and dataset.manifest == manifest
        assert context.project.get_item(dataset.name).to_dict() == dataset.to_dict()
        assert not any(isinstance(item, ModelRegistryEntry) for item in context.project.get_items())
        assert settings == {'role': role}
        calls.append(('benchmark', {}))
        if outcome == 'error':
            raise RuntimeError('literal benchmark failure')
        return benchmark_for_training(context, run, role=role, passed=outcome == 'passed')
    monkeypatch.setattr(episodes, 'build_dataset', build)
    monkeypatch.setattr(learning, 'train_model', train)
    monkeypatch.setattr(results, 'attach_training_result', lambda context, obj: obj)
    monkeypatch.setattr(production_comparison, 'benchmark_model', compare)
    steps = dataset_pipeline(source.config, source=source.name)
    steps.update(training={'operation': 'train', 'obj': '@dataset', 'configuration': config},
                 comparison={'operation': 'benchmark', 'obj': '@training', 'dataset': '@dataset', 'configuration': {'role': role}},
                 registry={'operation': 'register_model', 'obj': '@training', 'benchmarks': ['@comparison']})
    store = planner.artifact_store
    store.save(planner.project.name, planner.project)
    before = store.open(planner.project.name)
    result = planner.pipeline(json.loads(json.dumps(steps)), raise_on_error=False)
    assert [name for name, _ in calls] == [*OPERATIONS, 'train', 'benchmark']
    assert result.failed == ({'passed': [], 'failed': ['registry'], 'error': ['comparison', 'registry']}[outcome])
    entries = [item for item in planner.project.get_items() if isinstance(item, ModelRegistryEntry)]
    if outcome != 'passed':
        assert not entries
        if outcome == 'failed':
            assert '0695_MODEL_BENCHMARK_FAILED' in result['registry']['error']
        return
    assert len(entries) == 1 and entries[0].state == 'EXPERIMENTAL'
    assert set(result.output.benchmark['roles']) == {role}
    journal = json.loads(planner.journal.path.read_text())
    assert [row['operation'] for row in journal][-3:] == ['train', 'benchmark', 'register_model']
    # Весь публичный журнал, включая benchmark, register, на исходном snapshot.
    expected = planner.project.to_dict()
    restarted = MissionPlanner(before, artifact_store=store, run_directory=tmp_path/'complete-replay')
    calls.clear()
    for row in journal:
        replayed = restarted.replay(RequestJournal.from_entries([row], fingerprints=True))
        assert not replayed.failed
    actual = restarted.project.to_dict()
    if actual != expected:
        (tmp_path/'expected.json').write_text(json.dumps(expected, indent=2))
        (tmp_path/'actual.json').write_text(json.dumps(actual, indent=2))
        print('Replay difference artifacts:', tmp_path)
    assert actual == expected
    assert [name for name, _ in calls] == [*OPERATIONS, 'train', 'benchmark']


@pytest.mark.parametrize("section,field", [("simulation", "operation"), ("science", "operation"), ("dataset", "obj")])
def test_aggregation_rejects_redirect_before_collecting_plans(workflow, section, field):
    planner, _, calls = workflow
    settings = {"simulation": {}, "science": {}, "dataset": {}}
    settings[section][field] = "injected"
    with pytest.raises(Exception, match="TRAINING_PIPELINE_CONFIG_INVALID"):
        planner.dataset_aggregation(DatasetManifest(name="base"), instances="not-read", models=[], configuration={}, **settings)
    assert not calls


def test_msb_catalogue_retains_typed_stage_handlers(workflow):
    planner, _, _ = workflow
    methods = planner.get_catalogue()['operations']
    assert methods['solve_teacher']['traininginstances']['accepts'] == ['physical_checks', 'restarts']
    for operation in OPERATIONS[2:]:
        assert methods[operation]['teacherplans']['calls'] == ['keep']
    assert set(methods['dataset_aggregation']['datasetmanifest']['accepts']) == {
        'configuration', 'dataset', 'instances', 'models', 'science', 'simulation'}
