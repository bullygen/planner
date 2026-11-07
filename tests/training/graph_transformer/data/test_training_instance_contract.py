"""Training §10: сохранённые малые входы и расширение неизвестным прибором."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from mission_planner.app.extensions import ApplicationPlugin, ExampleTemplate, validate_plugins
from mission_planner.domain import (
    Action,
    EngineProfile,
    ExperimentIntent,
    Goals,
    ObservationGoal,
    ScenarioSnapshot,
)
from mission_planner.errors import PlannerError
from mission_planner.plugins.training.core.storage import by_role, iter_records, publish_json, read_json
from mission_planner.plugins.training.graph_transformer.data.episodes import episode_record
from mission_planner.plugins.training.graph_transformer.data.instance_contract import (
    build_instance,
    project_inputs,
    read_instance,
    restore_intent,
    validate_instance,
)
from mission_planner.plugins.training.graph_transformer.environment.adapters import (
    AntennaTrainingDomain,
    SpacecraftTrainingDomain,
    binding,
)
from mission_planner.plugins.training.graph_transformer.environment.registry import training_domain
from mission_planner.plugins.training.graph_transformer.model.graph import (
    STATE_FEATURES,
    build_graph,
    prefix_state,
)
from training.graph_transformer.data.test_dataset_manifest import FixtureTrainingDomain, manifest_factory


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
        planner.registry.plugins = (ApplicationPlugin(name='inputs', training_domains={scenario: adapter}),)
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


def test_complete_input_preserves_unknown_physics_and_does_not_mutate_template(input_factory):
    planner, make = input_factory
    intent, record = make()
    original = deepcopy(intent.to_dict())
    assert validate_instance(record) is record
    assert record['initial_state'] == {'temperature_k': 12.}
    assert record['resources'] == {'capacity': {'samples': 3}}
    assert record['environment']['frame'] == 'fixture-frame'
    assert record['locked_plan_prefix'] is None
    assert record['constraints'] == [] and record['objectives'] == {}
    assert set(record['domain_versions']) == {'scenario_schema', 'graph_schema', 'constraint_model', 'resource_model'}
    assert all(record['model_bindings'][key]['selection'] == 'configured' for key in ('constraint_model', 'resource_model'))
    assert 'soap' not in str(record['model_bindings']).lower()
    record['initial_state']['temperature_k'] = -999.
    record['resources']['capacity']['samples'] = 99
    assert intent.to_dict() == original


def test_goal_order_survives_sorted_json_and_complete_episode_build(input_factory):
    planner, make = input_factory
    intent, record = make()
    reference = publish_json(planner, 'training-instance', record)
    stored = read_instance(planner, reference)
    assert list(stored['intent']['goals']['items']) == ['a', 'z']  # CAS canonical JSON
    restored = restore_intent(stored)
    assert [goal.name for goal in restored.goals.get_items()] == ['z', 'a']
    actions = [Action(name=name, goal_id=name, target_id=name, kind='sample', start_s=float(index), duration_s=1.).to_dict()
               for index, name in enumerate(('z', 'a'))]
    plan = {'plan_id': 'plan', 'instance_id': 'input', 'family_id': 'family', 'split': 'train', 'seed': 42,
            'instance_ref': reference.to_dict(), 'generator_id': 'ready-fixture', 'generator': {'plugin_version': '1'},
            'generator_parameters': {}, 'actions': actions, 'label_scope': 'structural_only'}
    plan_ref = publish_json(planner, 'teacher-plan', plan)
    row = {'plan_id': 'plan', 'instance_id': 'input', 'family_id': 'family', 'split': 'train', 'reference': plan_ref.to_dict()}
    episode = episode_record(planner, row)
    assert episode['teacher_actions'] == [0, 1, 2]
    assert episode['initial_state']['temperature_k'] == 12.
    assert episode['simulation'] is episode['science_evaluation'] is None
    assert episode['structural_feasible']


@pytest.mark.parametrize('field', ['initial_state', 'goals', 'constraints', 'resources', 'environment', 'objectives',
                                 'locked_plan_prefix', 'domain_versions', 'input_bindings', 'model_bindings', 'training_adapter'])
def test_required_instance_fields_cannot_disappear(input_factory, field):
    _, make = input_factory
    _, record = make()
    del record[field]
    with pytest.raises(PlannerError, match='TRAINING_INSTANCE_INVALID'):
        validate_instance(record)


@pytest.mark.parametrize('change', ['state', 'resources', 'seed', 'scenario', 'goal_order', 'goal_set', 'model_kind', 'model_id',
                                  'model_version', 'adapter_version', 'twin_disagreement', 'nonfinite'])
def test_source_views_graph_and_versions_cannot_disagree(input_factory, change):
    _, make = input_factory
    _, value = make()
    if change == 'state': value['initial_state']['temperature_k'] += 1
    elif change == 'resources': value['resources']['capacity']['samples'] += 1
    elif change == 'seed': value['seed'] += 1
    elif change == 'scenario': value['scenario_type'] = 'another'
    elif change == 'goal_order': value['goals'].reverse()
    elif change == 'goal_set': value['graph']['goal_ids'][0] = 'missing'
    elif change == 'model_kind': value['model_bindings']['constraint_model']['engine']['kind'] = 'twin'
    elif change == 'model_id': value['model_bindings']['resource_model']['engine']['plugin_id'] = 'other'
    elif change == 'model_version': value['domain_versions']['resource_model'] = 'sha256:'+'0'*64
    elif change == 'adapter_version': value['training_adapter']['version'] = 'other'
    elif change == 'twin_disagreement': value['engine_profiles']['twin']['plugin_version'] = 'other'
    else: value['resources']['capacity']['samples'] = float('inf')
    with pytest.raises(PlannerError, match='TRAINING_INSTANCE_INVALID'):
        validate_instance(value)


def test_locked_prefix_objectives_and_all_other_settings_are_retained(input_factory):
    planner, make = input_factory
    config = {'initial_temperature_k': 12., 'capacity': {'samples': 3}, 'unusual_model': {'unit': 'custom-unit', 'parameter': 19.},
              'constraints': [{'name': 'rule', 'expression': {'kind': 'fixture'}}],
              'objectives': [{'name': 'score', 'direction': 'max', 'unit': '1', 'source': 'science', 'metric': 'score'}],
              'locked_actions': [{'name': 'z', 'goal_id': 'z', 'start_s': 0., 'duration_s': 1.}], 'past_until_s': 1.}
    intent, record = make(config=config)
    assert record['locked_plan_prefix'] == {'actions': config['locked_actions'], 'past_until_s': 1.}
    assert record['constraints'] == config['constraints']
    assert record['objectives']['score'] == config['objectives'][0]
    assert record['environment']['configuration']['unusual_model'] == config['unusual_model']
    assert restore_intent(record).to_dict() == intent.to_dict()
    config['objectives'] *= 2
    with pytest.raises(PlannerError, match='TRAINING_INSTANCE_INVALID'):
        make(config=config)


def test_antenna_input_does_not_require_spacecraft_resources(input_factory, monkeypatch):
    planner, make = input_factory
    monkeypatch.setattr(AntennaTrainingDomain, 'build_graph', FixtureTrainingDomain.build_graph)
    config = {'stations': [{'station_id': 'station', 'initial_state': {'az_deg': 17., 'el_deg': 20., 'az_velocity_deg_s': .5}}],
              'eop': {'xp_rad': 1e-8}, 'sources': []}
    _, record = make('antennaarray', config)
    assert record['initial_state']['stations']['station'] == config['stations'][0]['initial_state']
    assert record['resources'] == {'stations': config['stations']}
    assert record['environment']['configuration']['eop'] == {'xp_rad': 1e-8}
    assert 'resources' not in record['resources'] and 'resource_core_sha256' not in record['training_adapter']['inputs']
    # Уже заданный checkpoint: проверяется транспорт, не процесс торможения.
    config['antenna_execution'] = {'resume_s': 4., 'resume_states': {'station': {'az_deg': 18., 'el_deg': 20.}}}
    _, record = make('antennaarray', config)
    assert record['initial_state'] == config['antenna_execution']


@pytest.mark.parametrize('scenario', ['spacecraft', 'svlbi'])
def test_spacecraft_raw_inputs_preserve_units_states_and_unknowns(input_factory, monkeypatch, scenario):
    monkeypatch.setattr(SpacecraftTrainingDomain, 'build_graph', FixtureTrainingDomain.build_graph)
    _, make = input_factory
    config = {'soap_payload': {'spacecraft': {'state_vector': [1., 2., 3., 4., 5., 6.], 'quaternion': [1., 0., 0., 0.],
                                            'angular_velocity': [.1, .2, .3]},
                 'control_systems': {'reaction_wheels': {'parameters': [{'initial_speed': [1., 2., 3., 4.]}]}}},
              'resources': {'battery': {'initial_charge_ah': 17.}, 'storage': {'initial_used_bytes': [1., 2.]},
                            'thermal': None, 'initial_propellant_kg': 19., 'cryocooler_available': False}}
    _, record = make(scenario, config)
    assert record['initial_state']['spacecraft'] == config['soap_payload']['spacecraft']
    assert record['initial_state']['reaction_wheels']['0']['initial_speed'] == [1., 2., 3., 4.]
    assert record['initial_state']['battery'] == {'initial_charge_ah': 17.}
    assert record['initial_state']['storage'] == {'initial_used_bytes': [1., 2.]}
    assert 'thermal' not in record['initial_state'] and record['resources']['resources']['thermal'] is None
    assert record['initial_state']['cryocooler_available'] is False
    assert len(record['training_adapter']['inputs']['resource_core_sha256']) == 64


def test_custom_domain_uses_common_graph_mask_and_decoder_entrypoints(input_factory):
    from mission_planner.plugins.training.graph_transformer.environment.masks import hard_mask
    from mission_planner.plugins.training.graph_transformer.model.graph import EDGE_FEATURES, NODE_FEATURES
    from mission_planner.plugins.training.graph_transformer.model.network import tensor_graph
    planner, make = input_factory
    intent, record = make()
    plugins = planner.registry.application_plugins()
    assert build_graph(intent, plugins=plugins) == record['graph']
    assert hard_mask(intent, [], plugins=plugins)['mask'] == [True, True, False]
    state = prefix_state(intent, [], [{'time_s': 0., 'temperature_k': 15.}], plugins=plugins)
    assert state[2*STATE_FEATURES.index('temperature_k'):2*STATE_FEATURES.index('temperature_k')+2] == [15., 1.]
    normalization = {name: {'mean': [0.]*width, 'scale': [1.]*width}
                     for name, width in (('node', len(NODE_FEATURES)), ('edge', len(EDGE_FEATURES)))}
    tensors = tensor_graph(record['graph'], normalization, ['fixture'])
    assert tensors['goal_count'] == 2 and tuple(tensors['nodes'].shape) == (3, len(NODE_FEATURES))


def test_input_contract_checks_saved_versions_without_current_plugin(input_factory, tmp_path):
    planner, make = input_factory
    _, record = make()
    reference = publish_json(planner, 'training-instance', record)
    planner.registry.plugins = ()
    planner.registry.engines.clear()
    assert read_instance(planner, reference) == record
    store = planner.artifact_store
    store.save(planner.project.name, planner.project)
    bundle = store.export_bundle(planner.project.name, tmp_path/'input.tar.gz')
    restored = store.import_bundle('copy', bundle)
    assert read_instance(NS(project=restored, artifact_store=store), reference) == record


def test_custom_domain_reaches_decoder_with_fixed_model_output(input_factory):
    """Training §1: полные действия неизвестного прибора, без управления физикой."""
    import torch

    from mission_planner.plugins.training.graph_transformer.inference.engine import MODES, decode_proposals
    from mission_planner.plugins.training.graph_transformer.model.graph import EDGE_FEATURES, NODE_FEATURES
    class CompleteActionDomain(LaboratoryDomain):
        def hard_mask(self, intent, prefix, **kwargs):
            result = super().hard_mask(intent, prefix, **kwargs)
            for action in result['actions']:
                if action is not None:
                    goal = intent.goals.get(action.goal_id)
                    action.start_s += .25
                    action.parameters = deepcopy(goal.parameters)
                    action.resources = list(goal.resources)
            return result

    planner, make = input_factory
    intent, _ = make(adapter=CompleteActionDomain())
    intent.scenario.time_quantum_s = .25
    intent.scenario.config['environment_series'] = [{'time_s': 0., 'value': .5}, {'time_s': 3., 'value': .75}]
    intent.scenario.config['objectives'] = [{'name': 'quality', 'source': 'science', 'metric': 'quality', 'unit': '1', 'direction': 'max'}]
    intent.decisions = {'preferred_starts_s': {'z': .25}}
    for goal, duration in zip(intent.goals.get_items(), (1.25, .5)):
        goal.duration_s = duration
        goal.resources = ['detector']
        goal.parameters = {'instrument_mode': 'fine', 'quaternion_wxyz': [1., 0., 0., 0.],
                           'tuning_angle_rad': .125, 'alternatives': ['fine', 'coarse']}
    intent.goals.get('a').kind = 'instrument_service'
    record = build_instance(planner, intent, instance_id='input', family_id='family', split='train')
    reference = publish_json(planner, 'training-instance', record)
    restored = restore_intent(read_instance(planner, reference))
    assert restored.to_dict() == intent.to_dict()
    assert record['initial_state'] == {'temperature_k': 12.}
    assert record['resources'] == {'capacity': {'samples': 3}}
    assert record['environment']['configuration']['environment_series'] == intent.scenario.config['environment_series']
    assert record['objectives']['quality'] == intent.scenario.config['objectives'][0]
    calls = []
    class FixedOutput:
        def encode(self, graph):
            calls.append('encode')
            return None
        def __call__(self, graph, states, previous_actions, masks, **kwargs):
            calls.append('decode')
            probabilities = masks.float() / masks.sum(dim=1, keepdim=True)
            return {'policy_log_probability': probabilities.log()}
    normalization = {name: {'mean': [0.]*width, 'scale': [1.]*width} for name, width in
                     (('node', len(NODE_FEATURES)), ('edge', len(EDGE_FEATURES)), ('state', 2*len(STATE_FEATURES)))}
    bundle = NS(model=FixedOutput(), contract={'normalization': normalization, 'type_vocabulary': ['fixture'],
                                              'head_label_sources': {'policy': {'trained': True}}})
    proposals, stats = decode_proposals(planner, bundle, intent, record['graph'],
                                        {'mode': MODES[0], 'max_expansions': 3})
    assert len(proposals) == 1 and {action.goal_id for action in proposals[0]['actions']} == {'z', 'a'}
    assert stats['expansions'] == 3 and calls == ['encode', 'decode', 'decode', 'decode']
    actions = proposals[0]['actions']
    for action in actions:
        goal = intent.goals.get(action.goal_id)
        assert action.duration_s == goal.duration_s and action.kind == goal.kind
        assert action.parameters == goal.parameters and action.resources == ['detector']
    assert actions[0].start_s == .25 and actions[1].start_s == actions[0].get_end_s() + .25
    plan = {'plan_id': 'plan', 'instance_id': 'input', 'family_id': 'family', 'split': 'train', 'seed': 42,
            'instance_ref': reference.to_dict(), 'generator_id': 'ready-fixture', 'generator': {'plugin_version': '1'},
            'generator_parameters': {}, 'actions': [action.to_dict() for action in actions], 'label_scope': 'structural_only'}
    plan_ref = publish_json(planner, 'teacher-plan', plan)
    episode = episode_record(planner, {key: plan[key] for key in ('plan_id', 'instance_id', 'family_id', 'split')} |
                             {'reference': plan_ref.to_dict()})
    assert episode['plan'] == plan['actions'] and episode['structural_feasible']
    assert episode['simulation'] is episode['science_evaluation'] is None


@pytest.mark.parametrize('bindings', [
    [binding('initial_state', ['x'], ['missing'])],
    [binding('initial_state', ['x'], ['v']), binding('initial_state', ['x'], ['v'])],
    [binding('initial_state', ['x'], ['v']), binding('initial_state', ['x', 'y'], ['v'])],
    [binding('initial_state', ['x', 'y'], ['v']), binding('initial_state', ['x'], ['v'])],
    [binding('initial_state', ['x'], ['v', -1])],
])
def test_bad_bindings_are_rejected_without_code_execution(bindings):
    with pytest.raises(PlannerError, match='TRAINING_INSTANCE_INVALID'):
        project_inputs({'v': [1]}, bindings)


def test_duplicate_or_missing_training_provider_is_explicit():
    plugins = [ApplicationPlugin(name=name, training_domains={'laboratory': LaboratoryDomain()}) for name in ('one', 'two')]
    with pytest.raises(PlannerError, match='PLUGIN_TRAINING_INVALID'):
        validate_plugins(plugins)
    with pytest.raises(PlannerError, match='TRAINING_DOMAIN_UNSUPPORTED'):
        training_domain('laboratory', plugins=())


def test_generator_routes_example_through_installed_plugin_without_solver(input_factory, monkeypatch):
    from mission_planner.plugins.training.graph_transformer.data import production as dataset
    planner, make = input_factory
    intent, _ = make()
    calls = []
    def ready_template(*, seed, marker):
        calls.append((seed, marker))
        result = intent.clone()
        result.seed = result.scenario.seed = seed
        return result
    planner.registry.plugins = (ApplicationPlugin(name='custom', training_domains={'laboratory': LaboratoryDomain()},
        examples={'laboratory-example': ExampleTemplate(title='fixture', factory=ready_template, instruction='fixture')}),)
    monkeypatch.setattr(dataset, 'software_manifest', lambda **kwargs: {'fixture': '1'})
    output = dataset.generate_instances(planner, {'max_instances': 1, 'families': [{'family_id': 'family', 'split': 'train',
        'instances': 1, 'seed': 11, 'scenario': 'laboratory-example', 'options': {'marker': 'ready'}}]})
    rows = list(iter_records(planner, by_role(output, 'instances-index')))
    record = read_instance(planner, rows[0]['reference'])
    assert calls == [(record['seed'], 'ready')]
    assert output.provenance['requested_size'] == {'instance_count': 1, 'family_counts': {'family': 1}, 'split_counts': {'train': 1}}
    assert output.provenance['instance_count'] == 1
    assert record['scenario_type'] == 'laboratory' and record['goals'][0]['name'] == 'z'


def test_seed_reproduces_instance_bytes_and_parameter_draws_without_solver(input_factory, monkeypatch):
    from copy import deepcopy

    from mission_planner.plugins.training.graph_transformer.data import production as dataset
    planner, make = input_factory
    intent, _ = make()
    intent.scenario.config['fixture_parameter'] = 0.
    monkeypatch.setattr(dataset, 'software_manifest', lambda **kwargs: {'fixture': 'fixed-version'})
    config = {'max_instances': 2, 'families': [{'family_id': 'fixture-family', 'split': 'train',
        'instances': 2, 'seed': 11, 'intent': intent.to_dict(),
        'parameters': [{'path': ['fixture_parameter'], 'bounds': [-2., 3.]}]}]}
    before = deepcopy(config)
    first = dataset.generate_instances(planner, config)
    second = dataset.generate_instances(planner, config)
    assert first.to_dict() == second.to_dict() and config == before
    rows = list(iter_records(planner, by_role(first, 'instances-index')))
    assert len(rows) == 2 and rows[0]['reference']['sha256'] != rows[1]['reference']['sha256']
    original = [read_instance(planner, row['reference']) for row in rows]
    changed = deepcopy(config); changed['families'][0]['seed'] += 1
    other = dataset.generate_instances(planner, changed)
    new_rows = list(iter_records(planner, by_role(other, 'instances-index')))
    assert by_role(first, 'instances-index').sha256 != by_role(other, 'instances-index').sha256
    assert [read_instance(planner, row['reference']) for row in new_rows] != original
