"""Training §40: MSB/JSON/journal с малыми подставными результатами, без расчётов."""

import json

from planner.domain import DatasetManifest
from planner.plugins.training.graph_transformer.workflow.pipelines import dataset_pipeline
from tests.fixtures.training_workflow import OPERATIONS, workflow as workflow


def test_saved_run_replay_streams_artifacts_into_target_only(workflow, monkeypatch):
    from planner.runtime.runs import replay
    from planner.plugins.training.core.storage import iter_records, publish_records
    from planner.plugins.training.graph_transformer.data import episodes
    from planner.storage.local_project_store import atomic_json, file_digest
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
    from aps_app.jobs.compute_budget import resolve_limits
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
    from aps_app.jobs.job_manager import JobManager
    from planner.domain import EngineProfile, PipelineDefinition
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
