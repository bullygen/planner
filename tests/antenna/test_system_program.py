"""Новые общие цели реально проходят GDS и непрерывную историю одной сети."""
from copy import deepcopy

import pytest
from msb_arch.errors import HandlerError

from antenna.system_program_cases import observing_system
from mission_planner.app.system_programs import compile_system_program
from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment.experiment_system import system_product
from mission_planner.plugins.experiment.system_bindings import bind_system


def test_program_is_built_only_from_common_observations_preserving_physics():
    planner,source,system=observing_system()
    source_before, system_before=source.to_dict(),system.to_dict()
    bound=bind_system(planner,system)
    program=compile_system_program(planner,bound)
    assert {goal.name for goal in program.goals.get_items()}=={'common-first','common-second'}
    assert [goal.duration_s for goal in program.goals.get_items()]==[20.,30.]
    assert 'scan-0' not in {goal.name for goal in program.goals.get_items()}
    assert program.scenario.config==source.scenario.config
    assert program.scenario.profile.to_dict()==source.scenario.profile.to_dict()
    assert program.provenance['system_program']['binding_hash']==bound.provenance['binding_hash']
    assert source.to_dict()==source_before and system.to_dict()==system_before


def test_common_program_executes_two_scans_with_single_station_history():
    planner,source,system=observing_system()
    result=planner.run_task(system,task='evaluate_experiment_system',repair_limit=0)
    assert result.feasible and result.twin.success and result.science is None
    assert result.objectives['scheduled_time']==50.
    assert {action.goal_id for action in result.twin.executed_actions}=={'common-first','common-second'}
    trace=[row for row in result.twin.telemetry if row.get('station_id')=='synthetic-0']
    assert len(trace)==2
    assert trace[1]['entry_state']['ready_s']==trace[0]['end_s']
    assert len(result.twin.final_state)==3
    assert result.schedule.scenario.provenance['system_program']['system_name']==system.name
    assert len(source.goals.get_items())==1 and source.goals.get_items()[0].duration_s==25.


@pytest.mark.parametrize('field,value',[('constraints',[{'kind':'hard','name':'old-condition'}]),
                                       ('locked_actions',[{'name':'old-action'}]),
                                       ('execution_checkpoint',{'old':True})])
def test_old_program_conditions_are_not_silently_discarded(field,value):
    planner,source,system=observing_system()
    source.scenario.config[field]=value
    bound=bind_system(planner,system)
    with pytest.raises(PlannerError,match='SYSTEM_PROGRAM_CONFIGURATION_UNSUPPORTED'):
        compile_system_program(planner,bound)


def test_foreign_workflow_or_link_is_not_executed_as_an_independent_substitute():
    planner,_source,system=observing_system()
    value=deepcopy(system.data)
    value['workflow_ref']='different-workflow'
    bound=bind_system(planner,system_product('with-workflow',value))
    with pytest.raises(PlannerError,match='SYSTEM_PROGRAM_WORKFLOW_UNSUPPORTED'):
        compile_system_program(planner,bound)
    with pytest.raises(HandlerError,match='REPAIR_LIMIT_INVALID'):
        planner.run_task(system,task='evaluate_experiment_system',repair_limit=True)
