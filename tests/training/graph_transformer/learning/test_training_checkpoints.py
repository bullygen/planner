"""Training §§28,44: готовые scalar states и подставные эпохи, без обучения.

Настоящие torch.save/load проверяют формат checkpoint на нескольких scalars.
PlannerNetwork, optimizer и run_epoch заменяются; backward/step/solver запрещены.
"""

import json
import weakref
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
import torch

from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import by_role, read_json
from mission_planner.plugins.training.graph_transformer.learning import checkpoints, optimization
from mission_planner.plugins.training.graph_transformer.learning import trainer as learning
from fixtures.training import smoke_training_configuration
from training.graph_transformer.data.test_dataset_manifest import manifest_factory


def literal_state(epoch, plan, losses):
    """Малый checkpoint без вычисления модели; значения state заданы явно."""
    history = [{'stage': plan[index], 'epoch': index + 1, 'train': {'label_counts': {'policy': 1}},
                'validation': {'loss': loss}} for index, loss in enumerate(losses[:epoch])]
    best, _ = checkpoints.history_selection(history, plan)
    return {'identity': 'a'*64, 'epoch_index': epoch, 'model': {'literal': torch.tensor([float(epoch)])},
            'optimizer': {'counter': epoch}, 'rng_cpu': torch.get_rng_state(), 'rng_cuda': [],
            'history': history, 'best': best}


@pytest.mark.parametrize('failure', ['best', 'resume', 'pointer'])
def test_interrupted_commit_preserves_both_previous_files_and_retry_prunes_orphans(tmp_path, monkeypatch, failure):
    plan = [learning.STAGES[0]]*3
    store = checkpoints.EpochCheckpoints(tmp_path, 'a'*64, plan)
    store.commit(literal_state(1, plan, [4.]))
    before = store.pointer.read_bytes()
    files = {p.name: p.read_bytes() for p in tmp_path.glob('*.pt')}
    original = checkpoints.atomic_checkpoint
    def save(path, value):
        if path.name.startswith(failure + '-'): raise OSError('injected tensor write failure')
        return original(path, value)
    def fail_pointer(*args):
        raise OSError('injected pointer commit failure')
    with monkeypatch.context() as patch:
        patch.setattr(checkpoints, 'atomic_checkpoint', save)
        if failure == 'pointer': patch.setattr(checkpoints, 'atomic_json', fail_pointer)
        with pytest.raises(OSError, match='injected'):
            store.commit(literal_state(2, plan, [4., 1.]))
    assert store.pointer.read_bytes() == before
    assert all((tmp_path/name).read_bytes() == data for name, data in files.items())
    restored = checkpoints.EpochCheckpoints(tmp_path, 'a'*64, plan)
    assert restored.load()['epoch_index'] == 1 and restored.selected['epoch'] == 1
    assert {p.name for p in tmp_path.glob('*.pt')} == files.keys()
    restored.commit(literal_state(2, plan, [4., 1.]))
    restored.commit(literal_state(3, plan, [4., 1., 2.]))
    assert restored.selected['epoch'] == 2
    assert restored.load()['epoch_index'] == 3
    assert len(list(tmp_path.glob('*.pt'))) == 2


def test_failed_first_commit_is_not_a_completed_epoch(tmp_path, monkeypatch):
    plan = [learning.STAGES[0]]
    store = checkpoints.EpochCheckpoints(tmp_path, 'a'*64, plan)
    with monkeypatch.context() as patch:
        def fail(*args): raise OSError('not committed')
        patch.setattr(checkpoints, 'atomic_json', fail)
        with pytest.raises(OSError): store.commit(literal_state(1, plan, [1.]))
    assert not store.pointer.exists() and list(tmp_path.glob('*.pt'))
    (tmp_path/'unrelated.txt').write_text('preserve')
    (tmp_path/'.checkpoint-killed').write_bytes(b'partial tensor file')
    (tmp_path/'.writing-killed').write_bytes(b'partial progress JSON')
    assert checkpoints.EpochCheckpoints(tmp_path, 'a'*64, plan).load() is None
    assert not list(tmp_path.glob('*.pt')) and (tmp_path/'unrelated.txt').read_text() == 'preserve'
    assert {path.name for path in tmp_path.iterdir()} == {'unrelated.txt'}


def test_atomic_tensor_write_keeps_old_file_on_serializer_error(tmp_path, monkeypatch):
    path = tmp_path/'fixture.pt'
    checkpoints.atomic_checkpoint(path, {'literal': torch.tensor([1.])})
    original = path.read_bytes()
    def broken(value, stream):
        stream.write(b'partial archive'); raise OSError('serializer failed')
    monkeypatch.setattr(torch, 'save', broken)
    with pytest.raises(OSError): checkpoints.atomic_checkpoint(path, {'literal': torch.tensor([2.])})
    assert path.read_bytes() == original and not list(tmp_path.glob('.checkpoint-*'))


@pytest.mark.parametrize('damage', ['selected_missing', 'selected_bytes', 'resume_bytes', 'traversal', 'symlink', 'identity'])
def test_corrupt_checkpoint_is_rejected_before_tensor_deserialization(tmp_path, monkeypatch, damage):
    store = checkpoints.EpochCheckpoints(tmp_path, 'a'*64, [learning.STAGES[0]])
    store.commit(literal_state(1, store.epoch_plan, [1.]))
    pointer = json.loads(store.pointer.read_text())
    selected = tmp_path/pointer['selected']['file']['path']
    if damage == 'selected_missing': selected.unlink()
    elif damage == 'selected_bytes': selected.write_bytes(b'x'*selected.stat().st_size)
    elif damage == 'resume_bytes': store.resume_path.write_bytes(b'x'*store.resume_path.stat().st_size)
    elif damage == 'traversal': pointer['selected']['file']['path'] = '../outside.pt'
    elif damage == 'symlink':
        target = tmp_path/'target'; selected.rename(target); selected.symlink_to(target)
    else: pointer['identity'] = 'b'*64
    store.pointer.write_text(json.dumps(pointer))
    def forbidden(*args, **kwargs): pytest.fail('Invalid reference reached torch.load')
    monkeypatch.setattr(torch, 'load', forbidden)
    with pytest.raises(PlannerError, match='TRAINING_RESUME_MISMATCH' if damage == 'identity' else 'TRAINING_CHECKPOINT_INVALID'):
        checkpoints.EpochCheckpoints(tmp_path, 'a'*64, store.epoch_plan).load()


@pytest.mark.parametrize('damage', ['selected_epoch', 'future_epoch', 'stage', 'nonfinite_loss', 'missing_optimizer'])
def test_inconsistent_metadata_is_rejected_even_if_file_hash_matches(tmp_path, damage):
    from mission_planner.storage.local_project_store import file_digest
    store = checkpoints.EpochCheckpoints(tmp_path, 'a'*64, [learning.STAGES[0]])
    store.commit(literal_state(1, store.epoch_plan, [1.]))
    state = torch.load(store.resume_path, weights_only=True)
    if damage == 'selected_epoch': state['selected']['epoch'] = 2
    elif damage == 'future_epoch': state['epoch_index'] = 2
    elif damage == 'stage': state['history'][0]['stage'] = learning.STAGES[1]
    elif damage == 'nonfinite_loss': state['history'][0]['validation']['loss'] = float('nan')
    else: state.pop('optimizer')
    checkpoints.atomic_checkpoint(store.resume_path, state)
    pointer = json.loads(store.pointer.read_text())
    pointer['resume'].update(sha256=file_digest(store.resume_path), size_bytes=store.resume_path.stat().st_size)
    store.pointer.write_text(json.dumps(pointer))
    with pytest.raises(PlannerError, match='TRAINING_CHECKPOINT_INVALID'): store.load()


@pytest.mark.parametrize('change,code', [
    ({'stages': []}, 'TRAINING_STAGE_ORDER'), ({'stages': 'imitation'}, 'TRAINING_STAGE_ORDER'),
    ({'stages': [{'name': learning.STAGES[1], 'epochs': 1}]}, 'TRAINING_STAGE_ORDER'),
    ({'stages': [{'name': learning.STAGES[0], 'epochs': 1, 'typo': True}]}, 'TRAINING_STAGE_ORDER'),
    *[({'stages': [{'name': learning.STAGES[0], 'epochs': value}]}, 'TRAINING_BUDGET') for value in [True, 1.5, '2', 0, 10001]],
    ({'max_training_steps': 1.5}, 'TRAINING_BUDGET'), ({'max_parameters': True}, 'TRAINING_BUDGET'),
    ({'cpu_threads': 257}, 'TRAINING_BUDGET'), ({'shuffle_buffer': 0}, 'TRAINING_BUDGET'),
    ({'seed': False}, 'TRAINING_CONFIG_INVALID'), ({'deterministic': 'false'}, 'TRAINING_CONFIG_INVALID')])
def test_invalid_stage_schedule_or_budget_is_not_coerced(change, code):
    configuration = {**smoke_training_configuration(), **change}
    with pytest.raises(PlannerError, match=code): optimization.training_schedule(configuration, learning.STAGES)


@pytest.mark.parametrize('stages', [[], list(learning.STAGES[:1]), list(learning.STAGES[:2]), list(reversed(learning.STAGES))])
def test_aggregation_cannot_skip_supervised_ranking_before_model_load(tmp_path, monkeypatch, stages):
    from mission_planner.plugins.training.graph_transformer.inference import engine as inference
    from mission_planner.plugins.training.graph_transformer.workflow import aggregation
    def forbidden(*args): pytest.fail('Unfinished supervised stages reached model loading')
    monkeypatch.setattr(inference, 'ModelBundle', forbidden)
    planner = NS(artifact_store=object(), run_directory=tmp_path)
    entry = NS(contract={'weights_sha256': 'a'*64, 'trained_stages': stages}, state='EXPERIMENTAL')
    with pytest.raises(PlannerError, match='TRAINING_STAGE_ORDER'):
        aggregation.collect_model_plans(planner, None, [entry], {})


@pytest.fixture
def scripted_trainer(manifest_factory, monkeypatch):
    """Штатный orchestrator получает готовые epochs; нет forward/backward/step."""
    from mission_planner.plugins.training.graph_transformer.data import episodes
    from mission_planner.plugins.training.graph_transformer.data.episode_contract import canonical_fields
    planner, make = manifest_factory
    original = episodes.episode_record
    def measured(context, row):
        episode = deepcopy(original(context, row))
        episode.update(simulation_success=False, evaluation_ref=row['reference'],
                       simulation_summary={'status': 'simulation_failure', 'full_native_calls': 0})
        return canonical_fields(episode, {'generator': {'plugin_version': 'fixture'}, 'generator_parameters': {},
            'actions': episode['plan']}, {'simulation_success': False, 'physical_outcome': {}})
    monkeypatch.setattr(episodes, 'episode_record', measured)
    dataset, _ = make(splits=('train', 'validation', 'test', 'ood_test'), unused=False)
    config = {**smoke_training_configuration(), 'cpu_threads': 1,
              'stages': [{'name': stage, 'epochs': 2} for stage in learning.STAGES]}
    class Model:
        def __init__(self, *args):
            self.value = 0.; self.shape = torch.zeros(1)
        def parameters(self): return iter([self.shape])
        def to(self, device): assert device == 'cpu'; return self
        def state_dict(self): return {'literal': torch.tensor([self.value])}
        def load_state_dict(self, state): self.value = float(state['literal'][0])
        def __call__(self, *args): pytest.fail('Forward forbidden')
    class Optimizer:
        def __init__(self): self.counter = 0
        def state_dict(self): return {'counter': self.counter}
        def load_state_dict(self, state): self.counter = state['counter']
        def step(self): pytest.fail('Optimizer step forbidden')
    calls = []
    def epoch(context, model, optimizer, dataset, manifest, config, limits, *, stage, split, epoch, seed, device):
        calls.append((stage, split, epoch, optimizer.counter))
        if split == 'train':
            model.value = float(epoch); optimizer.counter += 1
        labels = {'policy': 1} if stage == learning.STAGES[0] else {'duration_s': 1}
        loss = {1: 5., 2: 1., 3: 9., 4: 3., 5: 6., 6: 8.}[epoch]
        return {'loss': loss, 'samples': 1, 'label_counts': labels, 'literal_random': float(torch.rand(1)[0])}
    monkeypatch.setattr(learning, 'PlannerNetwork', Model)
    monkeypatch.setattr(learning, 'make_optimizer', lambda *args: Optimizer())
    monkeypatch.setattr(learning, 'run_epoch', epoch)
    return NS(planner=planner, dataset=dataset, config=config, calls=calls)


def test_all_supervised_stages_choose_last_stage_validation_and_completed_resume_skips_epochs(scripted_trainer, monkeypatch):
    data = scripted_trainer
    original = torch.load
    with monkeypatch.context() as patch:
        def forbidden(*args, **kwargs): pytest.fail('Fresh training must not reload selected weights')
        patch.setattr(torch, 'load', forbidden)
        run = learning.train_model(data.planner, data.dataset, data.config)
    assert [(s, split, epoch) for s, split, epoch, _ in data.calls] == [
        (stage, split, index + 1) for index, stage in enumerate([stage for stage in learning.STAGES for _ in range(2)])
        for split in ('train', 'validation')]
    contract = read_json(data.planner, by_role(run, 'model-contract'))
    assert contract['checkpoint_selection'] == {'split': 'validation', 'stage': learning.STAGES[2], 'epoch': 5}
    assert contract['head_label_sources']['policy']['train_label_count'] == 2
    assert contract['head_label_sources']['duration_s']['train_label_count'] == 3
    path = data.planner.artifact_store.project_path(data.planner.project.name)/by_role(run, 'model-weights').relative_path
    assert float(original(path, weights_only=True)['model']['literal'][0]) == 5.
    data.calls.clear(); loaded = []
    def load(path, **kwargs):
        assert Path(path).name.startswith('resume-') and kwargs == {'map_location': 'cpu', 'weights_only': True, 'mmap': True}
        state = original(path, **kwargs); loaded.append(weakref.ref(state['model']['literal']))
        return state
    monkeypatch.setattr(torch, 'load', load)
    again = learning.train_model(data.planner, data.dataset, data.config)
    assert not data.calls and again.metrics['history'] == run.metrics['history']
    assert by_role(again, 'model-weights') == by_role(run, 'model-weights')
    assert len(loaded) == 1 and loaded[0]() is None
    assert len(again.provenance['training_result_context']['run_metadata']['hardware']['attempts']) == 2


def test_interrupted_trainer_restores_rng_optimizer_and_only_repeats_uncommitted_epoch(scripted_trainer, monkeypatch, tmp_path):
    data = scripted_trainer
    reference = learning.train_model(data.planner, data.dataset, data.config)
    data.planner.run_directory = tmp_path/'interrupted'
    original = checkpoints.atomic_json
    def fail(path, value):
        if value['epoch_index'] == 4: raise OSError('injected interruption')
        return original(path, value)
    with monkeypatch.context() as patch:
        patch.setattr(checkpoints, 'atomic_json', fail)
        with pytest.raises(OSError, match='interruption'):
            learning.train_model(data.planner, data.dataset, data.config)
    data.calls.clear()
    resumed = learning.train_model(data.planner, data.dataset, data.config)
    assert [epoch for _, split, epoch, _ in data.calls if split == 'train'] == [4, 5, 6]
    assert data.calls[0][-1] == 3
    assert resumed.metrics['history'] == reference.metrics['history']
    assert by_role(resumed, 'model-weights').sha256 == by_role(reference, 'model-weights').sha256
    directory = next(data.planner.run_directory.glob('training-*'))
    assert len(list(directory.glob('*.pt'))) == 2


def test_invalid_epoch_type_fails_before_network_allocation(scripted_trainer, monkeypatch):
    data = scripted_trainer; data.config['stages'][0]['epochs'] = 1.5
    def forbidden(*args): pytest.fail('Invalid stage reached model construction')
    monkeypatch.setattr(learning, 'PlannerNetwork', forbidden)
    with pytest.raises(PlannerError, match='TRAINING_BUDGET'):
        learning.train_model(data.planner, data.dataset, data.config)


def test_worker_pause_resume_uses_same_checkpoint_directory_and_saved_request(scripted_trainer, monkeypatch):
    from mission_planner.app import run_controller
    from mission_planner.app.job_manager import JobManager
    data = scripted_trainer
    store, project = data.planner.artifact_store, data.planner.project
    store.save(project.name, project)
    original_planner = run_controller.MissionPlanner
    class FixturePlanner(original_planner):
        def __init__(self, *args, registry=None, **kwargs):
            super().__init__(*args, registry=data.planner.registry if registry is None else registry, **kwargs)
    # Pin the same provider set during admission and in the resumed worker.
    monkeypatch.setattr('mission_planner.app.manipulator.MissionPlanner', FixturePlanner)
    monkeypatch.setattr(run_controller, 'MissionPlanner', FixturePlanner)
    jobs = JobManager(store, plugins=data.planner.registry.application_plugins())
    job = jobs.enqueue(project.name, 'train', data.dataset.name, {'configuration': data.config},
                       'fixture', project.fingerprint())
    original_epoch = learning.run_epoch
    paused = []
    def epoch(context, *args, **kwargs):
        if kwargs['epoch'] == 3 and kwargs['split'] == 'train' and not paused:
            paused.append(True); jobs.request(job['id'], 'pause'); context.control()
        return original_epoch(context, *args, **kwargs)
    monkeypatch.setattr(learning, 'run_epoch', epoch)
    claim = jobs.claim(kind='trainer', job_id=job['id'])
    run_controller.execute_job(store.root, job['id'], claim['token'])
    assert jobs.get(job['id'])['status'] == 'PAUSED', jobs.get(job['id'])
    directory = store.project_path(project.name)/'runs'/job['id']
    pointer = next(directory.glob('training-*/progress.json'))
    assert json.loads(pointer.read_text())['epoch_index'] == 2
    data.calls.clear()
    jobs.request(job['id'], 'resume')
    claim = jobs.claim(kind='trainer', job_id=job['id'])
    run_controller.execute_job(store.root, job['id'], claim['token'])
    finished = jobs.get(job['id'])
    assert finished['status'] == 'COMPLETE', finished
    assert [number for _, split, number, _ in data.calls if split == 'train'] == [3, 4, 5, 6]
    assert json.loads(pointer.read_text())['epoch_index'] == 6
    result = store.open(project.name).get_item(finished['result_name'])
    assert len(result.metrics['history']) == 6
    assert result.config['stages'] == data.config['stages']
