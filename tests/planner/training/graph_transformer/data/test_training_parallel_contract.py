"""Training §45: две одновременные заглушки и готовые записи, не нагрузка."""

import threading
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest
from planner.plugins.training.core.storage import by_role, iter_records, read_json
from planner.plugins.training.graph_transformer.data import episodes
from planner.plugins.training.graph_transformer.data import rollouts as evaluation
from tests.planner.training.graph_transformer.data.test_dataset_manifest import manifest_factory
from tests.planner.training.graph_transformer.data.test_training_evaluation_contract import ready_evaluation, rows

from tests.planner.training.graph_transformer.data.test_training_instance_contract import LaboratoryDomain

REAL_EPISODE_RECORD = episodes.episode_record


def test_parallel_queue_has_bounded_prefetch_and_preserves_source_order(monkeypatch):
    planner = NS(control=None, progress=None)
    control = evaluation.BatchControl(planner)
    release, prefetched, active_pair = threading.Event(), threading.Event(), threading.Event()
    guard, consumed, active, peak = threading.Lock(), [], 0, 0
    monkeypatch.setattr(evaluation, 'by_role', lambda *args: None)
    def source(*args):
        for value in range(6):
            consumed.append(value)
            if len(consumed) == 4: prefetched.set()
            yield value
    monkeypatch.setattr(evaluation, 'iter_records', source)
    def process(value):
        nonlocal active, peak
        with guard:
            active += 1; peak = max(peak, active)
            if active == 2: active_pair.set()
        try:
            assert release.wait(3), 'Main test did not release literal workers'
            return value
        finally:
            with guard: active -= 1
    with ThreadPoolExecutor(max_workers=1) as consumer:
        future = consumer.submit(lambda: list(evaluation._records(planner, None, 2, 'fixture', process, control)))
        try:
            assert prefetched.wait(3) and active_pair.wait(3)
            assert consumed == [0, 1, 2, 3] and peak == 2
        finally:
            release.set()
        assert future.result(timeout=3) == list(range(6))
    assert active == 0 and peak == 2 and not control.stopped.is_set()


def test_failure_stops_running_callbacks_and_preserves_original_error(monkeypatch):
    planner = NS(control=None, progress=None)
    control = evaluation.BatchControl(planner)
    second_started, callback_stopped = threading.Event(), threading.Event()
    monkeypatch.setattr(evaluation, 'by_role', lambda *args: None)
    monkeypatch.setattr(evaluation, 'iter_records', lambda *args: iter(range(4)))
    class OriginalFailure(RuntimeError): pass
    def process(value):
        if value == 0:
            assert second_started.wait(3)
            raise OriginalFailure('first worker failed')
        second_started.set()
        assert control.stopped.wait(3)
        assert control.cancelled()
        callback_stopped.set()
        control.check()
    with pytest.raises(OriginalFailure, match='first worker failed'):
        list(evaluation._records(planner, None, 2, 'fixture', process, control))
    assert callback_stopped.is_set() and control.stopped.is_set()


@pytest.mark.parametrize('mutation', ['scenario', 'action', 'preparation'])
def test_changed_worker_input_is_not_cached_or_published(ready_evaluation, monkeypatch, mutation):
    data = ready_evaluation
    source = rows(data, data.selected)
    original_records = [read_json(data.planner, row['reference']) for row in source]
    before = data.planner.project.to_dict()
    original = evaluation.invoke
    def invoke(component, record, method, schedule, seed, **kwargs):
        if mutation == 'scenario': schedule.scenario.config['changed_by_twin'] = True
        elif mutation == 'action': schedule.actions[0].duration_s += 1.
        return original(component, record, method, schedule, seed, **kwargs)
    monkeypatch.setattr(evaluation, 'invoke', invoke)
    if mutation == 'preparation':
        def prepare(self, planner, twin, intent, validations, label): intent.scenario.config['changed_by_adapter'] = True
        monkeypatch.setattr(LaboratoryDomain, 'prepare_rollout', prepare, raising=False)
    response = data.planner.simulate_training(data.selected, workers=2, raise_on_error=False)
    assert not response.ok and '0953_PROVENANCE_INPUT_CHANGED' in response.error
    assert data.planner.project.to_dict() == before
    assert [read_json(data.planner, row['reference']) for row in source] == original_records
    assert not list((data.planner.run_directory / 'simulation-checkpoints').glob('*.json'))


def test_physical_failures_survive_parallel_batch_and_manifest_counts(ready_evaluation, monkeypatch):
    data = ready_evaluation
    data.success = False
    monkeypatch.setattr(episodes, 'episode_record', REAL_EPISODE_RECORD)
    original, seen, barrier = evaluation.invoke, [], threading.Barrier(2, timeout=3)
    def invoke(component, record, method, schedule, seed, **kwargs):
        seen.append((id(component), id(schedule), id(schedule.scenario)))
        barrier.wait()
        return original(component, record, method, schedule, seed, **kwargs)
    monkeypatch.setattr(evaluation, 'invoke', invoke)
    simulated = data.planner.simulate_training(data.selected, workers=2)
    assert len(seen) == 2 and all(len({row[index] for row in seen}) == 2 for index in range(3))
    assert all(read_json(data.planner, row['evaluation_ref'])['status'] == 'simulation_failure' for row in rows(data, simulated))
    dataset = data.planner.build_dataset(simulated, max_pairs_per_instance=0)
    assert dataset.manifest['episode_count'] == dataset.manifest['expensive_rollout_count'] == 2
    assert dataset.manifest['statistics']['measured_by_split'] == {'train': 2}
    assert dataset.manifest['head_label_sources']['p_simulation_success']['counts'] == {'train': 2}
    assert all(read_json(data.planner, row['reference'])['simulation_success'] is False
               for row in iter_records(data.planner, by_role(dataset, 'episodes-index')))


def test_manifest_aggregation_failure_does_not_publish_partial_dataset(manifest_factory, monkeypatch):
    from planner.plugins.training.graph_transformer.workflow import aggregation
    planner, make = manifest_factory
    base, _ = make(unused=False)
    delta, _ = make(prefix='delta', splits=('train',), unused=False)
    before = deepcopy(planner.project.to_dict())
    original = aggregation.publish_json
    def fail(context, role, value):
        if role == 'dataset-manifest': raise OSError('fixture publication interrupted')
        return original(context, role, value)
    with monkeypatch.context() as patch:
        patch.setattr(aggregation, 'publish_json', fail)
        result = planner.merge_datasets(base, delta=delta, raise_on_error=False)
        assert not result.ok and 'fixture publication interrupted' in result.error
    assert planner.project.to_dict() == before
    for dataset in (base, delta):
        assert read_json(planner, by_role(dataset, 'dataset-manifest')) == dataset.manifest
    combined = planner.merge_datasets(base, delta=delta)
    assert combined.manifest['episode_count'] == base.manifest['episode_count'] + delta.manifest['episode_count']
    assert read_json(planner, by_role(combined, 'dataset-manifest')) == combined.manifest
    assert not list(planner.run_directory.glob('training-partitions-*.sqlite*'))

from tests.planner.training.graph_transformer.data.test_training_instance_contract import input_factory  # noqa: F401 - pytest fixture dependency
