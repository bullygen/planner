"""Общие входы L5 для проверок состава проекта, этапов и контрольных точек."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from planner import MissionPlanner
from planner.domain import (
    DatasetManifest,
    GenerationConfig,
    TeacherPlans,
    TrainingInstances,
)
from planner.storage.local_project_store import ProjectStore
from tests.fixtures.training_inputs import smoke_training_configuration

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
    from planner.plugins.training.graph_transformer.data import episodes
    from planner.plugins.training.graph_transformer.data.batches import production as dataset
    from planner.plugins.training.graph_transformer.data.batches import rollouts as evaluation
    store = ProjectStore(tmp_path / "data")
    project = store.create("workflow")
    source = GenerationConfig(name="fixture-source", config=configuration())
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
    for operation in ("solve_teacher", "perturb_plans", "select_simulation_batch"):
        monkeypatch.setattr(dataset, operation, stage(operation))
    monkeypatch.setattr(evaluation, "simulate_batch", stage("simulate_training"))
    monkeypatch.setattr(evaluation, "run_science_batch", stage("run_science_generator"))
    monkeypatch.setattr(episodes, "build_dataset", stage("build_dataset"))
    return planner, project.get_item(source.name), calls


@pytest.fixture
def scripted_trainer(manifest_factory, monkeypatch):
    """Передать готовые эпохи без расчёта сети и оптимизатора."""
    import torch

    from planner.plugins.training.graph_transformer.data import episodes
    from planner.plugins.training.graph_transformer.data.episode_contract import canonical_fields
    from planner.plugins.training.graph_transformer.learning import trainer as learning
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
