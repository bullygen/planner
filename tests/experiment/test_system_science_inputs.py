"""Совместному L4 передаются именно сохранённые исполнения данного мира."""
from copy import deepcopy

import pytest
from experiment.coordinated_cases import coordinated_system

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.app.system_science import iter_system_executions
from mission_planner.domain import MissionProject, TwinRunResult
from mission_planner.domain.science import science_identity
from mission_planner.errors import PlannerError


@pytest.fixture(scope='module')
def saved_world():
    planner,system=coordinated_system()
    result=planner.run_task(system,task='evaluate_experiment_system',repair_limit=0)
    assert result.feasible and result.twin.success
    return planner.project.to_dict(),result.twin.to_dict()


def restored(saved_world):
    project,execution=saved_world
    return MissionPlanner(MissionProject.from_dict(deepcopy(project))),TwinRunResult.from_dict(deepcopy(execution))


def test_joint_science_reads_the_same_native_results_after_project_roundtrip(saved_world):
    planner,common=restored(saved_world)
    values=list(iter_system_executions(planner,common))
    assert {name for name,_,_ in values}=={'network-a','network-b'}
    for name,result,mapping in values:
        assert science_identity(result)==common.provenance['model_results'][name]['result_hash']
        assert set(mapping)=={'joint-first','joint-second'}
        assert result.success
    assert 'simulate' not in planner.metrics.snapshot()


@pytest.mark.parametrize('damage,code',[
    ('content','SYSTEM_SCIENCE_EXECUTION_CHANGED'),('schedule','TWIN_RESULT_MISMATCH'),
    ('missing_hash','SYSTEM_SCIENCE_EXECUTION_MISSING'),('missing_result','SYSTEM_SCIENCE_EXECUTION_MISSING'),
    ('wrong_receipt','SYSTEM_SCIENCE_EXECUTION_MISMATCH')])
def test_missing_or_different_world_cannot_supply_scientific_samples(saved_world,damage,code):
    planner,common=restored(saved_world)
    receipt=common.provenance['model_results']['network-a']
    result=planner.project.get_item(receipt['name'])
    if damage=='content':result.final_state['altered_for_test']=True
    elif damage=='schedule':result.schedule.actions[0].start_s+=5.
    elif damage=='missing_hash':del receipt['result_hash']
    elif damage=='missing_result':receipt['name']='missing-execution'
    else:receipt['schedule_hash']='different'
    with pytest.raises(PlannerError,match=code):
        list(iter_system_executions(planner,common))
    assert 'simulate' not in planner.metrics.snapshot()


def test_selected_inputs_are_explicit_and_missing_ones_are_not_silently_skipped(saved_world):
    planner,common=restored(saved_world)
    del common.provenance['model_results']['network-b']
    with pytest.raises(PlannerError,match='SYSTEM_SCIENCE_EXECUTION_MISSING'):
        list(iter_system_executions(planner,common))
    assert [name for name,_,_ in iter_system_executions(planner,common,input_refs=['network-a'])]==['network-a']
    with pytest.raises(PlannerError,match='SYSTEM_SCIENCE_INPUTS'):
        list(iter_system_executions(planner,common,input_refs=['another-world']))


def test_science_caller_cannot_change_the_saved_execution_through_its_copy(saved_world):
    planner,common=restored(saved_world)
    name,result,_=next(iter_system_executions(planner,common))
    result.final_state['analysis_only']=True
    original=planner.project.get_item(common.provenance['model_results'][name]['name'])
    assert 'analysis_only' not in original.final_state
    assert next(iter_system_executions(planner,common))[0]==name


def test_large_fields_can_be_restored_from_artifacts_without_changing_execution_identity(tmp_path):
    from mission_planner.storage.local_project_store import ProjectStore
    original,system=coordinated_system()
    store=ProjectStore(tmp_path);store.create(original.project.name);store.save(original.project.name,original.project)
    planner=MissionPlanner(original.project,artifact_store=store,payload_threshold_bytes=1)
    evaluation=planner.run_task(system,task='evaluate_experiment_system',repair_limit=0)
    store.save(planner.project.name,planner.project)
    restored_planner=MissionPlanner(store.open(planner.project.name),artifact_store=store)
    common=restored_planner.project.get_item(evaluation.twin.name)
    assert any(restored_planner.project.get_item(ref['name']).payload_refs
               for ref in common.provenance['model_results'].values())
    participants=list(iter_system_executions(restored_planner,common))
    assert len(participants)==2
    assert all(result.success and result.telemetry for _,result,_ in participants)


@pytest.mark.parametrize('ids',['joint-first',[],['absent'],[['joint-first']],['joint-first','joint-first']])
def test_space_delay_preparation_requires_explicit_valid_common_observations(saved_world,ids):
    from mission_planner.plugins.science.astrometry.ariadna_array import AriadnaArrayProgram
    planner,common=restored(saved_world)
    with pytest.raises(PlannerError,match='DELAY_MODEL_ARRAY_OBSERVATIONS'):
        AriadnaArrayProgram.from_system(planner,common,input_refs=['network-a','network-b'],
                                       configuration={'stations':{}},observation_ids=ids)
