"""Training §5: аналитические запреты на двух действиях; без физики/solver/обучения."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from planner.domain import (
    Action,
    BlockContract,
    BlockPlacement,
    ConstraintSpec,
    PlanNode,
    ScheduleCandidate,
    TimeWindow,
)
from planner.domain.hierarchy import configuration_hash, node_hash, template_actions_at_placement
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.training.graph_transformer.environment.masks import builtin_hard_mask
from planner.plugins.training.graph_transformer.inference import engine as inference
from tests.planner.training.graph_transformer.data.test_training_episode_contract import ready_episode
from tests.planner.training.graph_transformer.data.test_training_instance_contract import input_factory
from tests.planner.training.graph_transformer.environment.test_training_runtime_contract import runtime_fixture
from tests.planner.training.graph_transformer.environment.test_training_teacher_contract import teacher_fixture
from tests.planner.training.graph_transformer.inference.test_training_inference_modes import GUIDED, TEACHER, policy_fixture


def action(goal, start=0., **fields):
    return Action(name=goal.name, goal_id=goal.name, target_id=goal.target_id, kind=goal.kind,
                  duration_s=goal.duration_s, resources=list(goal.resources), parameters=deepcopy(goal.parameters), start_s=start, **fields)


def nested(intent, *, parallel=False):
    sources = [action(goal, start=0. if parallel else float(i)) for i, goal in enumerate(intent.goals.get_items())]
    child = PlanNode(name='child', level='routine', actions=sources,
        constraints=[ConstraintSpec(name='local-time', kind='hard', approval_state='released',
            units={'start': 's', 'duration': 's'}, expression={'kind': 'formula', 'source': 'start <= 1'})])
    intent.blocks = [BlockPlacement(name='placed', start_s=2., node=PlanNode(name='parent', level='block', children=[child]),
        action_map={'child/' + source.name: source.name for source in sources}, goal_map={source.goal_id: source.goal_id for source in sources})]
    return template_actions_at_placement(intent.blocks[0], scenario=intent.scenario)


def block_move(intent, start):
    nested(intent)
    node = intent.blocks[0].node
    node.contract = BlockContract(name='literal-contract', validated_config_hashes=[configuration_hash(intent.scenario)])
    node.mode = 'FROZEN'
    node.provenance = {'content_hash': node_hash(node)}
    intent.decisions['block_starts_s'] = {'placed': start}


@pytest.mark.parametrize('kind,reason', [('window', '1638_WINDOW_PRECEDENCE_OR_ALREADY_SELECTED'),
    ('capacity', '1025_RESOURCE_CAPACITY'), ('compatibility', '0006_ACTION_INCOMPATIBLE'),
    ('mutex', '1038_RESOURCE_OVERLAP'), ('formula', '0240_CUSTOM_CONSTRAINT'), ('source', '1258_SOURCE_DISABLED'),
    ('dynamic', '0560_KNOWN_DYNAMIC_VIOLATION')])
def test_known_hard_violation_cannot_be_masked_in(input_factory, kind, reason):
    _, make = input_factory
    intent, _ = make()
    first, second = intent.goals.get_items()
    kwargs = {}
    if kind == 'window': first.windows = [TimeWindow(name='late', start_s=10., end_s=11.)]
    elif kind == 'capacity':
        first.resources = ['r']; first.parameters = {'resource_demands': {'r': 2.}}
        intent.scenario.config['concurrent_actions'] = {'resource_limits': {'r': {'capacity': 1., 'unit': '1'}}}
    elif kind in ('compatibility', 'mutex'):
        if kind == 'mutex': first.resources = second.resources = ['exclusive']
        else: intent.scenario.config['concurrent_actions'] = {'compatible_pairs': []}
        intent.scenario.config['locked_actions'] = [action(second).to_dict()]
    elif kind == 'formula':
        intent.scenario.config['constraints'] = [{'name': 'start-rule', 'kind': 'hard', 'approval_state': 'released',
            'units': {'start': 's', 'duration': 's'}, 'expression': {'kind': 'formula', 'goal_ids': [first.name], 'source': 'start >= 4'}}]
    elif kind == 'source': intent.scenario.config['sources'] = [{'source_id': first.target_id, 'enabled': False}]
    else: kwargs['dynamic_forbidden'] = [first.name]
    original = deepcopy(intent.to_dict())
    result = builtin_hard_mask(intent, [], **kwargs)
    assert not result['mask'][0] and reason in result['reasons'][0]
    assert not result['mask'][-1]
    assert intent.to_dict() == original


def test_precedence_requires_predecessor_and_actual_gap(input_factory):
    _, make = input_factory
    intent, _ = make()
    intent.scenario.config['constraints'] = [{'name': 'order', 'kind': 'hard', 'approval_state': 'released',
        'expression': {'kind': 'precedence', 'before': 'z', 'after': 'a', 'min_gap_s': 2., 'max_gap_s': 2.}}]
    initial = builtin_hard_mask(intent, [])
    assert initial['mask'] == [True, False, False]
    second = builtin_hard_mask(intent, [initial['actions'][0]])
    assert second['mask'] == [False, True, False] and second['actions'][1].start_s == 3.
    assert builtin_hard_mask(intent, [initial['actions'][0]], proposed_starts={'a': 4.})['mask'][1] is False


@pytest.mark.parametrize('damage', ['missing', 'changed'])
def test_eos_cannot_drop_or_change_optional_locked_action(input_factory, damage):
    _, make = input_factory
    intent, _ = make()
    for goal in intent.goals.get_items(): goal.optional = True
    fixed = action(intent.goals.get('z'))
    intent.scenario.config['locked_actions'] = [fixed.to_dict()]
    prefix = []
    if damage == 'changed':
        fixed.duration_s = 2.; prefix = [fixed]
    result = builtin_hard_mask(intent, prefix)
    assert not result['mask'][-1] and '0646_LOCKED_PLAN' in result['reasons'][-1]


def test_fixed_parallel_actions_are_allowed_only_by_external_resource_checker(input_factory):
    _, make = input_factory
    intent, _ = make()
    actions = [action(goal) for goal in intent.goals.get_items()]
    intent.scenario.config['locked_actions'] = [a.to_dict() for a in actions]
    first = builtin_hard_mask(intent, [])
    second = builtin_hard_mask(intent, [first['actions'][0]])
    assert second['mask'][1] and second['actions'][1].start_s == 0.
    assert builtin_hard_mask(intent, actions)['mask'][-1]
    intent.scenario.config['concurrent_actions'] = {'compatible_pairs': []}
    assert not builtin_hard_mask(intent, actions)['mask'][-1]


def test_new_actions_start_after_frozen_past_but_locked_history_remains_selectable(input_factory):
    _, make = input_factory
    intent, _ = make()
    intent.scenario.config['past_until_s'] = 3.
    assert builtin_hard_mask(intent, [])['actions'][0].start_s == 3.
    fixed = action(intent.goals.get('z'))
    intent.scenario.config['locked_actions'] = [fixed.to_dict()]
    initial = builtin_hard_mask(intent, [])
    assert initial['mask'][0] and initial['actions'][0].start_s == 0.
    second = builtin_hard_mask(intent, [initial['actions'][0]])
    assert second['mask'][1] and second['actions'][1].start_s == 3.


@pytest.mark.parametrize('parallel', [True, False])
def test_nested_block_members_keep_original_placement_and_constraints(input_factory, parallel):
    _, make = input_factory
    intent, _ = make()
    expected = nested(intent, parallel=parallel)
    original = deepcopy(intent.to_dict())
    prefix = []
    for index, expected_action in enumerate(expected):
        result = builtin_hard_mask(intent, prefix)
        assert result['mask'][index], result['reasons']
        assert result['actions'][index].to_dict() == expected_action.to_dict()
        prefix.append(result['actions'][index])
    assert builtin_hard_mask(intent, prefix)['mask'][-1]
    prefix[1].start_s = 5.  # Нарушает локальное start <= 1 дочернего узла.
    broken = builtin_hard_mask(intent, prefix)
    assert not broken['mask'][-1] and '0136_BLOCK_CONSTRAINT' in broken['reasons'][-1]
    assert intent.to_dict() == original


def test_eos_cannot_omit_optional_block_members(input_factory):
    _, make = input_factory
    intent, _ = make()
    nested(intent)
    for goal in intent.goals.get_items(): goal.optional = True
    result = builtin_hard_mask(intent, [])
    assert not result['mask'][-1] and '0138_BLOCK_CONTENT_CHANGED' in result['reasons'][-1]


def test_soft_preference_never_removes_hard_masked_action_or_rescues_forbidden_one(input_factory):
    _, make = input_factory
    intent, _ = make()
    intent.scenario.config['constraints'] = [{'name': 'preference', 'kind': 'soft', 'approval_state': 'released',
        'units': {'suitability': '1'}, 'expression': {'kind': 'formula', 'goal_ids': ['z'], 'source': 'start >= 8', 'unsatisfied_suitability': .01}}]
    assert builtin_hard_mask(intent, [])['mask'] == [True, True, False]
    intent.goals.get('z').windows = [TimeWindow(name='outside', start_s=10., end_s=11.)]
    assert not builtin_hard_mask(intent, [])['mask'][0]


@pytest.mark.parametrize('mode', ['neural_proposal_gds_repair', 'neural_guided_search'])
def test_neural_repair_receives_complete_block_contract(runtime_fixture, monkeypatch, mode):
    data = runtime_fixture
    actions = nested(data.intent)
    data.bundle.contract['head_label_sources']['policy'] = {'trained': True}
    monkeypatch.setattr(inference, 'decode_proposals', lambda *args: ([{'actions': actions}], {}))
    blocks = [block.to_dict() for block in data.intent.blocks]
    seen = []
    def repair(engine, plan, feedback):
        seen.append(plan)
        assert [block.to_dict() for block in plan.blocks] == blocks
        assert all(a is not b for a, b in zip(plan.blocks, data.intent.blocks))
        return check_schedule(plan)
    monkeypatch.setattr(data.solver, 'repair', repair)
    result = inference.infer_schedule(data.planner, data.entry, data.intent, {'mode': mode}, bundle=data.bundle)
    assert seen and result.status == 'FEASIBLE'
    assert [block.to_dict() for block in data.intent.blocks] == blocks


@pytest.mark.parametrize('moved,damage', [(False, False), (False, True), (True, False), (True, True)])
def test_dataset_restore_rechecks_nested_contract_and_applies_l1_block_start(input_factory, moved, damage):
    from planner.domain.block_decisions import prepare_block_starts
    from planner.plugins.training.core.storage import publish_json
    from planner.plugins.training.graph_transformer.data.instance_contract import build_instance
    from planner.plugins.training.graph_transformer.data.production import restore_plan
    planner, make = input_factory
    intent, _ = make()
    if moved: block_move(intent, 4.)
    else: nested(intent)
    original = deepcopy(intent.to_dict())
    prepared = prepare_block_starts(intent)
    actions = template_actions_at_placement(prepared.blocks[0], scenario=prepared.scenario)
    if damage: actions[-1].start_s += 2.
    record = build_instance(planner, intent, instance_id='with-block', family_id='block-family', split='train')
    ref = publish_json(planner, 'training-instance', record)
    _, restored_intent, result = restore_plan(planner, {'instance_ref': ref.to_dict(), 'plan_id': 'literal',
                                                      'actions': [a.to_dict() for a in actions]})
    assert [b.to_dict() for b in result.blocks] == [b.to_dict() for b in prepared.blocks]
    assert result.status == ('INFEASIBLE' if damage else 'FEASIBLE')
    assert restored_intent.blocks[0].start_s == (4. if moved else 2.)
    assert intent.to_dict() == original


def test_invalid_l1_block_placement_survives_restoration_as_negative_example(input_factory):
    from planner.plugins.training.core.storage import publish_json
    from planner.plugins.training.graph_transformer.data.instance_contract import build_instance
    from planner.plugins.training.graph_transformer.data.production import restore_plan
    planner, make = input_factory
    intent, _ = make()
    block_move(intent, 20.)
    original_actions = template_actions_at_placement(intent.blocks[0], scenario=intent.scenario)
    record = build_instance(planner, intent, instance_id='invalid-block', family_id='invalid-family', split='train')
    ref = publish_json(planner, 'training-instance', record)
    _, _, result = restore_plan(planner, {'instance_ref': ref.to_dict(), 'plan_id': 'literal',
        'actions': [a.to_dict() for a in original_actions]})
    assert result.status == 'INFEASIBLE' and result.checked_hash is None
    assert '0135_BLOCK_BOUNDS' in [v.code for v in result.violations]
    assert [a.to_dict() for a in result.actions] == [a.to_dict() for a in original_actions]


def test_inference_materializes_l1_block_start_before_neural_search(runtime_fixture, monkeypatch):
    data = runtime_fixture
    block_move(data.intent, 4.)
    original = deepcopy(data.intent.to_dict())
    def proposals(planner, bundle, intent, graph, configuration):
        assert intent.blocks[0].start_s == 4.
        return ([{'actions': template_actions_at_placement(intent.blocks[0], scenario=intent.scenario)}], {})
    monkeypatch.setattr(inference, 'decode_proposals', proposals)
    monkeypatch.setattr(data.solver, 'repair', lambda engine, plan, feedback: check_schedule(plan))
    result = inference.infer_schedule(data.planner, data.entry, data.intent,
                                     {'mode': 'neural_proposal_gds_repair'}, bundle=data.bundle)
    assert result.status == 'FEASIBLE' and result.blocks[0].start_s == 4.
    assert data.intent.to_dict() == original


def test_aggregation_keeps_blocks_in_checker_and_saved_record(teacher_fixture, monkeypatch):
    from planner.domain.block_decisions import prepare_block_starts
    from planner.plugins.training.core.storage import by_role, iter_records, read_json
    from planner.plugins.training.graph_transformer.data.instance_contract import build_instance
    from planner.plugins.training.graph_transformer.data.production import restore_plan
    from planner.plugins.training.graph_transformer.workflow import aggregation
    data = teacher_fixture
    block_move(data.intent, 4.)
    record = build_instance(data.planner, data.intent, instance_id='block', family_id='block-family', split='train')
    prepared = prepare_block_starts(data.intent)
    def teacher(intent):
        return check_schedule(ScheduleCandidate(name='literal', scenario=prepared.scenario.clone(), goals=prepared.goals.clone(),
            blocks=[b.clone() for b in prepared.blocks], actions=template_actions_at_placement(prepared.blocks[0], scenario=prepared.scenario)))
    monkeypatch.setattr(data.engine, 'plan', teacher)
    entry = NS(state='EXPERIMENTAL', contract={'weights_sha256': 'a'*64, 'parameter_count': 1, 'regression_heads': [],
        'trained_stages': ['gds_imitation_pretrain', 'simulator_value_training', 'pairwise_ranking']})
    monkeypatch.setattr(inference, 'ModelBundle', lambda *args: NS(contract=entry.contract, ood=lambda *args, **kwargs: {'detected': False}))
    monkeypatch.setattr(inference, 'value_prediction', lambda *args, **kwargs: {'metrics': {}})
    def proposal(planner, bundle, intent, graph, configuration):
        assert intent.blocks[0].start_s == 4.
        actions = template_actions_at_placement(intent.blocks[0], scenario=intent.scenario)
        actions[-1].start_s += 1.  # Нарушает frozen block; запись должна остаться отрицательной.
        return ([{'actions': actions}], {})
    monkeypatch.setattr(inference, 'decode_proposals', proposal)
    config = {'max_ensemble_parameters': 1, 'max_instances': 1, 'max_proposals_per_model': 1,
              'max_rollouts': 0, 'selection_priority': ['ood'], 'search': {}, 'seed': 7}
    teachers = aggregation.collect_model_plans(data.planner, data.instances(record), [entry], config)
    plans = [read_json(data.planner, row['reference']) for row in iter_records(data.planner, by_role(teachers, 'plans-index'))]
    assert len(plans) == 2
    assert [(p['generator_id'], p['status']) for p in plans] == [('REFERENCE_SOLVER', 'FEASIBLE'), ('NEURAL_POLICY', 'INFEASIBLE')]
    assert '0138_BLOCK_CONTENT_CHANGED' in [v['code'] for v in plans[-1]['violations']]
    restored = restore_plan(data.planner, plans[-1])[2]
    assert restored.status == 'INFEASIBLE' and restored.blocks[0].start_s == 4.


@pytest.mark.parametrize('empty', [False, True])
def test_imitation_cannot_reenable_forbidden_teacher_target(ready_episode, monkeypatch, empty):
    import torch

    from planner.plugins.training.graph_transformer.data.episodes import pack_masks
    from planner.plugins.training.graph_transformer.learning import trainer as learning
    data = ready_episode
    episode, _ = data.make()
    rows = [[False, not empty, False], [False, True, False], [False, False, True]]
    episode['valid_action_masks'] = pack_masks(rows)
    episode['policy_eligible'][0] = False
    calls = []
    monkeypatch.setattr(learning, 'tensor_graph', lambda *args: {})
    monkeypatch.setattr(learning, 'tensor_states', lambda *args: None)
    def model(graph, states, targets, masks):
        calls.append(masks)
        if masks is None: return {}
        assert masks.tolist() == rows
        return {'policy_log_probability': (masks.float() / masks.sum(dim=1, keepdim=True)).log()}
    manifest = {'normalization': {}, 'type_vocabulary': [], 'head_label_sources': {
        head: {'source': origin, 'counts': {'train': 1}} for head, origin in episode['label_sources'].items()}}
    loss, metrics = learning.episode_loss(data.planner, model, manifest, episode, 'gds_imitation_pretrain', {}, 'cpu')
    assert len(calls) == 1
    if empty:
        assert calls[0] is None and loss is None and metrics['_label_heads'] == []
    else:
        assert float(loss) == 0. and not loss.requires_grad and metrics['_label_heads'] == ['policy']
    assert episode['valid_action_masks'] == pack_masks(rows)


@pytest.mark.parametrize('mode', inference.MODES)
def test_measured_dynamic_feedback_reaches_external_repair_before_final_validation(policy_fixture, monkeypatch, mode):
    from planner.domain import (
        DynamicConstraintFeedback,
        ScienceEvaluation,
        SyntheticDataset,
        TwinRunResult,
        Violation,
    )
    from planner.domain.plans import schedule_hash
    from planner.plugins.scheduler.optimization.learned import LearnedScheduler
    data = policy_fixture
    planner = data.planner
    planner.registry.register(LearnedScheduler(planner))
    data.intent.scenario.profile.scheduler = 'learned'
    data.intent.scenario.profile.observation = 'fixture-observation'
    data.intent.scenario.profile.science = 'fixture-science'
    data.intent.scenario.config['learned_scheduler'] = {'model_entry': data.entry.name,
        'search': {**GUIDED, **(TEACHER if mode == 'teacher_assist' else {}), 'mode': mode}}
    feedback = DynamicConstraintFeedback(name='measured-feedback', realized_durations={'z': 2.5},
        resource_profiles=[{'time_s': 1., 'literal_resource': 3.}], suggested_cuts=[{'kind': 'literal-cut', 'goal_id': 'z'}],
        violations=[Violation(name='measured', code='MEASURED_DURATION', message='literal fixture')])
    calls = []
    original = data.solver.repair
    def repair(engine, plan, actual):
        if actual.name == feedback.name:
            calls.append('feedback')
            assert actual.to_dict() == feedback.to_dict()
            plan = plan.clone()
            next(a for a in plan.actions if a.goal_id == 'z').duration_s = actual.realized_durations['z']
        return original(engine, plan, actual)
    monkeypatch.setattr(data.solver, 'repair', repair)
    def simulate(plan, seed):
        calls.append('L3')
        passed = calls.count('L3') == 2
        if passed: assert next(a for a in plan.actions if a.goal_id == 'z').duration_s == 2.5
        return TwinRunResult(name='literal-twin', schedule=plan.clone(), success=passed,
            executed_actions=[a.clone() for a in plan.actions] if passed else [], feedback=feedback.clone())
    def generate(execution, seed):
        calls.append('L4')
        assert execution.success
        return SyntheticDataset(name='literal-data', scenario=execution.schedule.scenario.clone(),
            schedule_hash=schedule_hash(execution.schedule))
    planner.registry.engines['twin', 'fixture-twin'].simulate_nominal = simulate
    planner.registry.engines['observation', 'fixture-observation'].generate = generate
    planner.registry.engines['science', 'fixture-science'].infer = lambda _: ScienceEvaluation(
        name='literal-science', metrics={'score': 7.}, metric_units={'score': '1'})
    result = planner.evaluate(data.intent, repair_limit=1)
    assert result.feasible and result.objectives == {'score': 7.}
    assert calls == ['L3', 'feedback', 'L3', 'L4']

from tests.planner.training.graph_transformer.data.test_dataset_manifest import manifest_factory  # noqa: F401 - pytest fixture dependency
