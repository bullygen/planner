"""Training §40: MSB/JSON/journal с малыми подставными результатами, без расчётов."""

import json
from copy import deepcopy

import pytest
from msb_arch import RequestJournal

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import DatasetManifest, ScenarioGeneratorConfig, TeacherPlans, TrainingInstances
from mission_planner.plugins.training.graph_transformer.workflow.pipelines import dataset_pipeline
from mission_planner.storage.local_project_store import ProjectStore

OPERATIONS = ["generate_training_instances", "solve_teacher", "perturb_plans",
              "select_simulation_batch", "simulate_training", "run_science_generator", "build_dataset"]


def configuration():
    return {"generation": {"families": [], "max_instances": 1},
            "teacher": {"restarts": 2, "physical_checks": False},
            "perturbations": {"per_plan": 0, "seed": 7, "move_slots": 1},
            "selection": {"max_rollouts": 0, "per_instance": 0},
            "simulation": {"workers": 1, "diagnostic_every": 0},
            "science": {"enabled": False, "workers": 1},
            "dataset": {"max_pairs_per_instance": 0}}


@pytest.fixture
def workflow(tmp_path, monkeypatch):
    from mission_planner.plugins.training.graph_transformer.data import episodes
    from mission_planner.plugins.training.graph_transformer.data import production as dataset
    from mission_planner.plugins.training.graph_transformer.data import rollouts as evaluation
    store = ProjectStore(tmp_path / "data")
    project = store.create("workflow")
    source = ScenarioGeneratorConfig(name="fixture-source", config=configuration())
    project.add_item(source)
    planner = MissionPlanner(project, artifact_store=store, run_directory=tmp_path / "run",
                             journal_path=tmp_path / "run" / "journal.json")
    reference = store.put_artifact(project.name, b'[]', role="fixture-instances", media_type="application/json")
    calls = []
    def generate(_planner, settings):
        calls.append((OPERATIONS[0], deepcopy(settings)))
        return TrainingInstances(name="instances", configuration=settings, artifacts=[reference])
    def stage(operation):
        def execute(_planner, obj, **settings):
            if operation == "solve_teacher":
                assert isinstance(obj, TrainingInstances)
            else:
                assert isinstance(obj, TeacherPlans)
            calls.append((operation, deepcopy(settings)))
            if operation == "build_dataset":
                return DatasetManifest(name="dataset", manifest={"fixture": True}, artifacts=[reference])
            return TeacherPlans(name=operation, instances_ref=reference, configuration={"stage": operation, **settings})
        return execute
    monkeypatch.setattr(dataset, "generate_instances", generate)
    for name, operation in (("solve_teacher", "solve_teacher"), ("perturb_plans", "perturb_plans"),
                            ("select_simulation_batch", "select_simulation_batch")):
        monkeypatch.setattr(dataset, name, stage(operation))
    monkeypatch.setattr(evaluation, "simulate_batch", stage("simulate_training"))
    monkeypatch.setattr(evaluation, "run_science_batch", stage("run_science_generator"))
    monkeypatch.setattr(episodes, "build_dataset", stage("build_dataset"))
    return planner, project.get_item(source.name), calls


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


@pytest.mark.parametrize("section", ["teacher", "perturbations", "selection", "simulation", "science", "dataset"])
@pytest.mark.parametrize("field", ["operation", "obj", "method", "after", "attributes"])
def test_stage_configuration_cannot_redirect_pipeline(workflow, section, field):
    planner, source, calls = workflow
    source.config[section][field] = "injected"
    with pytest.raises(Exception, match="TRAINING_PIPELINE_CONFIG_INVALID"):
        planner.dataset(source)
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
    from mission_planner.plugins.training.graph_transformer.data import rollouts as evaluation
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


def test_saved_run_replay_streams_artifacts_into_target_only(workflow, monkeypatch):
    from mission_planner.app import replay
    from mission_planner.plugins.training.core.storage import iter_records, publish_records
    from mission_planner.plugins.training.graph_transformer.data import episodes
    from mission_planner.storage.local_project_store import atomic_json, file_digest
    planner, source, calls = workflow
    store = planner.artifact_store
    # Подставная стадия проверяет настоящий streaming CAS, не генерирует данные.
    def build(context, obj, **options):
        reference, count = publish_records(context, "fixture-records", iter([{"sample": 1}]))
        assert list(iter_records(context, reference)) == [{"sample": 1}]
        return DatasetManifest(name="dataset", manifest={"count": count}, artifacts=[reference])
    monkeypatch.setattr(episodes, "build_dataset", build)
    directory = store.project_path(planner.project.name) / "runs" / "saved"
    directory.mkdir()
    atomic_json(directory / "input-project.json", planner.project.to_dict())
    planner.pipeline(dataset_pipeline(source.config, source=source.name))
    atomic_json(directory / "output-project.json", planner.project.to_dict())
    atomic_json(directory / "journal.json", json.loads(planner.journal.path.read_text()))
    from mission_planner.app.compute_budget import resolve_limits
    limits = resolve_limits({'cpu_count': 1, 'rss_bytes': 256 * 1024**2, 'wall_time_s': 30.,
                             'cpu_time_s': 30., 'simulator_calls': 0}, data_root=store.root)
    atomic_json(directory / "manifest.json", {"versions": {"fixture": True},
        "pipeline": {"compute_budget": limits},
        "journal_sha256": file_digest(directory / "journal.json")})
    store.save(planner.project.name, planner.project)
    before = store.open(planner.project.name).to_dict()
    paths = {str(path.relative_to(store.project_path(planner.project.name))): file_digest(path)
             for path in store.project_path(planner.project.name).rglob("*") if path.is_file()}
    monkeypatch.setattr(replay, "software_manifest", lambda **kwargs: {"fixture": True})
    report = replay.replay_run(store, planner.project.name, "saved", "reproduced")
    assert report['same_output'] and not report['failed_steps'] and not report['versions_changed']
    assert store.open(planner.project.name).to_dict() == before
    after = {str(path.relative_to(store.project_path(planner.project.name))): file_digest(path)
             for path in store.project_path(planner.project.name).rglob("*") if path.is_file()}
    assert after == paths


def test_training_stages_are_claimed_only_by_trainer(workflow):
    from mission_planner.app.job_manager import JobManager
    from mission_planner.domain import EngineProfile, PipelineDefinition
    planner, source, calls = workflow
    for operation in [*OPERATIONS, "dataset", "train", "benchmark", "register_model", "promote_model"]:
        assert planner.operation_catalogue.resolve(operation, {}).execution_kind == 'trainer'
    # The queue still validates input types; use a real, portable training graph.
    flow = PipelineDefinition(name='queue-proof', profile=EngineProfile(name='explicit'),
        steps={'read': {'operation': 'inspect', 'obj': None, 'get_name': {}}})
    planner.project.add_item(flow)
    store = planner.artifact_store
    store.save(planner.project.name, planner.project)
    jobs = JobManager(store, plugins=planner.registry.application_plugins())
    job = jobs.enqueue(planner.project.name, 'run_training_pipeline', flow.name, {}, 'fixture', planner.project.fingerprint())
    assert jobs.claim(kind='worker', job_id=job['id']) is None
    assert jobs.claim(kind='trainer', job_id=job['id'])['id'] == job['id']
    assert not calls


@pytest.mark.parametrize('role', ['l1', 'l2'])
@pytest.mark.parametrize('outcome', ['passed', 'failed', 'error'])
def test_complete_pipeline_passes_produced_dataset_to_benchmark(workflow, monkeypatch, tmp_path, role, outcome):
    """Настоящие DAG/register/gates/replay; только расчётные стадии подставлены."""
    from mission_planner.domain import ModelRegistryEntry, TrainingRun
    from mission_planner.plugins.training.core.storage import publish_json
    from mission_planner.plugins.training.graph_transformer.data import episodes
    from mission_planner.plugins.training.graph_transformer.evaluation import benchmark, outer_benchmark
    from mission_planner.plugins.training.graph_transformer.learning import trainer as learning
    from mission_planner.plugins.training.graph_transformer.model.contracts import build_model_contract
    from mission_planner.plugins.training.graph_transformer.workflow import results
    from mission_planner.plugins.training.graph_transformer.workflow.pipelines import training_pipeline
    from training.graph_transformer.evaluation.benchmark_fixtures import benchmark_for_training
    from training.graph_transformer.model.test_model_contract import contract_inputs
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
    monkeypatch.setattr(benchmark, 'benchmark_model', compare)
    monkeypatch.setattr(outer_benchmark, 'benchmark_outer', compare)
    steps = training_pipeline(source.config, source=source.name, training=config, benchmark={'role': role})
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
            assert 'MODEL_BENCHMARK_FAILED' in result['registry']['error']
        return
    assert len(entries) == 1 and entries[0].state == 'EXPERIMENTAL'
    assert set(result.output.benchmark['roles']) == {role}
    journal = json.loads(planner.journal.path.read_text())
    assert [row['operation'] for row in journal][-3:] == ['train', 'benchmark', 'register_model']
    # Весь публичный журнал, включая benchmark → register, на исходном snapshot.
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
