"""Общий L1/L2 перенос двух синтетических действий; без SOAP, L3/L4 и обучения."""

import pytest

from mission_planner.domain import (BlockContract, ExperimentIntent, Goals, PlanEvaluation,
                                   PlanNode, ScheduleCandidate, TimeWindow)
from mission_planner.domain.block_decisions import prepare_block_starts
from mission_planner.domain.hierarchy import configuration_hash, node_hash
from mission_planner.domain.plans import freeze_selection, insert_block, intent_from_schedule, move_block, require_checked
from mission_planner.errors import PlannerError
from mission_planner.plugins.outer.optimization.nsga import DecisionCodec
from mission_planner.plugins.outer.optimization.nsga import OuterOptimizer
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from optimization.test_soft_preferences import intent
from optimization.test_soft_preferences import plan


def fixture(*, level='block', nested=False, scenario='antennaarray'):
    source = intent(2)
    source.scenario.horizon_s = 20.
    source.scenario.scenario = scenario
    if scenario == 'svlbi':
        # The common block fixture still supplies the explicit ground-array contract.
        source.scenario.config['array_id'] = 'literal-block-test-array'
        for station in source.scenario.config['stations']:
            station.update(bands=['GP3'], sefd_jy={'GP3': 2000.}, availability=[[0., 20.]])
    source.scenario.config['objectives'] = [
        {'name': 'begin', 'source': 'telemetry', 'metric': 'start_s', 'reduction': 'min', 'unit': 's', 'direction': 'min'},
        {'name': 'finish', 'source': 'telemetry', 'metric': 'end_s', 'reduction': 'max', 'unit': 's', 'direction': 'min'}]
    source.scenario.config['gds'] = {'iterations': 10, 'restarts': 1, 'repair_steps': 10}
    for goal in source.goals.get_items():
        goal.windows = [TimeWindow(name='all', start_s=0., end_s=20.)]
        if scenario != 'antennaarray':
            goal.kind='point'  # Общая служебная операция; это не сокращённая научная цепочка КРСДБ.
    checked = check_schedule(plan(source, [0., 3.]))
    assert checked.status == 'FEASIBLE'
    contract = BlockContract(name='contract', validated_config_hashes=[configuration_hash(source.scenario)],
        start_windows=[TimeWindow(name='early', start_s=0., end_s=14.)])
    block = freeze_selection(checked, [a.name for a in checked.actions], name='template', contract=contract)
    block.level = level
    if nested:
        child = block.clone(); child.level='routine'; child.name='child'; child.offset_s=1.
        child.provenance['content_hash']=node_hash(child)
        block.children, block.actions, block.goals = [child], [], None
    block.provenance['content_hash'] = node_hash(block)
    empty = ScheduleCandidate(name='empty', scenario=source.scenario, goals=Goals(name='empty-goals'))
    placed = insert_block(empty, block, 1., {}, name='placed', placement_id='B')
    return intent_from_schedule(placed, name='search', seed=17)


def variable(**changes):
    return {'kind': 'block_start', 'placement_id': 'B', 'bounds': [4., 10.], **changes}


@pytest.mark.parametrize('level', ['mission', 'campaign', 'session', 'block', 'routine', 'action'])
def test_all_placement_levels_move_as_a_whole_and_return_actual_genome(level):
    value = fixture(level=level); original=value.to_dict()
    codec=DecisionCodec(value, [variable()]); candidate=codec.decode([7.7])
    assert candidate.decisions['block_starts_s'] == {'B': 8.}
    result = GdsScheduler(physical_checks=False).plan(candidate)
    assert result.status == 'FEASIBLE', [v.to_dict() for v in result.violations]
    assert result.blocks[0].start_s == 8.
    assert [a.start_s for a in result.actions] == [8., 11.]
    assert all(a.locked and a.block_id == 'B' for a in result.actions)
    assert result.blocks[0].node.to_dict() == value.blocks[0].node.to_dict()
    assert result.blocks[0].created_goal_ids == ['B:scan-0', 'B:scan-1']
    assert all(g.windows[0].start_s == 8. and g.windows[0].end_s == 13. for g in result.goals.get_items())
    require_checked(result)
    assert codec.repaired([7.7], PlanEvaluation(name='ok', schedule=result, feasible=True)).tolist() == [8.]
    assert value.to_dict() == original


@pytest.mark.parametrize('scenario', ['antennaarray', 'spacecraft', 'svlbi'])
def test_nested_snapshot_shift_preserves_children_for_all_scenarios(scenario):
    value = fixture(level='session', nested=True, scenario=scenario)
    candidate=DecisionCodec(value, [variable()]).decode([8.])
    shifted=prepare_block_starts(candidate)
    assert shifted.blocks[0].node.to_dict() == value.blocks[0].node.to_dict()
    assert [a.start_s for a in shifted.initial_schedule.actions] == [9., 12.]
    assert all(a.name.startswith('B:child/') for a in shifted.initial_schedule.actions)
    assert prepare_block_starts(shifted) is shifted
    assert check_schedule(shifted.initial_schedule).status == 'FEASIBLE'


def test_subslot_block_origin_preserves_action_grid_without_enumerating_horizon():
    value=fixture(); block=value.blocks[0]; block.start_s=.5
    for action in block.node.actions:
        action.start_s += .5
    block.node.provenance['content_hash']=node_hash(block.node)
    value.initial_schedule=None
    codec=DecisionCodec(value, [variable(bounds=[2.1, 4.4])])
    assert len(codec.block_domains[0]) == 3
    assert codec.decode([2.1]).decisions['block_starts_s']['B'] == 2.5
    candidate=codec.decode([4.4])
    assert candidate.decisions['block_starts_s']['B'] == 3.5
    result=GdsScheduler(physical_checks=False).plan(candidate)
    assert result.status == 'FEASIBLE' and [a.start_s for a in result.actions] == [4., 7.]


@pytest.mark.parametrize('start,code', [(14., 'BLOCK_PRECONDITION_UNSATISFIED'),
                                      (19., 'BLOCK_BOUNDS'), (-1., 'LOCKED_PLAN')])
def test_placement_rejection_is_infeasible_without_native_search(start, code):
    value=fixture(); value.decisions['block_starts_s']={'B': start}
    result=GdsScheduler(physical_checks=False).plan(value)
    assert result.status == 'INFEASIBLE' and result.checked_hash is None
    assert result.violations[0].code == code
    assert result.diagnostics['gds_counters']['compiled_problems'] == 0
    assert result.repaired_decisions['block_starts_s']['B'] == start


def test_independent_goal_window_with_matching_prefix_is_not_shifted():
    value=fixture(); original=value.initial_schedule
    # Строковое имя похоже на созданное блоком, но цель передана явно извне.
    original.blocks[0].created_goal_ids=[]
    old=[g.to_dict() for g in original.goals.get_items()]
    moved=move_block(original, 'B', 8., {}, name='moved')
    assert [g.to_dict() for g in moved.goals.get_items()] == old
    assert any(v.code == 'WINDOW' for v in check_schedule(moved).violations)


def test_moved_block_drops_old_configuration_revalidation():
    value=fixture(); value.initial_schedule.blocks[0].configuration_revalidation={'old': 'receipt'}
    shifted=move_block(value.initial_schedule, 'B', 8., {}, name='moved')
    assert shifted.blocks[0].configuration_revalidation == {}
    assert shifted.status == 'DRAFT' and shifted.checked_hash is None


@pytest.mark.parametrize('spec,code', [
    (variable(placement_id='missing'), 'BLOCK_NOT_FOUND'),
    (variable(bounds=[4.1,4.2]), 'DECISION_INVALID'),
    (variable(type='int'), 'DECISION_INVALID'), (variable(goal_id='B:scan-0'), 'DECISION_INVALID')])
def test_bad_block_variable_rejected_before_search(spec,code):
    with pytest.raises(PlannerError, match=code):
        DecisionCodec(fixture(), [spec])


def test_past_free_conflicting_and_tampered_blocks_are_not_mutated():
    value=fixture(); value.scenario.config['past_until_s']=2.
    with pytest.raises(PlannerError, match='LOCKED_PLAN'):
        DecisionCodec(value, [variable()])
    value=fixture(); value.blocks[0].node.mode='FREE'
    with pytest.raises(PlannerError, match='BLOCK_NOT_RIGID'):
        DecisionCodec(value, [variable()])
    value=fixture()
    with pytest.raises(PlannerError, match='DECISION_CONFLICT'):
        DecisionCodec(value, [variable(), {'kind':'duration','goal_id':'B:scan-0','bounds':[1.,3.]}])
    with pytest.raises(PlannerError, match='DECISION_INVALID'):
        DecisionCodec(value, [variable(), variable()])
    value.decisions['block_starts_s']={'B':8.}
    value.scenario.config['locked_actions'][0]['duration_s']=4.
    with pytest.raises(PlannerError, match='BLOCK_CONTENT_CHANGED'):
        GdsScheduler(physical_checks=False).plan(value)


def test_repaired_block_must_be_present_and_within_declared_bounds():
    value=fixture(); codec=DecisionCodec(value,[variable()])
    missing=plan(intent(), [0.])
    with pytest.raises(PlannerError, match='REPAIRED_DECISION_MISSING'):
        codec.repaired([8.], PlanEvaluation(name='bad',schedule=missing,feasible=True))
    value.initial_schedule.blocks[0].start_s=11.
    with pytest.raises(PlannerError, match='REPAIRED_DECISION_OUTSIDE_BOUNDS'):
        codec.repaired([8.],PlanEvaluation(name='bad',schedule=value.initial_schedule,feasible=True))


def test_native_outer_cache_and_resume_keep_quantized_repaired_block(tmp_path):
    value=fixture(); calls=[]
    def evaluate(candidate):
        calls.append(candidate.decisions['block_starts_s']['B'])
        result=GdsScheduler(physical_checks=False).plan(candidate)
        return PlanEvaluation(name='value', schedule=result, feasible=result.status=='FEASIBLE',
            objectives={'begin': result.blocks[0].start_s, 'finish': max(a.get_end_s() for a in result.actions)}
                       if result.status=='FEASIBLE' else {}, objective_units={'begin':'s','finish':'s'})
    engine=OuterOptimizer(version_provider=lambda:{'contract':'block-start-test'})
    first=engine.optimize(value,[variable()],evaluate,tmp_path,generations=1,population=4)
    assert first['front'] and calls and all(x==round(x) for x in calls)
    previous=list(calls)
    assert engine.optimize(value,[variable()],evaluate,tmp_path,generations=1,population=4)==first
    assert calls == previous
    resumed=engine.optimize(value,[variable()],evaluate,tmp_path,generations=2,population=4)
    fresh=engine.optimize(value,[variable()],evaluate,tmp_path/'fresh',generations=2,population=4)
    assert resumed == fresh


def test_all_rejected_candidates_complete_outer_without_fake_objectives(tmp_path):
    value=fixture()
    def evaluate(candidate):
        result=GdsScheduler(physical_checks=False).plan(candidate)
        assert result.status=='INFEASIBLE' and result.diagnostics['gds_counters']['compiled_problems']==0
        return PlanEvaluation(name='invalid',schedule=result,feasible=False)
    result=OuterOptimizer(version_provider=lambda:{}).optimize(value,[variable(bounds=[16.,18.])],evaluate,
                                                               tmp_path,generations=1,population=4)
    assert result['front']==[] and result['feasible_count']==0 and result['evaluation_count']>0


def test_warm_start_never_serializes_old_trace_and_candidate_roundtrip_has_no_alias(monkeypatch):
    value=fixture(); old=value.initial_schedule
    old.state_trace=[{'time_s':1.,'old_trace':'not-an-input-to-search'}]
    original=ScheduleCandidate.to_dict
    def forbid_trace(self):
        if self is old:
            pytest.fail('Полное исходное расписание с трассой не должно сериализоваться при копировании кандидата')
        return original(self)
    monkeypatch.setattr(ScheduleCandidate,'to_dict',forbid_trace)
    shared=ExperimentIntent(name='shared',scenario=old.scenario,goals=old.goals,blocks=old.blocks,initial_schedule=old)
    candidate=DecisionCodec(shared,[variable()]).decode([8.])
    assert candidate.initial_schedule.state_trace == []
    assert candidate.clone().to_dict() == candidate.to_dict()
    shifted=prepare_block_starts(candidate)
    assert shifted.clone().to_dict() == shifted.to_dict()
    assert old.state_trace[0]['old_trace']=='not-an-input-to-search'


def test_preparation_operation_is_queued_and_preserves_source_without_physics(tmp_path, monkeypatch):
    from pathlib import Path
    import mission_planner
    # The child must import the same selected package as the parent, including a wheel target.
    monkeypatch.setenv('PYTHONPATH', str(Path(mission_planner.__file__).resolve().parents[1]))
    from fastapi.testclient import TestClient
    from mission_planner.adapters.web.api import create_app
    from mission_planner.storage.local_project_store import ProjectStore
    from mission_planner.app.worker import run_worker
    app=create_app(tmp_path,allow_insecure_lan=True,allowed_hosts=['testserver'])
    app.state.auth.create_user('operator','block-test-password','admin',bootstrap=True)
    store=ProjectStore(tmp_path); project=store.create('blocks')
    source=fixture().initial_schedule
    source.state_trace=[{'time_s':1.,'source':'preserved'}]
    project.add_item(source); store.save(project.name,project)
    with TestClient(app) as client:
        reply=client.post('/api/session/login',json={'username':'operator','password':'block-test-password'})
        client.headers['x-csrf-token']=reply.json()['csrf_token']
        reply=client.post('/api/projects/blocks/operations/prepare_optimization',json={
            'object_name':source.name,'fingerprint':project.fingerprint(),'attributes':{'seed':27}})
        assert reply.status_code==200, reply.text
        job=reply.json()['job']; assert job['status']=='QUEUED'
        run_worker(tmp_path,once=True,job_id=job['id'])
        status=next(row for row in client.get('/api/jobs').json() if row['id']==job['id'])
        assert status['status']=='COMPLETE',status
    saved=store.open('blocks'); result=saved.get_item(status['result_name'])
    assert isinstance(result,ExperimentIntent) and result.seed==27
    assert result.initial_schedule.state_trace==[] and result.blocks==source.blocks
    assert saved.get_item(source.name).state_trace==source.state_trace


def test_learned_outer_falls_back_before_loading_training_or_torch(monkeypatch,tmp_path):
    import builtins
    from types import SimpleNamespace
    from mission_planner.plugins.outer.optimization.learned import LearnedOuterOptimizer
    from mission_planner.app.registry import EngineRegistry
    engine=LearnedOuterOptimizer(SimpleNamespace(registry=EngineRegistry()))
    real_import=builtins.__import__
    def guarded(name,*args,**kwargs):
        if name.startswith(('torch','mission_planner.plugins.training')):
            pytest.fail('Неподдерживаемая block_start не должна загружать ML стек')
        return real_import(name,*args,**kwargs)
    monkeypatch.setattr(builtins,'__import__',guarded)
    monkeypatch.setattr(OuterOptimizer,'optimize',lambda self,intent,variables,*a,**kw:{'variables':variables})
    result=engine.optimize(fixture(),[variable()],lambda _:None,tmp_path)
    assert result['learned_fallback']=='DECISION_FEATURE_NOT_SUPPORTED'
    assert result['variables']==[variable()]


def test_learned_scheduler_receives_materialized_locks_before_feature_extraction(monkeypatch):
    import sys
    from types import ModuleType, SimpleNamespace
    from mission_planner.domain import ModelRegistryEntry
    from mission_planner.plugins.scheduler.optimization.learned import LearnedScheduler
    from mission_planner.app.registry import EngineRegistry
    registry=EngineRegistry(); registry.register(GdsScheduler())
    entry=ModelRegistryEntry(name='fixture-model')
    planner=SimpleNamespace(registry=registry,project=SimpleNamespace(get_item=lambda _:entry))
    fake=ModuleType('mission_planner.plugins.training.inference')
    def inspect_input(planner,entry,value,configuration,**kwargs):
        assert value.blocks[0].start_s==8.
        assert [a['start_s'] for a in value.scenario.config['locked_actions']]==[8.,11.]
        return 'prepared-before-features'
    fake.infer_schedule=inspect_input
    monkeypatch.setitem(sys.modules,fake.__name__,fake)
    value=DecisionCodec(fixture(),[variable()]).decode([8.])
    assert LearnedScheduler(planner).propose(value,entry.name,{})=='prepared-before-features'


def test_changed_physical_configuration_does_not_reuse_old_block_contract():
    value=fixture()
    codec=DecisionCodec(value,[variable(),{'kind':'config','path':['stations',0,'max_az_speed_deg_s'],'bounds':[10.,11.]}])
    result=GdsScheduler(physical_checks=False).plan(codec.decode([8.,11.]))
    assert result.status=='INFEASIBLE' and result.violations[0].code=='CONFIG_HASH_MISMATCH'
    assert result.diagnostics['gds_counters']['compiled_problems']==0


def test_block_move_cannot_change_immutable_prefix_of_local_repair():
    from mission_planner.domain import Action
    from mission_planner.plugins.scheduler.window import PlanningWindow
    value=fixture(); source=value.initial_schedule
    goal=source.goals.get('B:scan-0').clone(); goal.name='free'; goal.windows=[]
    source.goals.add(goal); value.goals.add(goal.clone())
    source.actions.append(Action(name='free',goal_id='free',kind=goal.kind,target_id=goal.target_id,
        start_s=15.,duration_s=goal.duration_s,resources=goal.resources,parameters=goal.parameters))
    window=PlanningWindow.prepare(source,10.,20.,['free'])
    value.decisions['block_starts_s']={'B':8.}
    with pytest.raises(PlannerError,match='BLOCK_MOVE_WINDOW_INVALID'):
        GdsScheduler(physical_checks=False).plan(value,window=window)


def test_decimal_grid_uses_canonical_relative_starts_without_roundoff_drift():
    value=intent(2); value.scenario.horizon_s=2.; value.scenario.time_quantum_s=.1
    value.scenario.config['scan_duration_range_s']=[.05,.2]
    for goal in value.goals.get_items():
        goal.duration_s=.1; goal.windows=[]
    source=check_schedule(plan(value,[0.,.1]))
    block=freeze_selection(source,[a.name for a in source.actions],name='decimal',
        contract=BlockContract(name='contract',validated_config_hashes=[configuration_hash(value.scenario)]))
    target=ScheduleCandidate(name='target',scenario=value.scenario.clone(),goals=Goals(name='empty'))
    placed=insert_block(target,block,.3,{},name='placed')
    moved=move_block(placed,block.name,.1,{},name='moved')
    assert [a.start_s for a in moved.actions]==[.1,.2]
    assert check_schedule(moved).status=='FEASIBLE'
    candidate=intent_from_schedule(placed,name='decimal-search')
    candidate.decisions['block_starts_s']={block.name:.1}
    result=GdsScheduler(physical_checks=False).plan(candidate)
    assert result.status=='FEASIBLE', [v.to_dict() for v in result.violations]


def test_decimal_singleton_bounds_keep_the_only_legal_start():
    value=fixture(); value.scenario.time_quantum_s=.1
    codec=DecisionCodec(value,[variable(bounds=[.21,.3])])
    assert codec.decode([.3]).decisions['block_starts_s']['B']==.3
