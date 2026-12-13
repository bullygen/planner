"""Insert from a real observing request. Never accept an action supplied by the UI."""

from unittest.mock import Mock, patch

import pytest

from planner import authoring
from planner.domain.jobs.run_outputs import candidate
from planner.errors import PlannerError
from planner.plugins.scheduler.checker import check_schedule
from tests.fixtures.observing_system import observing_system
from tests.fixtures.gds_inputs import intent, plan, rule


def test_saved_block_preview_moves_the_whole_group_and_keeps_members_fixed():
    from planner.domain import PlanNode, ScheduleCandidate, TimeWindow

    original = check_schedule(plan(intent(), [4.]))
    block = PlanNode(name='pair', level='block', actions=plan(intent(2), [0., 2.]).actions,
                     bounds=[TimeWindow(name='placement', start_s=2., end_s=10.)])
    blocks = {block.name: block.to_dict()}
    before = original.to_dict()
    slot, = [s for s in authoring.schedule_slots(original, blocks=blocks) if s['kind']=='block']
    assert slot['duration_s']==4. and slot['windows']==[[2.,10.]]
    assert [a['start_s'] for a in slot['members']]==[0.,2.]
    assert sorted(slot['resources'])==sorted(original.actions[0].resources)
    ref = {k:slot[k] for k in ('block_name','block_hash')}
    change = dict(action_id='pair-1', insert=ref, patch=dict(start_s=2., duration_s=4.))
    templates = Mock(wraps=blocks)
    preview = authoring.preview_reschedule(original, blocks=templates, action_id='pair-1', changes=[change])
    starts = {s['start_s']:s for s in preview['starts']}
    assert preview['original'] is None and starts[2.]['conflicts'] and not starts[6.]['conflicts']
    assert set(starts)=={2.,3.,4.,5.,6.}
    change['patch']['start_s'] = 6.
    def apply(*edits):
        return candidate(original, source={}, name='copy', changes=list(edits), blocks=blocks)

    placed = apply(change)
    assert [a.start_s for a in placed.actions]==[4.,6.,8.]
    assert all(a.locked and a.block_id=='pair-1' for a in placed.actions[1:])
    assert placed.blocks[0].node.to_dict()==blocks[block.name]
    assert check_schedule(placed).status=='FEASIBLE'
    assert original.to_dict()==before
    member = placed.actions[-1].name
    with pytest.raises(PlannerError, match='LOCKED_PLAN'):
        candidate(placed, source={}, name='bad', changes=[dict(action_id=member, patch={'start_s':7.})])
    for bad in [dict(change, patch={'start_s':1.,'duration_s':4.}),
                dict(change, patch={'start_s':7.,'duration_s':4.}),
                dict(change, patch={'start_s':3.,'duration_s':3.}),
                dict(change, insert=ref | dict(block_hash='foreign')),
                dict(change, insert=ref | dict(node=block.to_dict()))]:
        with pytest.raises(PlannerError):
            apply(bad)
    second = dict(change, action_id='pair-2', patch=dict(start_s=2., duration_s=4.))
    with pytest.raises(PlannerError, match='BLOCK_BOUNDS'):
        apply(change, dict(second, patch=dict(start_s=7., duration_s=4.)))
    with patch.object(ScheduleCandidate, 'clone', autospec=True, side_effect=ScheduleCandidate.clone) as copies:
        both = apply(change, second)
    assert original.to_dict() == before and blocks[block.name] == block.to_dict()
    assert [a.start_s for a in both.actions] == [4., 6., 8., 2., 4.]
    assert all(a.locked for a in both.actions[1:])
    assert (templates.get.call_count, copies.call_count) == (1, 1)


def test_block_contract_requires_local_configuration_and_actual_entry_state():
    from planner.domain import BlockContract, PlanNode, TimeWindow
    from planner.domain.hierarchy import configuration_hash
    from planner.domain.plans import freeze_selection

    original = check_schedule(plan(intent(), [0.]))
    contract = BlockContract(name='limits', validated_config_hashes=[configuration_hash(original.scenario)],
        pre_state_envelope={'level':[1.,2.]}, start_windows=[TimeWindow(name='entry',start_s=3.,end_s=6.)])
    node = freeze_selection(original, ['scan-0'], name='frozen', contract=contract)
    blocks = {node.name:node}
    def available():
        return [s for s in authoring.schedule_slots(original, blocks=blocks) if s['kind']=='block']
    assert not available()
    original.state_trace = [dict(time_s=3.,level=5.), dict(time_s=5.,level=1.5)]
    assert not available()
    original.diagnostics['check_level'] = 'dynamics'
    nested = PlanNode(name='session', level='session', children=[node.clone()])
    blocks[nested.name] = nested
    slot, = available()
    ref = {k:slot[k] for k in ('block_name','block_hash')}
    for start in [3.,4.,5.,6.]:
        change = dict(action_id='added', insert=ref, patch=dict(start_s=start,duration_s=2.))
        if start==5.:
            placed = candidate(original, source={}, name='copy', changes=[change], blocks=blocks)
            assert placed.blocks[0].pre_state=={'level':1.5}
            with pytest.raises(PlannerError, match='BLOCK_STATE_UNAVAILABLE'):
                candidate(original, source={}, name='copy', changes=[
                    dict(action_id='scan-0', patch={'start_s':1.}), change], blocks=blocks)
        else:
            with pytest.raises(PlannerError):
                candidate(original, source={}, name='copy', changes=[change], blocks=blocks)
    original.scenario.config['minimum_stations_per_science_scan'] = 1
    assert not available()


@pytest.mark.parametrize('mode', ['FREE','PARAMETERIZED'])
def test_unsealed_block_requires_real_check_and_preserves_relative_starts(mode):
    from planner import MissionPlanner
    from planner.domain import MissionProject
    from tests.fixtures.antenna import demo_intent, scan_pair
    from tests.planner.runtime.test_hierarchy import empty

    task = demo_intent(scan_count=2)
    template = scan_pair(task)
    template.mode = mode
    original = empty(task)
    blocks = {template.name:template}
    slot, = authoring.schedule_slots(original, blocks=blocks)
    ref = {k:slot[k] for k in ('block_name','block_hash')}
    change = dict(action_id='night', insert=ref, patch=dict(start_s=60.,duration_s=45.))
    draft = candidate(original, source={}, name='copy', changes=[change], blocks=blocks)
    assert draft.status=='DRAFT' and not draft.checked_hash
    with MissionPlanner(MissionProject(name='test')) as planner:
        checked = planner.check(draft)
        assert checked.status=='FEASIBLE', checked.violations
        assert [a.start_s for a in planner.simulate(checked).executed_actions]==[60.,85.]


def test_preview_binds_rules_once_per_plan_and_checks_each_start():
    from planner.domain import formula_constraints as hard, preferences as soft

    value = intent(2)
    value.scenario.config['constraints'] = [
        rule(goal_ids=['scan-0'], source='1 / (1 + abs(start - 3))'),
        dict(name='limit', kind='hard', expression=dict(kind='formula', goal_ids=['scan-1'], source='start >= 5'))]
    original = plan(value, [3., 7.])
    before = original.to_dict()
    change = dict(action_id='scan-0', patch={'start_s': 4.})
    with (patch.object(hard, 'bind_formula', wraps=hard.bind_formula) as mandatory,
          patch.object(soft, 'bind_preference', wraps=soft.bind_preference) as preferred,
          patch.object(hard, 'evaluate_expression', wraps=hard.evaluate_expression) as predicate,
          patch.object(soft, 'evaluate_expression', wraps=soft.evaluate_expression) as score):
        report = authoring.preview_reschedule(original, action_id='scan-0', changes=[change])
    starts = {s['start_s']: s for s in report['starts']}
    assert report['original']['suitability'] == 1 and starts[4]['suitability'] == .5
    assert not starts[5]['conflicts'] and starts[6]['conflicts']
    assert original.to_dict() == before
    assert len(starts) == 10 and predicate.call_count == score.call_count == 11
    assert (mandatory.call_count, preferred.call_count) == (2, 2)


def test_add_missing_goal_keeps_its_physics_and_detects_conflicts_before_repair():
    value = intent(2)
    value.scenario.config['constraints'] = [rule(goal_ids=['scan-1'], source='1 / (1 + abs(start - 4))')]
    original = check_schedule(plan(value, [0.]))
    before = original.to_dict()
    goal = original.goals.get('scan-1')
    option = next(row for row in authoring.schedule_slots(original) if row['goal_id'] == goal.name)
    assert option['goal_id'] == goal.name and option['resources'] == goal.resources
    change = {'action_id': 'extra', 'insert': {'goal_id': goal.name}, 'patch': {'start_s': 1.}}
    preview = authoring.preview_reschedule(original, action_id='extra', changes=[change])
    starts = {s['start_s']: s for s in preview['starts']}
    assert preview['original'] is None and starts[1]['conflicts']
    assert starts[4]['suitability'] == 1 and not starts[4]['conflicts']
    change['patch']['start_s'] = 4.
    draft = candidate(original, source={}, name='placed', changes=[change])
    assert draft.status == 'DRAFT' and not draft.checked_hash and not draft.state_trace
    assert check_schedule(draft).status == 'FEASIBLE'
    new = draft.actions[-1]
    assert new.parameters == goal.parameters and new.target_id == goal.target_id
    assert new.duration_s == goal.duration_s and new.kind == goal.kind
    for bad in [dict(change, action_id='scan-0'), dict(change, action_id='scan-1', insert={'goal_id':'scan-0'}),
                dict(change, insert={'goal_id':'scan-1','resources':[]}), dict(change, patch={'start_s':True}),
                dict(change, patch={'start_s':-1.}),dict(change, insert={'goal_id':'missing'})]:
        with pytest.raises(PlannerError):
            candidate(original, source={}, name='invalid', changes=[bad])
    assert original.to_dict() == before


def test_repeat_observation_preserves_constraints_and_repairs_only_the_new_scan():
    from planner import MissionPlanner
    from planner.domain import MissionProject
    from tests.fixtures.antenna import demo_intent

    task = demo_intent(scan_count=2)
    first = task.goals.get('scan-0')
    first.priority = 7.
    first.windows[0].end_s = 160.
    task.scenario.config['constraints'] = [
        rule(goal_ids=[first.name], source='1 / (1 + abs(abs(start - 90) - 30))'),
        dict(name='limit', kind='hard', expression=dict(kind='formula', goal_ids=[first.name], source='start <= 125')),
        dict(name='order', kind='hard', expression=dict(kind='precedence', before=first.name, after='scan-1', min_gap_s=5.))]
    with MissionPlanner(MissionProject(name='calendar')) as planner:
        original = planner.schedule(task)
        assert original.status == 'FEASIBLE'
        before = original.to_dict()
        assert {s['goal_id'] for s in authoring.schedule_slots(original)} == {'scan-0','scan-1'}
        start = next(a.start_s for a in original.actions if a.goal_id == first.name)
        change = dict(action_id='repeat', insert={'goal_id':first.name}, patch={'start_s':start})
        draft = planner.edit(original, changes=[change])
        assert draft.actions[-1].goal_id == 'repeat' and draft.goals.get('repeat').priority == 7.
        preferred, limit, order, repeated = draft.scenario.config['constraints']
        assert preferred['expression']['goal_ids'] == limit['expression']['goal_ids'] == [first.name, 'repeat']
        assert repeated['expression'] == order['expression'] | {'before':'repeat'}
        failed = planner.evaluate(draft)
        assert failed.schedule.status == 'INFEASIBLE' and not failed.feasible
        assert failed.twin is None and failed.science is None
        repaired = planner.repair(draft, window_s=[50., 165.], goal_ids=['repeat'])
        checked = planner.check(repaired)
        assert checked.status == 'FEASIBLE', ([v.to_dict() for v in checked.violations], repaired.diagnostics)
        result = planner.evaluate(checked)
        assert result.feasible and result.twin.success
        assert result.schedule.checked_hash == checked.checked_hash
        placed = {a.goal_id:a.start_s for a in checked.actions}
        assert start != placed.pop('repeat') <= 125.
        assert placed == {a.goal_id:a.start_s for a in original.actions}
        data = authoring.export_schedule(checked)
        transferred = authoring.import_schedule(draft, data)
        assert [change['action_id'] for change in transferred['changes']] == ['repeat']
        assert original.to_dict() == before


def test_reserved_or_unsupported_templates_are_not_offered_or_accepted():
    from planner.domain.plans import edit_schedule

    original = plan(intent(), [0.])
    change = dict(action_id='repeat', insert={'goal_id':'scan-0'}, patch={'start_s':5.})
    for fields in [dict(kind='downlink'), dict(parameters={'generated_transition':True}),
                   dict(locked=True), dict(block_id='protected'), dict(kind='science_scan')]:
        target = original.clone()
        target.actions[0].set(fields)
        if 'kind' in fields:
            target.goals.get('scan-0').kind = fields['kind']
        if fields.get('kind') == 'science_scan':
            target.scenario.config['constraints'] = [rule('opaque', goal_ids=['scan-0'])]
        assert authoring.schedule_slots(target) == []
        with pytest.raises(PlannerError):
            edit_schedule(target, [change], name='bad')
    for bad in [dict(change, patch={'start_s':5., 'resources':[]}),
                dict(change, insert={'goal_id':'scan-0','target_id':'fake'})]:
        with pytest.raises(PlannerError):
            edit_schedule(original, [bad], name='bad')
    original.scenario.config['locked_actions'] = [{'name': original.actions[0].name}]
    assert authoring.schedule_slots(original) == []
    with pytest.raises(PlannerError):
        edit_schedule(original, [change], name='protected')


def test_added_scan_is_a_new_request_in_the_world_and_can_release_a_neighbor():
    planner, _, world = observing_system()
    plan = planner.run_task(world, task='evaluate_experiment_system', repair_limit=0).schedule
    first, other = sorted(plan.actions, key=lambda a:a.start_s)
    before = plan.to_dict()
    slots = authoring.schedule_slots(plan, program=world)
    assert {s['goal_id'] for s in slots} == {first.goal_id, other.goal_id}
    block = dict(action_id='attempt', insert=dict(block_name='pair', block_hash='foreign'),
                 patch=dict(start_s=80., duration_s=10.))
    with pytest.raises(PlannerError):
        authoring.revise_observations(plan, world, name='bad', changes=[block])
    change = dict(action_id='repeat', insert={'goal_id':first.goal_id}, patch=dict(start_s=first.start_s, duration_s=10.))
    report = authoring.preview_reschedule(plan, program=world, changes=[change], action_id='repeat')
    assert set(report['movable']) == {first.name, other.name}
    assert next(t for t in report['starts'] if t['start_s']==first.start_s)['conflicts']
    change['patch']['start_s'] = 80.
    revised = authoring.revise_observations(plan, world, name='added', changes=[change], movable=[first.name])
    rows = {r['id']:r for r in revised.data['observations']}
    assert 'start_s' not in rows['common-first'] and rows['common-second']['start_s'] == other.start_s
    assert rows['repeat']['start_s'] == 80. and rows['repeat']['duration_s'] == 10.
    assert plan.to_dict() == before and len(world.data['observations']) == 2
