"""Training §43: готовые малые записи; без генератора задач, solver, L3/L4/train."""
from dataclasses import replace
from functools import partial
from types import SimpleNamespace as NS

import pytest

from planner.runtime.extensions import ApplicationPlugin
from planner import MissionPlanner
from planner.runtime.registry import EngineRegistry
from planner.domain import (
    Action,
    EngineProfile,
    EngineSpec,
    ExperimentIntent,
    Goals,
    ObservationGoal,
    ScenarioSnapshot,
    ScheduleCandidate,
    TeacherPlans,
)

from planner.domain.plans import schedule_hash
from planner.plugins.training.core.storage import publish_json, publish_records, read_json
from planner.plugins.training.graph_transformer.data.episode_contract import canonical_fields
from planner.plugins.training.graph_transformer.data.episodes import episode_record, pack_masks
from planner.plugins.training.graph_transformer.data.instance_contract import build_instance
from planner.plugins.training.graph_transformer.environment.adapters import (
    AntennaTrainingDomain,
    SpacecraftTrainingDomain,
    binding,
)
from planner.plugins.training.graph_transformer.model.graph import (
    EDGE_FEATURES,
    FEATURE_SCHEMA,
    NODE_FEATURES,
    STATE_FEATURES,
)
from planner.storage.local_project_store import ProjectStore, digest


class FixtureTrainingDomain:
    """Произвольный прибор с буквально заданными признаками; не штатная физика."""

    VERSION = 'fixture-1'
    perturbation_generator_id = 'REFERENCE_SOLVER'

    def teacher(self, planner, intent, *, restart, physical_checks):
        from planner.plugins.training.graph_transformer.environment.teachers import PreparedTeacher
        return PreparedTeacher(intent, planner.registry.resolve('scheduler', intent.scenario), 'REFERENCE_SOLVER',
                               {'restart': restart, 'physical_checks': physical_checks},
                               'physical' if physical_checks else 'structural_only')

    def check_plan(self, planner, schedule):
        from planner.plugins.scheduler.checker import check_schedule
        return check_schedule(schedule)

    def input_bindings(self, intent):
        return []

    def build_graph(self, intent):
        ids = [goal.name for goal in intent.goals.get_items()]
        return {'schema': FEATURE_SCHEMA, 'scenario': intent.scenario.scenario, 'goal_ids': ids,
                'goal_groups': ['sample'] * len(ids), 'global_node': len(ids), 'horizon_s': intent.scenario.horizon_s,
                'domain_version': '1.0',
                'node_types': ['fixture'] * (len(ids) + 1), 'constraint_types': [],
                'node_features': [[0.]*len(NODE_FEATURES) for _ in range(len(ids) + 1)],
                'edges': [[0, 0]], 'edge_features': [[0.]*len(EDGE_FEATURES)]}

    def initial_features(self, scenario):
        return {'temperature_k': 12.}

    def measured_features(self, scenario, row):
        return {'temperature_k': row['temperature_k']} if 'temperature_k' in row else {}

    def hard_mask(self, intent, prefix, **kwargs):
        selected = {action.goal_id for action in prefix}
        start = max((action.get_end_s() for action in prefix), default=0.)
        actions = [None if goal.name in selected else Action(name=goal.name, goal_id=goal.name, target_id=goal.target_id,
                    kind=goal.kind, start_s=start, duration_s=goal.duration_s) for goal in intent.goals.get_items()]
        return {'mask': [action is not None for action in actions] + [len(selected) == len(actions)],
                'actions': actions, 'reasons': [[] for _ in range(len(actions) + 1)], 'action_schema': 'goal-order-1.0'}


def fixture_registry(version='1.0'):
    from planner.plugins.training.graph_transformer.workflow.operations import OPERATIONS
    from planner.plugins.training.core.contracts import operation_contracts
    def metadata_only(*args, **kwargs):
        raise AssertionError('Этот fixture объявляет происхождение; вычислитель должен быть задан тестом явно')
    registry = EngineRegistry(plugins=(ApplicationPlugin(name='fixture', version='1.0', training_domains={'laboratory': FixtureTrainingDomain()},
        operations=tuple(zip(OPERATIONS, operation_contracts(provider_id='fixture', provider_version='1.0'), strict=True))),))
    for kind in ('scheduler', 'twin', 'observation', 'science'):
        registry.register(NS(spec=EngineSpec(name=kind, kind=kind, plugin_id='fixture-' + kind, plugin_version=version,
            implementation_digest=digest([kind, version]), scenarios=['laboratory']),
            plan=metadata_only, check=metadata_only, repair=metadata_only, generate=metadata_only, infer=metadata_only))
    return registry


@pytest.fixture
def manifest_factory(tmp_path, monkeypatch):
    from planner.plugins.training.graph_transformer.data import episodes
    store = ProjectStore(tmp_path / 'data')
    planner = MissionPlanner(store.create('manifests'), registry=fixture_registry(), artifact_store=store, run_directory=tmp_path / 'run')
    # Настоящий builder индексов получает уже заданные episodes; физические
    # признаки и outcomes не вычисляются в этой проверке.
    monkeypatch.setattr(episodes, 'episode_record', lambda context, row: read_json(context, row['reference']))
    def make(prefix='base', splits=('train', 'test'), version='1.0', unused=True, validation_attempts=1):
        planner.registry.engines = fixture_registry(version).engines
        instances, plans = [], []
        for index, split in enumerate((*splits, 'ood_test') if unused else splits):
            identity = prefix + str(index)
            scene = ScenarioSnapshot(name=identity, scenario='laboratory', epoch_utc='2026-01-01T00:00:00Z',
                horizon_s=10., time_quantum_s=1., config={'fixture_id': identity},
                profile=EngineProfile(name='fixture', **{kind: 'fixture-' + kind for kind in ('scheduler', 'twin', 'observation', 'science')}))
            intent = ExperimentIntent(name=identity, scenario=scene, goals=Goals(name='empty'))
            graph = {'schema': FEATURE_SCHEMA, 'scenario': 'laboratory', 'node_types': ['fixture'], 'constraint_types': [], 'goal_ids': [],
                'node_features': [[float(index)]*len(NODE_FEATURES)], 'edge_features': [[float(index)]*len(EDGE_FEATURES)]}
            instance = build_instance(planner, intent, instance_id=identity, family_id=identity, split=split)
            instance['graph']['node_features'] = graph['node_features']
            instance['graph']['edge_features'] = graph['edge_features']
            ref = publish_json(planner, 'training-instance', instance)
            instances.append({'instance_id': identity, 'family_id': identity, 'split': split, 'reference': ref.to_dict()})
            if index >= len(splits):
                continue  # источник без teacher plans остаётся в instance_count
            for attempt in range(2 if split == 'train' else validation_attempts if split == 'validation' else 1):
                episode_id = identity + '-' + str(attempt)
                measured = split != 'train'
                episode = {'schema_version': 'planner-training-episode-1.0', 'episode_id': episode_id,
                    'instance_id': identity, 'instance_ref': ref.to_dict(), 'plan_ref': ref.to_dict(),
                    'evaluation_ref': ref.to_dict() if measured else None,
                    'family_id': identity, 'split': split, 'generator': {'engine_id': 'fixture', 'seed': 10 + attempt},
                    'teacher_actions': [0], 'action_goal_ids': [], 'policy_eligible': [True], 'valid_action_masks': pack_masks([[True]]),
                    'structural_feasible': True, 'state_trace_summary': [[float(index), 1.]*len(STATE_FEATURES)],
                    'simulation_success': False if measured else None,
                    'simulation_summary': {'status': 'simulation_failure', 'full_native_calls': 0} if measured else None,
                    'metrics': {'duration_s': float(index + 1)}, 'objective_directions': {}, 'objective_definitions': {},
                    'violations': [], 'provenance': {'label_scope': 'structural_only'}}
                canonical_fields(episode, {'generator': {'plugin_version': version}, 'generator_parameters': {},
                    'actions': [{'name': 'service', 'goal_id': 'service', 'start_s': 0., 'duration_s': float(index + 1)}]},
                    {'simulation_success': False, 'physical_outcome': {}} if measured else None)
                epref = publish_json(planner, 'fixture-episode', episode)
                plans.append({'plan_id': episode_id, 'instance_id': identity, 'family_id': identity, 'split': split, 'reference': epref.to_dict(),
                              'evaluation_ref': epref.to_dict() if measured else None})
        instance_ref, _ = publish_records(planner, 'instances-index', instances)
        plan_ref, _ = publish_records(planner, 'plans-index', plans)
        teacher = TeacherPlans(name=prefix, instances_ref=instance_ref, artifacts=[plan_ref], configuration={'fixture': True})
        return planner.build_dataset(teacher, max_pairs_per_instance=0), teacher
    return planner, make


class LaboratoryDomain(FixtureTrainingDomain):
    """Тестовый прибор использует только собственные явные физические поля."""

    def input_bindings(self, intent):
        return [binding('initial_state', ['temperature_k'], ['scenario', 'config', 'initial_temperature_k']),
                binding('resources', ['capacity'], ['scenario', 'config', 'capacity'])]


def make_input(planner, scenario='laboratory', config=None, adapter=None):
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


@pytest.fixture
def input_factory(manifest_factory):
    planner = manifest_factory[0]
    return planner, partial(make_input, planner)


@pytest.fixture
def ready_episode(manifest_factory, monkeypatch):
    return episode_fixture(manifest_factory[0], monkeypatch)


def episode_fixture(planner, monkeypatch):
    """План/маски/состояния задаются буквально; проверяем только их транспорт."""
    from planner.plugins.training.graph_transformer.data import episodes
    scene = ScenarioSnapshot(name='laboratory', scenario='laboratory', epoch_utc='2026-01-01T00:00:00Z',
        horizon_s=10., time_quantum_s=1., profile=EngineProfile(name='fixture', scheduler='fixture-scheduler', twin='fixture-twin'), config={})
    goals = Goals(name='goals')
    for name in ('one', 'two'):
        goals.add(ObservationGoal(name=name, kind='sample', target_id=name, duration_s=1.))
    intent = ExperimentIntent(name='input', scenario=scene, goals=goals)
    actions = [Action(name='two', goal_id='two', target_id='two', kind='sample', start_s=2., duration_s=1.),
               Action(name='control', goal_id='control', target_id='control', kind='control', start_s=1., duration_s=1.),
               Action(name='one', goal_id='one', target_id='one', kind='sample', start_s=0., duration_s=1.)]
    plan = ScheduleCandidate(name='plan', scenario=scene, goals=goals, actions=actions, status='FEASIBLE')
    instance = build_instance(planner, intent, instance_id='input', family_id='family', split='train')
    instance_ref = publish_json(planner, 'training-instance', instance)
    record = {'plan_id': 'plan', 'instance_id': 'input', 'family_id': 'family', 'split': 'train',
              'instance_ref': instance_ref.to_dict(), 'seed': 42, 'generator_id': 'fixture',
              'generator': {'plugin_version': '7.0'}, 'generator_parameters': {'iterations': 3},
              'actions': [action.to_dict() for action in actions], 'label_scope': 'structural_only'}
    masks = [[True, False, False], [False, True, False], [False, False, True]]
    state = [0., 0.] * len(STATE_FEATURES)
    state[:4] = [0., 1., 10., 1.]
    monkeypatch.setattr(episodes, 'restore_plan', lambda *args: (instance, intent, plan))
    monkeypatch.setattr(episodes, 'hard_mask', lambda intent, prefix, **kwargs: {'mask': masks[len(prefix)]})
    monkeypatch.setattr(episodes, 'prefix_state', lambda *args, **kwargs: list(state))

    def make(labels=None):
        reference = publish_json(planner, 'teacher-plan', record)
        row = {key: record[key] for key in ('plan_id', 'instance_id', 'family_id', 'split')}
        row['reference'] = reference.to_dict()
        if labels is not None:
            row['evaluation_ref'] = publish_json(planner, 'expensive-label', labels).to_dict()
        return episode_record(planner, row)

    labels = {'simulation_success': False, 'status': 'simulation_failure', 'physical_outcome': {'memory_bytes': 12.},
              'physical_label_sources': {'schema_version': 'physical-label-sources-1.0', 'execution': {}, 'telemetry': {},
                  'state': {'memory_bytes': {'path': ['memory_bytes'], 'producer': 'laboratory.storage',
                      'quantity': 'used', 'unit': 'byte', 'fidelity': 'literal_fixture'}}},
              'science': None, 'objectives': None, 'state_features': [], 'full_native_calls': 0,
              'violations': [{'code': 'FIXTURE_FAILURE'}],
              'provenance': {'instance_hash': instance_ref.sha256, 'plan_hash': schedule_hash(plan), 'seed': 42}}
    return NS(planner=planner, make=make, record=record, labels=labels, state=state, graph=instance['graph'], plan=plan)
