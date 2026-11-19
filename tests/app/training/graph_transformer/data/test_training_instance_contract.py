"""Training §10: сохранённые малые входы и расширение неизвестным прибором."""
from dataclasses import replace

import pytest

from planner.domain import EngineProfile, ExperimentIntent, Goals, ObservationGoal, ScenarioSnapshot

from planner.plugins.training.graph_transformer.data.instance_contract import build_instance
from planner.plugins.training.graph_transformer.environment.adapters import (
    AntennaTrainingDomain,
    SpacecraftTrainingDomain,
    binding,
)
from tests.app.training.graph_transformer.data.test_dataset_manifest import FixtureTrainingDomain, manifest_factory


class LaboratoryDomain(FixtureTrainingDomain):
    """Тестовый прибор использует только собственные явные физические поля."""

    def input_bindings(self, intent):
        return [binding('initial_state', ['temperature_k'], ['scenario', 'config', 'initial_temperature_k']),
                binding('resources', ['capacity'], ['scenario', 'config', 'capacity'])]


@pytest.fixture
def input_factory(manifest_factory):
    planner, _ = manifest_factory
    def make(scenario='laboratory', config=None, adapter=None):
        if adapter is None:
            adapter = {'laboratory': LaboratoryDomain(), 'antennaarray': AntennaTrainingDomain(),
                       'spacecraft': SpacecraftTrainingDomain(), 'svlbi': SpacecraftTrainingDomain()}[scenario]
        planner.registry.plugins = (replace(planner.registry.plugins[0], training_domains={scenario: adapter}),)
        for engine in planner.registry.engines.values():
            engine.spec.scenarios = [scenario]
        scene = ScenarioSnapshot(name='input', scenario=scenario, epoch_utc='2026-01-01T00:00:00Z', horizon_s=10., time_quantum_s=1.,
            frame='fixture-frame', config=config or {'initial_temperature_k': 12., 'capacity': {'samples': 3}},
            profile=EngineProfile(name='profile', scheduler='fixture-scheduler', twin='fixture-twin'))
        goals = Goals(name='goals')
        for name in ('z', 'a'):
            goals.add(ObservationGoal(name=name, target_id=name, kind='sample', duration_s=1.))
        intent = ExperimentIntent(name='input', scenario=scene, goals=goals)
        record = build_instance(planner, intent, instance_id='input', family_id='family', split='train')
        return intent, record
    return planner, make

__test__ = False
