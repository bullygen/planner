"""Insert from a real observing request. Never accept an action supplied by the UI."""

import pytest

from planner import authoring
from planner.domain.jobs.run_outputs import candidate
from planner.errors import PlannerError
from planner.plugins.scheduler.checker import check_schedule
from tests.planner.antenna.system_program_cases import observing_system
from tests.planner.optimization.test_soft_preferences import intent, plan, rule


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
