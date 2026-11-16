"""Календарное время меняет исходную программу, не уже подтверждённый результат."""
from copy import deepcopy

import pytest
from antenna.system_program_cases import observing_system
from spacecraft.system_program_cases import spacecraft_pair_system

from mission_planner.app.system_programs import compile_system_program
from mission_planner.domain.program_origin import validate_program_origin
from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment.system_bindings import bind_system
from mission_planner.plugins.experiment.system_runtime import model_programs
from mission_planner.plugins.experiment.composition import revise_program_time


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
    assert not result.ok and 'SYSTEM_TIME_GRID' in result.error
    assert planner.project.to_dict() == before and 'simulate' not in planner.metrics.snapshot()


def test_selected_time_is_used_by_the_existing_scheduler():
    planner, _, original = observing_system()
    revised = revise_program_time(original, name='scheduled-later', request_id='common-first', start_s=65., duration_s=25.)
    result = planner.run_task(revised, task='evaluate_experiment_system', repair_limit=0)
    assert result.feasible and result.twin.success
    action = next(action for action in result.schedule.actions if action.goal_id == 'common-first')
    assert (action.start_s,action.duration_s) == (65.,25.)


def test_selected_time_never_widens_a_native_models_window():
    from mission_planner.app.system_timing import apply_program_timing
    from mission_planner.domain import TimeWindow
    planner, _, original = observing_system()
    program = compile_system_program(planner,bind_system(planner,original))
    program.goals.get('common-first').windows=[TimeWindow(name='model-limit',start_s=70.,end_s=90.)]
    system=deepcopy(original.data);system['observations'][0]['start_s']=65.
    with pytest.raises(PlannerError,match='SYSTEM_TIME_NATIVE_WINDOW'):
        apply_program_timing(program,system,{'common-first':['common-first'],'common-second':['common-second']})


def test_transmission_time_is_shared_by_the_sender_and_receiver():
    from runpy import run_path
    planner,original=run_path('tutorials/scenarios/09_system_downlink.py')['make_experiment']()
    baseline=compile_system_program(planner,bind_system(planner,original))
    request=original.data['transfers'][0];duration=baseline.goals.get(request['id']).duration_s
    start=request['window_s'][0]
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
