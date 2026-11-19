"""Общий L1/L2 перенос двух синтетических действий; без SOAP, L3/L4 и обучения."""

from planner.domain import BlockContract, ExperimentIntent, Goals, ScheduleCandidate, TimeWindow
from planner.domain.hierarchy import configuration_hash, node_hash

from planner.domain.plans import freeze_selection, insert_block, intent_from_schedule
from planner.plugins.scheduler.checker import check_schedule
from tests.app.optimization.test_soft_preferences import intent, plan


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


def test_preparation_operation_is_queued_and_preserves_source_without_physics(tmp_path, monkeypatch):
    from pathlib import Path

    import os
    import aps_app
    import planner
    # Both independently installed distributions must match the parent context.
    roots = dict.fromkeys(str(Path(package.__file__).resolve().parents[1]) for package in (planner, aps_app))
    monkeypatch.setenv('PYTHONPATH', os.pathsep.join(roots))
    from fastapi.testclient import TestClient

    from aps_app.adapters.web.api import create_app
    from aps_app.jobs.worker import run_worker
    from planner.storage.local_project_store import ProjectStore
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
