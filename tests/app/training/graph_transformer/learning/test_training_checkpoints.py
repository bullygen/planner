"""Training §§28,44: готовые scalar states и подставные эпохи, без обучения.

Настоящие torch.save/load проверяют формат checkpoint на нескольких scalars.
PlannerNetwork, optimizer и run_epoch заменяются; backward/step/solver запрещены.
"""

import json
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest
import torch
from planner.plugins.training.graph_transformer.learning import trainer as learning
from tests.app.fixtures.training import smoke_training_configuration
from tests.app.training.graph_transformer.data.test_dataset_manifest import manifest_factory


@pytest.fixture
def scripted_trainer(manifest_factory, monkeypatch):
    """Штатный orchestrator получает готовые epochs; нет forward/backward/step."""
    from planner.plugins.training.graph_transformer.data import episodes
    from planner.plugins.training.graph_transformer.data.episode_contract import canonical_fields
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


def test_worker_pause_resume_uses_same_checkpoint_directory_and_saved_request(scripted_trainer, monkeypatch):
    from aps_app.jobs import invocation, run_controller
    from aps_app.jobs.job_manager import JobManager
    data = scripted_trainer
    store, project = data.planner.artifact_store, data.planner.project
    store.save(project.name, project)
    original_planner = invocation.MissionPlanner
    class FixturePlanner(original_planner):
        def __init__(self, *args, registry=None, **kwargs):
            super().__init__(*args, registry=data.planner.registry if registry is None else registry, **kwargs)
    # Pin the same provider set during admission and in the resumed worker.
    monkeypatch.setattr('planner.MissionPlanner', FixturePlanner)
    monkeypatch.setattr('planner.runtime.manipulator.MissionPlanner', FixturePlanner)
    monkeypatch.setattr(invocation, 'MissionPlanner', FixturePlanner)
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
