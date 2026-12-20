"""Training §10: сохранённые малые входы и расширение неизвестным прибором."""

from contextlib import closing
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from planner.runtime.extensions import ApplicationPlugin, validate_plugins
from planner.domain import Action
from planner.errors import PlannerError

from planner.plugins.training.core.storage import by_role, iter_records, publish_json
from planner.plugins.training.graph_transformer.data.episodes import episode_record
from planner.plugins.training.graph_transformer.data.instance_contract import (
    build_instance,
    read_instance,
    restore_intent,
    validate_instance,
)
from planner.plugins.training.graph_transformer.environment.adapters import (
    AntennaTrainingDomain,
    SpacecraftTrainingDomain,
)
from planner.plugins.training.graph_transformer.environment.registry import training_domain
from planner.plugins.training.graph_transformer.model.graph import (
    EDGE_FEATURES,
    NODE_FEATURES,
    STATE_FEATURES,
    build_graph,
    prefix_state,
)
from tests.fixtures.dataset import FixtureTrainingDomain, fixture_registry, make_input


@pytest.fixture
def planner(manifest_factory):
    return manifest_factory[0]


@pytest.fixture(scope='module')
def laboratory_record():
    with closing(fixture_registry()) as registry:
        _, record = make_input(NS(registry=registry))
    return record


def test_complete_input_preserves_unknown_physics_and_does_not_mutate_template(planner):
    intent, record = make_input(planner)
    original = deepcopy(intent.to_dict())
    assert validate_instance(record) is record
    assert 'input_bindings' not in record and 'environment' not in record
    saved = record['intent']['snapshot']
    assert saved['frame'] == 'fixture-frame' and saved['config'] == intent.snapshot.config
    assert set(record['domain_versions']) == {'model_schema', 'graph_schema', 'constraint_model', 'resource_model'}
    assert 'model_bindings' not in record
    assert set(record['engine_profiles']) == {'scheduler', 'twin'}
    assert set(record['model_inputs']) == {'scheduler', 'twin'}
    assert 'soap' not in str(record['engine_profiles']).lower()
    saved['config']['initial_temperature_k'] = -999.
    saved['config']['capacity']['samples'] = 99
    assert intent.to_dict() == original


def teacher_episode(planner, reference, actions):
    row = {'plan_id': 'plan', 'instance_id': 'input', 'family_id': 'family', 'split': 'train'}
    plan = {**row, 'seed': 42, 'instance_ref': reference.to_dict(), 'generator_id': 'ready-fixture',
            'generator': {'plugin_version': '1'}, 'generator_parameters': {}, 'label_scope': 'structural_only',
            'actions': [action.to_dict() for action in actions]}
    row['reference'] = publish_json(planner, 'teacher-plan', plan).to_dict()
    episode = episode_record(planner, row)
    assert episode['plan'] == plan['actions'] and episode['structural_feasible']
    assert episode['simulation'] is episode['science_evaluation'] is None
    return episode


def test_goal_order_survives_sorted_json_and_complete_episode_build(planner):
    _, record = make_input(planner)
    reference = publish_json(planner, 'training-instance', record)
    stored = read_instance(planner, reference)
    assert list(stored['intent']['goals']['items']) == ['a', 'z']  # CAS canonical JSON
    restored = restore_intent(stored)
    assert [goal.name for goal in restored.goals.get_items()] == ['z', 'a']
    actions = [Action(name=name, goal_id=name, target_id=name, kind='sample', start_s=float(index), duration_s=1.)
               for index, name in enumerate(('z', 'a'))]
    episode = teacher_episode(planner, reference, actions)
    assert episode['teacher_actions'] == [0, 1, 2]
    assert 'initial_state' not in episode
    index = 2 * STATE_FEATURES.index('temperature_k')
    assert episode['state_trace_summary'][0][index:index+2] == [12., 1.]


@pytest.mark.parametrize('change', ['state', 'removed_field', 'goal_set', 'model_kind', 'model_id',
                                  'model_version', 'adapter_version', 'twin_disagreement', 'nonfinite'])
def test_source_graph_and_versions_cannot_disagree(laboratory_record, change):
    value = deepcopy(laboratory_record)
    config = value['intent']['snapshot']['config']
    if change == 'state': config['initial_temperature_k'] += 1
    elif change == 'removed_field': value['resources'] = {}
    elif change == 'goal_set': value['graph']['goal_ids'][0] = 'missing'
    elif change == 'model_kind': value['engine_profiles']['scheduler']['kind'] = 'twin'
    elif change == 'model_id': value['engine_profiles']['twin']['name'] = 'other'
    elif change == 'model_version': value['domain_versions']['resource_model'] = 'sha256:'+'0'*64
    elif change == 'adapter_version': value['training_adapter']['version'] = 'other'
    elif change == 'twin_disagreement': value['engine_profiles']['twin']['plugin_version'] = 'other'
    else: config['capacity']['samples'] = float('inf')
    with pytest.raises(PlannerError, match='TRAINING_INSTANCE_INVALID'):
        validate_instance(value)


def test_locked_prefix_objectives_and_all_other_settings_are_retained(planner):
    config = {'initial_temperature_k': 12., 'capacity': {'samples': 3}, 'unusual_model': {'unit': 'custom-unit', 'parameter': 19.},
              'constraints': [{'name': 'rule', 'expression': {'kind': 'fixture'}}],
              'objectives': [{'name': 'score', 'direction': 'max', 'unit': '1', 'source': 'science', 'metric': 'score'}],
              'locked_actions': [{'name': 'z', 'goal_id': 'z', 'start_s': 0., 'duration_s': 1.}], 'past_until_s': 1.}
    intent, record = make_input(planner, config=config)
    assert record['intent']['snapshot']['config'] == config
    assert restore_intent(record).to_dict() == intent.to_dict()
    config['objectives'] *= 2
    with pytest.raises(PlannerError, match='TRAINING_INSTANCE_INVALID'):
        make_input(planner, config=config)


def test_antenna_input_does_not_require_spacecraft_resources(planner, monkeypatch):
    monkeypatch.setattr(AntennaTrainingDomain, 'build_graph', FixtureTrainingDomain.build_graph)
    config = {'stations': [{'station_id': 'station', 'initial_state': {'az_deg': 17., 'el_deg': 20., 'az_velocity_deg_s': .5}}],
              'eop': {'xp_rad': 1e-8}, 'sources': []}
    _, record = make_input(planner, 'antennaarray', config)
    assert restore_intent(record).snapshot.config == config
    assert 'resource_core_sha256' not in record['training_adapter']['inputs']
    # Уже заданный checkpoint: проверяется транспорт, не процесс торможения.
    config['antenna_execution'] = {'resume_s': 4., 'resume_states': {'station': {'az_deg': 18., 'el_deg': 20.}}}
    _, record = make_input(planner, 'antennaarray', config)
    assert restore_intent(record).snapshot.config['antenna_execution'] == config['antenna_execution']


@pytest.mark.parametrize('snapshot', ['spacecraft', 'svlbi'])
def test_spacecraft_raw_inputs_preserve_units_states_and_unknowns(planner, monkeypatch, snapshot):
    monkeypatch.setattr(SpacecraftTrainingDomain, 'build_graph', FixtureTrainingDomain.build_graph)
    config = {'soap_payload': {'spacecraft': {'state_vector': [1., 2., 3., 4., 5., 6.], 'quaternion': [1., 0., 0., 0.],
                                            'angular_velocity': [.1, .2, .3]},
                 'control_systems': {'reaction_wheels': {'parameters': [{'initial_speed': [1., 2., 3., 4.]}]}}},
              'resources': {'battery': {'initial_charge_ah': 17.}, 'storage': {'initial_used_bytes': [1., 2.]},
                            'thermal': None, 'initial_propellant_kg': 19., 'cryocooler_available': False}}
    _, record = make_input(planner, snapshot, config)
    assert restore_intent(record).snapshot.config == config
    assert len(record['training_adapter']['inputs']['resource_core_sha256']) == 64


def test_custom_domain_uses_common_graph_mask_and_decoder_entrypoints(planner):
    from planner.plugins.training.graph_transformer.environment.masks import hard_mask
    from planner.plugins.training.graph_transformer.model.network import tensor_graph
    intent, record = make_input(planner)
    plugins = planner.registry.application_plugins()
    assert build_graph(intent, plugins=plugins) == record['graph']
    assert hard_mask(intent, [], plugins=plugins)['mask'] == [True, True, False]
    state = prefix_state(intent, [], [{'time_s': 0., 'temperature_k': 15.}], plugins=plugins)
    assert state[2*STATE_FEATURES.index('temperature_k'):2*STATE_FEATURES.index('temperature_k')+2] == [15., 1.]
    normalization = {name: {'mean': [0.]*width, 'scale': [1.]*width}
                     for name, width in (('node', len(NODE_FEATURES)), ('edge', len(EDGE_FEATURES)))}
    tensors = tensor_graph(record['graph'], normalization, ['fixture'])
    assert tensors['goal_count'] == 2 and tuple(tensors['nodes'].shape) == (3, len(NODE_FEATURES))


def test_input_contract_checks_saved_versions_without_current_plugin(planner, tmp_path):
    _, record = make_input(planner)
    reference = publish_json(planner, 'training-instance', record)
    planner.registry.plugins = ()
    planner.registry.engines.clear()
    assert read_instance(planner, reference) == record
    store = planner.artifact_store
    store.save(planner.project.name, planner.project)
    bundle = store.export_bundle(planner.project.name, tmp_path/'input.tar.gz')
    restored = store.import_bundle('copy', bundle)
    assert read_instance(NS(project=restored, artifact_store=store), reference) == record


def test_custom_domain_reaches_decoder_with_fixed_model_output(planner):
    """Training §1: полные действия неизвестного прибора, без управления физикой."""
    from planner.plugins.training.graph_transformer.inference.engine import MODES, decode_proposals
    class CompleteActionDomain(FixtureTrainingDomain):
        def hard_mask(self, intent, prefix, **kwargs):
            result = super().hard_mask(intent, prefix, **kwargs)
            for action in result['actions']:
                if action is not None:
                    goal = intent.goals.get(action.goal_id)
                    action.start_s += .25
                    action.parameters = deepcopy(goal.parameters)
                    action.resources = list(goal.resources)
            return result

    intent, _ = make_input(planner, adapter=CompleteActionDomain())
    intent.snapshot.time_quantum_s = .25
    intent.snapshot.config['environment_series'] = [{'time_s': 0., 'value': .5}, {'time_s': 3., 'value': .75}]
    intent.snapshot.config['objectives'] = [{'name': 'quality', 'source': 'science', 'metric': 'quality', 'unit': '1', 'direction': 'max'}]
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
    teacher_episode(planner, reference, actions)


def test_duplicate_or_missing_training_provider_is_explicit():
    plugins = [ApplicationPlugin(name=name, training_domains={'laboratory': FixtureTrainingDomain()}) for name in ('one', 'two')]
    with pytest.raises(PlannerError, match='PLUGIN_TRAINING_INVALID'):
        validate_plugins(plugins)
    with pytest.raises(PlannerError, match='TRAINING_DOMAIN_UNSUPPORTED'):
        training_domain('laboratory', plugins=())


def test_generator_preserves_the_supplied_prototype(planner, monkeypatch):
    from planner.plugins.training.graph_transformer.data.batches import production as dataset
    intent, _ = make_input(planner)
    original = intent.to_dict()
    monkeypatch.setattr(dataset, 'software_manifest', lambda **kwargs: {'fixture': '1'})
    output = dataset.generate_instances(planner, {'max_instances': 1, 'families': [{'family_id': 'family', 'split': 'train',
        'instances': 1, 'seed': 11, 'intent': intent.to_dict()}]})
    rows = list(iter_records(planner, by_role(output, 'instances-index')))
    record = read_instance(planner, rows[0]['reference'])
    assert intent.to_dict() == original
    assert output.provenance['requested_size'] == {'instance_count': 1, 'family_counts': {'family': 1}, 'split_counts': {'train': 1}}
    assert output.provenance['instance_count'] == 1
    assert record['intent']['snapshot']['domain'] == 'laboratory' and record['graph']['goal_ids'][0] == 'z'


def test_seed_reproduces_instance_bytes_and_parameter_draws_without_solver(planner, monkeypatch):
    from copy import deepcopy

    from planner.plugins.training.graph_transformer.data.batches import production as dataset
    intent, _ = make_input(planner)
    intent.snapshot.config['fixture_parameter'] = 0.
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
