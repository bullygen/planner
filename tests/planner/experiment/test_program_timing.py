"""Календарное время меняет исходную программу, не уже подтверждённый результат."""
from copy import deepcopy

import pytest
from tests.planner.antenna.system_program_cases import observing_system
from tests.planner.spacecraft.system_program_cases import spacecraft_pair_system

from planner.runtime.system.programs import compile_system_program
from planner.domain.mission.program_origin import validate_program_origin
from planner.errors import PlannerError
from planner.plugins.experiment.design.bindings import bind_system
from planner.plugins.experiment.design.programs import model_programs
from planner.plugins.experiment.composition import revise_program_time


def test_calendar_revision_preserves_original_window_and_rebuilds_checked_goals():
    planner, _, original = observing_system()
    before = original.to_dict()
    revised = revise_program_time(original, name='later', request_id='common-first', start_s=65., duration_s=25.)
    saved = planner.configure(planner.project, entity=revised.to_dict())
    assert original.to_dict() == before
    assert saved.data['observations'][0]['window_s'] == original.data['observations'][0]['window_s']
    intent = compile_system_program(planner, bind_system(planner, saved))
    goal = intent.goals.get('common-first')
    assert goal.duration_s == 25. and [(w.start_s,w.end_s) for w in goal.windows] == [(65.,90.)]
    validate_program_origin(intent)
    intent.goals.get('common-first').duration_s = 35.
    with pytest.raises(PlannerError, match='SYSTEM_GOALS_CHANGED'):
        validate_program_origin(intent)


def test_releasing_chosen_time_keeps_the_edited_duration_and_restores_allowed_window():
    planner, _, original = observing_system()
    selected = revise_program_time(original, name='selected', request_id='common-first', start_s=65., duration_s=25.)
    released = revise_program_time(selected, name='released', request_id='common-first', start_s=None)
    assert 'start_s' not in released.data['observations'][0]
    intent = compile_system_program(planner, bind_system(planner, released))
    goal = intent.goals.get('common-first')
    assert goal.duration_s == 25.
    assert [[w.start_s,w.end_s] for w in goal.windows] == [original.data['observations'][0]['window_s']]


def test_insert_observation_rebuilds_rules_and_checks_all_scans():
    from planner.plugins.experiment.composition import revise_program_times
    from planner.plugins.experiment.experiment_system import system_product
    from tests.planner.experiment.test_program_preferences import order, preference
    from tests.planner.experiment.test_system_state_conditions import condition

    planner, _, world = observing_system()
    value = deepcopy(world.data)
    first, second = 'common-first', 'common-second'
    value['observations'][0].update(window_s=[60., 115.], priority=7.,
        predicates={'urgency':['order'], 'science':['preferred']})
    value['constraints'] = [order(first, second, min_gap_s=5.), preference(first, 'start >= 60')]
    value['state_conditions'] = [condition('antenna-0', [first])]
    original = system_product('wide-window', value)
    before = original.to_dict()
    addition = {'id':'repeat', 'request_id':first, 'start_s':85., 'duration_s':25.}
    revised = revise_program_times(original, name='three-scans', timings={first:(60.,20.), second:(120.,30.)},
                                   additions=[addition])
    assert original.to_dict() == before
    repeated = revised.data['observations'][-1]
    assert repeated['window_s'] == [60.,115.] and repeated['instrument_ids'] == value['observations'][0]['instrument_ids']
    saved = planner.configure(planner.project, entity=revised.to_dict())
    program = compile_system_program(planner, bind_system(planner, saved))
    validate_program_origin(program)
    goal = program.goals.get('repeat')
    assert goal.priority == 7. and [(w.start_s,w.end_s) for w in goal.windows] == [(85.,110.)]
    rules = {rule['name']:rule['expression'] for rule in program.scenario.config['constraints']}
    assert rules['preferred']['goal_ids'] == [first, 'repeat']
    new_order, = goal.parameters['predicates']['urgency']
    assert rules[new_order] == rules['order'] | {'before':'repeat'}
    result = planner.evaluate(program, repair_limit=0)
    assert result.feasible and result.twin.success
    from planner.authoring import schedule_slots
    slots = {row['goal_id']: row for row in schedule_slots(result.schedule, program=saved)}
    assert slots['repeat']['windows'] == slots[first]['windows'] == [[60.,115.]]
    assert len(result.twin.provenance['condition_assessment']['checks']) == 2
    assert {a.goal_id:a.start_s for a in result.twin.executed_actions} == {first:60., 'repeat':85., second:120.}


def test_insert_observation_only_accepts_new_ids_and_timing_in_the_source_window():
    from planner.plugins.experiment.composition import revise_program_times

    _, _, original = observing_system()
    before = original.to_dict()
    request = {'id':'repeat', 'request_id':'common-first', 'start_s':65., 'duration_s':20.}
    for invalid in (None, {}, ''):
        with pytest.raises(PlannerError, match='EXPERIMENT_SYSTEM_INVALID'):
            revise_program_times(original, name='bad', timings={}, additions=invalid)
    for fields in ({'id':'common-second'}, {'request_id':'unknown'}, {'request_id':[]},
                   {'window_s':[0.,170.]}, {'instrument_ids':[]}, {'start_s':75.},
                   {'duration_s':True}, {'start_s':None}):
        with pytest.raises(PlannerError):
            revise_program_times(original, name='bad', timings={}, additions=[request | fields])
    with pytest.raises(PlannerError):
        revise_program_times(original, name='bad', timings={}, additions=[request, request])
    assert original.to_dict() == before


def test_common_chosen_time_reaches_both_spacecraft_and_the_coordinator():
    planner, _, original = spacecraft_pair_system()
    revised = revise_program_time(original, name='shared-time', request_id='common-exposure', start_s=3.)
    intent = compile_system_program(planner, bind_system(planner, revised))
    programs = [intent, *[native for native, _ in model_programs(intent.scenario).values()]]
    for program in programs:
        goal = program.goals.get('common-exposure')
        assert [(w.start_s,w.end_s) for w in goal.windows] == [(3.,5.)]
        validate_program_origin(program)


@pytest.mark.parametrize('start,duration', [(-1.,30.),(100.,50.),(0.,0.),(True,30.),(float('inf'),30.)])
def test_invalid_calendar_times_do_not_change_the_original(start, duration):
    _, _, original = observing_system()
    before = original.to_dict()
    with pytest.raises(PlannerError):
        revise_program_time(original, name='bad', request_id='common-first', start_s=start, duration_s=duration)
    assert original.to_dict() == before


def test_off_grid_time_is_rejected_at_save_before_running_physics():
    planner, physical, original = observing_system()
    step = physical.scenario.time_quantum_s
    revised = revise_program_time(original, name='off-grid', request_id='common-first', start_s=original.data['observations'][0]['window_s'][0]+step/2)
    before = planner.project.to_dict()
    result = planner.configure(planner.project, entity=revised.to_dict(), raise_on_error=False)
    assert not result.ok and '1462_SYSTEM_TIME_GRID' in result.error
    assert planner.project.to_dict() == before and 'simulate' not in planner.metrics.snapshot()


def test_selected_time_is_used_by_the_existing_scheduler():
    planner, _, original = observing_system()
    revised = revise_program_time(original, name='scheduled-later', request_id='common-first', start_s=65., duration_s=25.)
    result = planner.run_task(revised, task='evaluate_experiment_system', repair_limit=0)
    assert result.feasible and result.twin.success
    action = next(action for action in result.schedule.actions if action.goal_id == 'common-first')
    assert (action.start_s,action.duration_s) == (65.,25.)
    from planner.authoring import revise_observations
    changed = revise_observations(result.schedule, revised, name='edited-from-calendar',
                                  changes=[{'action_id': action.name, 'patch': {'start_s': 60.}}])
    assert changed.data['observations'][0]['start_s'] == 60.
    assert revised.data['observations'][0]['start_s'] == 65.



def test_selected_time_never_widens_a_native_models_window():
    from planner.runtime.system.timing import apply_program_timing
    from planner.domain import TimeWindow
    planner, _, original = observing_system()
    program = compile_system_program(planner,bind_system(planner,original))
    program.goals.get('common-first').windows=[TimeWindow(name='model-limit',start_s=70.,end_s=90.)]
    system=deepcopy(original.data);system['observations'][0]['start_s']=65.
    with pytest.raises(PlannerError,match='SYSTEM_TIME_NATIVE_WINDOW'):
        apply_program_timing(program,system,{'common-first':['common-first'],'common-second':['common-second']})


def test_transmission_time_is_shared_by_the_sender_and_receiver():
    from runpy import run_path
    from planner.plugins.experiment.composition import revise_program_times
    planner,original=run_path('tutorials/scenarios/09_system_downlink.py')['make_experiment']()
    baseline=compile_system_program(planner,bind_system(planner,original))
    request=original.data['transfers'][0];duration=baseline.goals.get(request['id']).duration_s
    assert not baseline.goals.get(request['id']).windows
    start = request['deadline_s'] - duration
    revised=revise_program_time(original,name='contact-time',request_id=request['id'],start_s=start,duration_s=duration)
    program=compile_system_program(planner,bind_system(planner,revised))
    assert [(w.start_s,w.end_s) for w in program.goals.get(request['id']).windows]==[(start,start+duration)]
    count=0
    for native,mapping in model_programs(program.scenario).values():
        if request['id'] not in mapping:continue
        count+=1
        goal=native.goals.get(mapping[request['id']][0])
        assert [(w.start_s,w.end_s) for w in goal.windows]==[(start,start+duration)]
    assert count==2
    for target, source in [('again', request['id']), (request['id'], request['observation_ids'][0])]:
        with pytest.raises(PlannerError):
            revise_program_times(original, name='duplicate', timings={}, additions=[
                dict(id=target, request_id=source, start_s=0., duration_s=1.)])


def test_observation_without_window_uses_the_whole_horizon_on_both_spacecraft():
    from planner.plugins.experiment.experiment_system import system_product

    planner, _, original = spacecraft_pair_system()
    definition = deepcopy(original.data)
    request = definition['observations'][0]
    del request['window_s']
    system = system_product('from-catalogue', definition)
    program = compile_system_program(planner, bind_system(planner, system))
    for intent in [program, *(native for native, _ in model_programs(program.scenario).values())]:
        assert intent.initial_schedule is None
        assert intent.goals.get(request['id']).windows == []
    result = planner.schedule(program)
    assert result.status == 'FEASIBLE'
    domain, = result.diagnostics['gds_search_view']['goals']
    assert domain['size'] == 1 + int((program.scenario.horizon_s - request['duration_s']) / program.scenario.time_quantum_s)
    chosen = domain['values'][domain['selected']]
    assert result.actions[0].start_s == chosen['start_s']


def test_native_preparation_precedes_a_shared_scan_in_the_coordinator():
    from planner.domain import ObservationGoal

    planner, _, system = spacecraft_pair_system()
    model = planner.project.get_item('second-spacecraft')
    model.goals.add(ObservationGoal(name='prepare', target_id='spacecraft', kind='slew', duration_s=1.,
                                   resources=['spacecraft'], parameters={'produces_observations': False}))
    model.scenario.config['system_support_goal_ids'] = ['prepare']
    model.scenario.config['constraints'] = [{'name':'ready', 'kind':'hard', 'approval_state':'draft',
        'expression':{'kind':'precedence', 'before':'prepare', 'after':'common-exposure', 'max_gap_s':0.}}]
    program = compile_system_program(planner, bind_system(planner, system))
    rule, = program.scenario.config['constraints']
    assert rule['expression'] == {'kind':'precedence', 'before':'second-spacecraft/prepare',
                                   'after':'common-exposure', 'max_gap_s':0.}


def test_full_product_delivery_rules_out_exposures_ending_after_its_deadline():
    from runpy import run_path
    planner, world = run_path('tutorials/scenarios/09_system_downlink.py')['make_experiment']()
    program = compile_system_program(planner, bind_system(planner, world))
    result = planner.schedule(program)
    request, = world.data['transfers']
    exposure = request['observation_ids'][0]
    row = next(item for item in result.diagnostics['gds_search_view']['goals'] if item['goal'] == exposure)
    assert row['size'] > 1
    assert max(value['end_s'] for value in row['values']) <= request['deadline_s']


def test_local_edit_keeps_other_requests_until_the_operator_releases_them():
    from planner.authoring import revise_observations
    planner, _, original = observing_system()
    plan = planner.run_task(original, task='evaluate_experiment_system', repair_limit=0).schedule
    first, other = sorted(plan.actions, key=lambda a:a.start_s)
    changes = [{'action_id':first.name, 'patch':{'start_s':65., 'duration_s':25.}}]
    fixed = revise_observations(plan, original, name='fixed', changes=changes, movable=[])
    assert fixed.data['observations'][1]['start_s'] == other.start_s
    assert fixed.data['observations'][0]['window_s'] == [60.,90.]
    result = planner.run_task(fixed, task='evaluate_experiment_system', repair_limit=0)
    assert result.feasible and result.twin.success
    next_plan = result.schedule
    assert sorted(a.start_s for a in next_plan.actions) == [65., other.start_s]
    changes[0]['patch']['start_s'] = 60.
    from planner.authoring import preview_reschedule
    options = preview_reschedule(next_plan, program=fixed, action_id=first.name, changes=changes)
    rows = {r['start_s']:r for r in options['starts']}
    assert not rows[60.]['conflicts'] and rows[70.]['conflicts']
    changes[0]['patch']['duration_s'] = 21.
    options = preview_reschedule(next_plan, program=fixed, action_id=first.name, changes=changes)
    assert 'сетк' in next(r for r in options['starts'] if r['start_s']==60.)['conflicts'][0]['message']
    changes[0]['patch']['duration_s'] = 25.
    free = revise_observations(next_plan, fixed, name='free', changes=changes, movable=[other.name])
    assert 'start_s' not in free.data['observations'][1]
    assert fixed.data['observations'][0]['start_s'] == 65.
    assert 'start_s' not in original.data['observations'][0]
