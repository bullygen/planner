"""Training §§28,44: готовые scalar states и подставные эпохи, без обучения.

Настоящие torch.save/load проверяют формат checkpoint на нескольких scalars.
PlannerNetwork, optimizer и run_epoch заменяются; backward/step/solver запрещены.
"""

import json

from planner.plugins.training.graph_transformer.learning import trainer as learning
from tests.fixtures.training_workflow import scripted_trainer as scripted_trainer


def test_worker_pause_resume_uses_same_checkpoint_directory_and_saved_request(scripted_trainer, monkeypatch):
    from aps_app.jobs.execution import invocation
    from aps_app.jobs import run_controller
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
    monkeypatch.setattr('planner.runtime.runs.manipulator.MissionPlanner', FixturePlanner)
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
