"""Training §§9/11: заданные записи и подставные L2/L3, без solver/обучения."""

from copy import deepcopy
from types import SimpleNamespace as NS

import numpy as np
import pytest

from planner.domain import (
    Action,
    EngineProfile,
    ExperimentIntent,
    Goals,
    ObservationGoal,
    ScenarioSnapshot,
    ScheduleCandidate,
)
from planner.domain.plans import schedule_hash
from planner.errors import PlannerError
from planner.plugins.training.core.storage import by_role, iter_records, publish_json, read_json

from planner.plugins.training.graph_transformer.data.episode_contract import validate_episode
from planner.plugins.training.graph_transformer.data.episodes import episode_record as build_episode
from planner.plugins.training.graph_transformer.data.episodes import pack_masks, unpack_masks

from planner.plugins.training.graph_transformer.model.graph import STATE_FEATURES
from tests.planner.training.graph_transformer.data.test_dataset_manifest import manifest_factory


@pytest.fixture
def ready_episode(manifest_factory, monkeypatch):
    """План/маски/состояния задаются буквально; проверяем только их транспорт."""
    from planner.plugins.training.graph_transformer.data import episodes
    planner, _ = manifest_factory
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
    from planner.plugins.training.graph_transformer.data.instance_contract import build_instance
    instance = build_instance(planner, intent, instance_id='input', family_id='family', split='train')
    graph = instance['graph']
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
        return build_episode(planner, row), row

    labels = {'simulation_success': False, 'status': 'simulation_failure', 'physical_outcome': {'memory_bytes': 12.},
              'physical_label_sources': {'schema_version': 'physical-label-sources-1.0', 'execution': {}, 'telemetry': {},
                  'state': {'memory_bytes': {'path': ['memory_bytes'], 'producer': 'laboratory.storage',
                      'quantity': 'used', 'unit': 'byte', 'fidelity': 'literal_fixture'}}},
              'science': None, 'objectives': None, 'state_features': [], 'full_native_calls': 0,
              'violations': [{'code': 'FIXTURE_FAILURE'}],
              'provenance': {'instance_hash': instance_ref.sha256, 'plan_hash': schedule_hash(plan), 'seed': 42}}
    return NS(planner=planner, make=make, record=record, labels=labels, state=state, graph=graph, plan=plan)


def test_canonical_episode_keeps_plan_generator_and_unknown_results(ready_episode):
    data = ready_episode
    value, _ = data.make()
    assert validate_episode(value, graph=data.graph) is value
    assert value['generator']['engine_version'] == '7.0'
    assert value['generator']['parameters'] == {'iterations': 3}
    assert value['teacher_actions'] == [0, 1, 2]
    assert len(value['plan']) == 3  # дополнительный control не потерян
    assert [row['name'] for row in value['plan']] == ['two', 'control', 'one']
    assert value['objective_vector_fast'] == {'duration_s': 3.}
    assert value['initial_state']['elapsed_s'] == 0.
    assert value['initial_state']['battery_charge_ah'] is None
    assert value['simulation'] is value['science_evaluation'] is value['simulation_success'] is None
    assert 'intent' not in value and 'telemetry' not in value
    assert value['provenance']['generator_metadata'] == 'recorded'


@pytest.mark.parametrize('outcome', [None, False, True])
def test_unavailable_failed_and_successful_simulation_remain_distinct(ready_episode, outcome):
    data = ready_episode
    labels = deepcopy(data.labels)
    labels['simulation_success'] = outcome
    value, _ = data.make(labels)
    assert value['simulation_success'] is outcome
    assert value['simulation_summary']['status'] == labels['status']
    assert value['violations'] == [{'code': 'FIXTURE_FAILURE'}]
    if outcome is None:
        assert value['simulation'] is None
    else:
        assert value['simulation']['success'] is outcome
        assert value['simulation']['final_state'] == {'memory_bytes': 12.}
    assert value['science_evaluation'] is None


def test_science_is_referenced_and_does_not_become_a_fast_objective(ready_episode):
    data = ready_episode
    labels = deepcopy(data.labels)
    labels.update(simulation_success=True, science={'fidelity': 'synthetic', 'metrics': {'measured': 2.}, 'inference': {'covariance': [[.2]]}},
                  objectives={'measured': 2., 'missing': None, 'flag': True})
    labels['science']['provenance'] = {'training_labels': {'metrics': {'measured': {
        'producer': 'laboratory.ready', 'quantity': 'measured', 'unit': '1', 'fidelity': 'synthetic',
        'label_kind': 'validated_science_outcome'}}}}
    data.plan.scenario.config['objectives'] = [{'name': 'measured', 'source': 'science', 'metric': 'measured', 'unit': '1', 'direction': 'max'}]
    labels['provenance']['plan_hash'] = schedule_hash(data.plan)
    value, _ = data.make(labels)
    source = value['science_evaluation']
    assert source['reference'] == value['evaluation_ref'] and source['field'] == 'science'
    assert read_json(data.planner, source['reference'])[source['field']] == labels['science']
    assert 'inference' not in source
    assert value['objective_vector_fast'] == {'duration_s': 3.}
    assert value['metrics']['objective:measured'] == 2.
    assert 'objective:missing' not in value['metrics'] and 'objective:flag' not in value['metrics']


def test_saved_measured_states_require_the_same_action_sequence(ready_episode):
    data = ready_episode
    labels = deepcopy(data.labels)
    labels['state_features'] = [list(data.state) for _ in range(3)]
    labels['state_goal_ids'] = ['one', 'two']
    labels['state_features'][0][8:10] = [19., 1.]  # battery_charge_ah
    value, _ = data.make(labels)
    assert value['initial_state']['battery_charge_ah'] == 19.
    labels['state_goal_ids'].reverse()
    with pytest.raises(PlannerError, match='TRAINING_EPISODE_SOURCE_MISMATCH'):
        data.make(labels)


@pytest.mark.parametrize('field', ['instance_hash', 'plan_hash', 'seed'])
def test_wrong_label_provenance_is_rejected(ready_episode, field):
    labels = deepcopy(ready_episode.labels)
    labels['provenance'][field] = 'wrong'
    with pytest.raises(PlannerError, match='TRAINING_EPISODE_SOURCE_MISMATCH'):
        ready_episode.make(labels)


def test_structurally_valid_but_physically_rejected_plan_is_not_a_policy_target(ready_episode):
    ready_episode.record.update(label_scope='physical', status='INFEASIBLE')
    value, _ = ready_episode.make()
    assert value['structural_feasible']
    assert value['provenance']['physical_teacher_status'] == 'INFEASIBLE'
    assert not any(value['policy_eligible'])
    assert 'policy' not in value['label_sources']
    value['policy_eligible'][0] = True
    with pytest.raises(PlannerError, match='TRAINING_EPISODE_INVALID'):
        validate_episode(value)


def test_old_generator_metadata_is_explicitly_unknown_not_current_version(ready_episode):
    data = ready_episode
    data.record['generator'] = {}
    del data.record['generator_parameters']
    value, _ = data.make()
    assert value['generator']['engine_version'] is value['generator']['parameters'] is None
    assert value['provenance']['generator_metadata'] == 'incomplete_archive'
    data.record['generator'] = {'model_hash': 'a'*64}
    data.record['generator_parameters'] = {'search': {'beam_width': 2}}
    data.record['perturbation'] = {'kind': 'drop', 'seed': 11}
    value, _ = data.make()
    assert value['generator']['engine_version'] == 'sha256:' + 'a'*64
    assert value['generator']['parameters']['perturbation'] == {'kind': 'drop', 'seed': 11}


@pytest.mark.parametrize('field', ['generator', 'plan', 'initial_state', 'state_trace_summary', 'valid_action_masks',
                                 'teacher_actions', 'objective_vector_fast', 'simulation', 'science_evaluation', 'violations', 'provenance'])
def test_required_specification_fields_cannot_disappear(ready_episode, field):
    value, _ = ready_episode.make()
    del value[field]
    with pytest.raises(PlannerError, match='TRAINING_EPISODE_INVALID'):
        validate_episode(value)


@pytest.mark.parametrize('change', ['target', 'early_eos', 'policy', 'states', 'flag', 'initial', 'fast', 'nonfinite',
                                  'false_simulation', 'science_without_simulation', 'action_dictionary', 'metadata',
                                  'integral_float_target', 'generator_version'])
def test_inconsistent_episode_is_rejected(ready_episode, change):
    value, _ = ready_episode.make()
    if change == 'target': value['teacher_actions'][0] = 1
    elif change == 'early_eos': value['teacher_actions'][0] = 2
    elif change == 'policy': value['policy_eligible'][0] = False
    elif change == 'states': value['state_trace_summary'].pop()
    elif change == 'flag': value['state_trace_summary'][1][1] = .5
    elif change == 'initial': value['initial_state']['elapsed_s'] = 1.
    elif change == 'fast': value['objective_vector_fast']['duration_s'] = 2.
    elif change == 'nonfinite': value['metrics']['bad'] = float('nan')
    elif change == 'false_simulation': value['simulation_success'] = False
    elif change == 'science_without_simulation':
        value['science_evaluation'] = {'reference': value['plan_ref'], 'field': 'science', 'fidelity': 'synthetic'}
    elif change == 'action_dictionary': value['action_goal_ids'].reverse()
    elif change == 'integral_float_target': value['teacher_actions'][0] = 0.
    elif change == 'generator_version': value['generator']['engine_version'] = 'other'
    else: value['generator']['engine_version'] = None
    with pytest.raises(PlannerError, match='TRAINING_EPISODE_INVALID'):
        validate_episode(value, graph=ready_episode.graph)


def test_packed_mask_roundtrip_non_byte_aligned_and_empty_rows():
    rows = [[True, False, True], [False, False, False], [False, True, True]]
    packed = pack_masks(rows)
    restored = unpack_masks(packed)
    assert restored.dtype == np.bool_ and restored.tolist() == rows
    assert packed['shape'] == [3, 3] and len(packed['bits']) == 4


@pytest.mark.parametrize('width', [1, 3, 8, 11, 16])
def test_streaming_masks_match_byte_format_across_row_boundaries(width):
    import base64
    rows = [[(step + column) % 3 == 0 for column in range(width)] for step in range(5)]
    packed = pack_masks(iter(rows))
    expected = base64.b64encode(np.packbits(np.asarray(rows), bitorder='little').tobytes()).decode()
    assert packed == {'shape': [5, width], 'bits': expected}
    assert unpack_masks(packed).tolist() == rows


@pytest.mark.parametrize('rows', [[], [[]], [[True], [False, True]], [[[True]]]])
def test_empty_or_ragged_masks_are_rejected(rows):
    with pytest.raises(PlannerError, match='TRAINING_MASK_INVALID'):
        pack_masks(rows)


def test_teacher_records_capture_actual_generator_configuration(ready_episode, monkeypatch):
    from planner.domain import TrainingInstances
    from planner.plugins.training.core.storage import publish_records
    from planner.plugins.training.graph_transformer.data import production as dataset
    data = ready_episode
    source = data.record
    index, _ = publish_records(data.planner, 'instances-index', [{
        'instance_id': source['instance_id'], 'family_id': source['family_id'], 'split': 'train',
        'reference': source['instance_ref']}])
    class ReadyScheduler:
        def __init__(self, physical_checks):
            assert physical_checks is False
            self.spec = data.planner.registry.get('scheduler', 'fixture-scheduler').spec.clone()
            self.spec.plugin_version = 'saved-version'
        def plan(self, intent):
            return data.plan
    data.planner.registry.engines['scheduler', 'fixture-scheduler'] = ReadyScheduler(False)
    monkeypatch.setattr(dataset, 'software_manifest', lambda **kwargs: {'fixture': 'version'})
    teachers = dataset.solve_teacher(data.planner, TrainingInstances(name='ready', artifacts=[index]), restarts=2)
    plans = [read_json(data.planner, row['reference']) for row in iter_records(data.planner, by_role(teachers, 'plans-index'))]
    assert len(plans) == 2
    assert [plan['generator_parameters']['restart'] for plan in plans] == [0, 1]
    assert all(plan['generator_version'] == 'saved-version' for plan in plans)
    assert all(plan['generator_parameters']['physical_checks'] is False for plan in plans)


@pytest.mark.parametrize('mask', [
    {'shape': [10**12, 10**12], 'bits': 'AA=='}, {'shape': [True, 1], 'bits': 'AA=='},
    {'shape': [-1, 8], 'bits': 'AA=='}, {'shape': [1, 1, 1], 'bits': 'AA=='},
    {'shape': [1, 1], 'bits': '/w=='}, {'shape': [1, 1], 'bits': 'AAA='},
    {'shape': [1, 1], 'bits': 'AB=='}, {'shape': [1, 1], 'bits': '$$$$'},
])
def test_bad_mask_is_rejected_before_unpacked_allocation(monkeypatch, mask):
    def forbidden(*args, **kwargs):
        pytest.fail('Unpack allocation must not occur')
    monkeypatch.setattr(np, 'unpackbits', forbidden)
    with pytest.raises(PlannerError, match='TRAINING_MASK_INVALID'):
        unpack_masks(mask)


def test_bad_episode_is_rejected_before_tensor_creation(ready_episode, monkeypatch):
    from planner.plugins.training.graph_transformer.learning import trainer as learning
    value, _ = ready_episode.make()
    value['teacher_actions'][0] = 100
    def forbidden(*args, **kwargs):
        pytest.fail('Tensor/model allocation must not occur')
    monkeypatch.setattr(learning, 'tensor_graph', forbidden)
    with pytest.raises(PlannerError, match='TRAINING_EPISODE_INVALID'):
        learning.episode_forward(ready_episode.planner, forbidden, {}, value)


def test_teacher_forcing_forwards_whole_episode_once(ready_episode, monkeypatch):
    from planner.plugins.training.graph_transformer.learning import trainer as learning
    value, _ = ready_episode.make()
    calls = []
    monkeypatch.setattr(learning, 'tensor_graph', lambda *args: {'ready': True})
    monkeypatch.setattr(learning, 'tensor_states', lambda states, *args: states)
    def model(graph, states, prefix, masks):
        calls.append((graph, states, prefix.tolist(), masks.tolist()))
        return {'fixture': True}
    output, targets = learning.episode_forward(ready_episode.planner, model,
        {'normalization': {}, 'type_vocabulary': [], 'head_label_sources': {
            head: {'source': origin, 'counts': {'train': 1}} for head, origin in value['label_sources'].items()}}, value, policy=True)
    assert output == {'fixture': True} and targets.tolist() == [0, 1, 2]
    assert len(calls) == 1 and calls[0][2] == [0, 1]
    assert len(calls[0][1]) == len(calls[0][3]) == 3


def test_prefix_index_contains_only_identity_step_and_split(manifest_factory):
    from collections import Counter
    planner, make = manifest_factory
    dataset, _ = make()
    episodes = list(iter_records(planner, by_role(dataset, 'episodes-index')))
    prefixes = list(iter_records(planner, by_role(dataset, 'prefix-index')))
    assert {row['episode_id'] for row in episodes} == {row['episode_id'] for row in prefixes}
    assert all(set(row) == {'episode_id', 'step_index', 'split'} for row in prefixes)
    assert len(prefixes) == dataset.manifest['prefix_count']
    expected = []
    for row in episodes:
        episode = validate_episode(read_json(planner, row['reference']))
        expected.extend((row['episode_id'], step, row['split'])
                        for step in range(len(episode['teacher_actions'])))
    assert Counter((row['episode_id'], row['step_index'], row['split']) for row in prefixes) == Counter(expected)


def test_episode_artifact_survives_transfer_without_reading_physics(ready_episode, tmp_path):
    data = ready_episode
    value, _ = data.make(data.labels)
    ref = publish_json(data.planner, 'training-episode', value)
    store = data.planner.artifact_store
    store.save(data.planner.project.name, data.planner.project)
    archive = store.export_bundle(data.planner.project.name, tmp_path/'episode.tar.gz')
    restored = store.import_bundle('copy', archive)
    context = NS(artifact_store=store, project=restored)
    assert validate_episode(read_json(context, ref)) == value
    assert read_json(context, value['instance_ref'])['instance_id'] == value['instance_id']
    assert read_json(context, value['plan_ref'])['plan_id'] == value['episode_id']
    assert read_json(context, value['simulation']['reference'])['simulation_success'] is False
