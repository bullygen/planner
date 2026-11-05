"""CAS roundtrip небольших данных: без GDS, SOAP и моделирования сценария."""

import pytest

from mission_planner.domain import ScienceEvaluation
from mission_planner.storage.local_project_store import ProjectStore
from mission_planner.storage.payloads import externalize, hydrate


def small_result(kind):
    """Только данные общего контракта; неизвестный прибор не запускает движки."""
    from mission_planner.domain import (BenchmarkRun, DynamicConstraintFeedback,
        EngineProfile, EnsembleResult, Goals, ScenarioSnapshot, ScheduleCandidate,
        SyntheticDataset, TwinRunResult)
    scenario = ScenarioSnapshot(name='laboratory', scenario='laboratory',
        epoch_utc='2026-01-01T00:00:00Z', horizon_s=1., time_quantum_s=1.,
        profile=EngineProfile(name='unused'))
    schedule = ScheduleCandidate(name='plan', scenario=scenario,
        goals=Goals(name='goals'), state_trace=[{'time_s': 0., 'sample': 2.}])
    feedback = DynamicConstraintFeedback(name='feedback',
        resource_profiles=[{'start_s': 0., 'end_s': 1., 'sample': 2.}])
    return {
        'ScheduleCandidate': schedule,
        'DynamicConstraintFeedback': feedback,
        'TwinRunResult': TwinRunResult(name='twin', schedule=schedule, success=True,
            feedback=feedback, telemetry=[{'time_s': 0., 'sample': 2.}]),
        'SyntheticDataset': SyntheticDataset(name='data', scenario=scenario,
            schedule_hash=schedule.fingerprint(), records=[{'sample': 2.}], arrays={'x': [2.]}),
        'ScienceEvaluation': ScienceEvaluation(name='science', inference={'values': [2.]}),
        'EnsembleResult': EnsembleResult(name='ensemble', schedule_hash=schedule.fingerprint(),
            samples=[{'sample': 2.}]),
        'BenchmarkRun': BenchmarkRun(name='benchmark', model_hash='a'*64,
            dataset_hash='b'*64, records=[{'sample': 2.}]),
    }[kind]


@pytest.mark.parametrize('kind', ['ScheduleCandidate', 'DynamicConstraintFeedback',
    'TwinRunResult', 'SyntheticDataset', 'ScienceEvaluation', 'EnsembleResult', 'BenchmarkRun'])
def test_reopen_loads_only_requested_result_and_its_nested_payloads(tmp_path, monkeypatch, kind):
    """Root открывается без blobs; materialize не читает соседний результат."""
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.storage.payloads import PAYLOAD_FIELDS
    store = ProjectStore(tmp_path)
    project = store.create('payload')
    item = small_result(kind)
    original = item.to_dict()
    reduced = externalize(item, store, project.name, threshold_bytes=1)
    assert item.to_dict() == original
    for field in PAYLOAD_FIELDS[kind]:
        assert not getattr(reduced, field)
        assert reduced.payload_refs[field].size_bytes > 0
    project.add_item(reduced)
    unrelated = externalize(ScienceEvaluation(name='unrelated', inference={'unused': [99.]}),
                            store, project.name, threshold_bytes=1)
    project.add_item(unrelated)
    store.save(project.name, project)

    reopened_store = ProjectStore(tmp_path)
    reads = []
    read = reopened_store.read_artifact
    def record(project_id, reference):
        reads.append(reference.sha256)
        return read(project_id, reference)
    monkeypatch.setattr(reopened_store, 'read_artifact', record)
    reopened = reopened_store.open(project.name)
    assert reads == []
    loaded = MissionPlanner(reopened, artifact_store=reopened_store).materialize(reopened.get_item(item.name))
    assert loaded.to_dict() == original
    assert reads and unrelated.payload_refs['inference'].sha256 not in reads
    assert reopened.get_item(item.name).to_dict() == reduced.to_dict()
    assert reopened.get_item('unrelated').inference == {}


@pytest.mark.parametrize('cached', [False, True])
def test_payload_streaming_roundtrip_keeps_source_and_nested_entities(tmp_path, cached):
    store = ProjectStore(tmp_path)
    project = store.create('payload')
    item = ScienceEvaluation(name='science', use_cache=cached,
                             inference={'covariance': [[1., .2], [.2, 2.]], 'label': 'тест'})
    project.add_item(item)
    before = project.to_dict()
    reduced = externalize(project, store, 'payload', threshold_bytes=1)
    assert project.to_dict() == before
    assert reduced.get_item('science').inference == {}
    assert reduced.get_item('science').payload_refs['inference'].role == 'ScienceEvaluation.inference'
    assert hydrate(reduced.get_item('science'), store, 'payload').to_dict() == item.to_dict()
    assert not list((store.project_path('payload') / 'tmp').glob('payload-*'))
    assert externalize(project, store, 'payload', threshold_bytes=10000).to_dict() == before


def test_payload_publish_failure_keeps_input_and_cleans_temporary(tmp_path, monkeypatch):
    store = ProjectStore(tmp_path)
    store.create('payload')
    item = ScienceEvaluation(name='science', inference={'values': [1., 2.]})
    before = item.to_dict()
    def fail(*args, **kwargs):
        raise OSError('disk unavailable')
    monkeypatch.setattr(store, 'put_artifact_file', fail)
    with pytest.raises(OSError, match='disk unavailable'):
        externalize(item, store, 'payload', threshold_bytes=1)
    assert item.to_dict() == before
    assert not list((store.project_path('payload') / 'tmp').glob('payload-*'))
