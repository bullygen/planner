"""Один HTTP-запрос выполняет общую программу через реальный worker и обычные L2/L3."""
import pytest
from antenna.system_program_cases import observing_system
from experiment.coordinated_cases import coordinated_system
from fastapi.testclient import TestClient

from mission_planner.adapters.web.api import create_app
from mission_planner.app.job_manager import JobManager
from mission_planner.app.worker import run_worker
from mission_planner.domain import ExperimentIntent


@pytest.mark.parametrize('multiple', [False, True])
def test_system_program_runs_through_queue_and_preserves_global_goal_identity(tmp_path, multiple):
    if multiple:
        planner,system=coordinated_system()
        source=planner.project.get_item('network-a')
    else:
        planner,source,system=observing_system()
    app=create_app(tmp_path,allow_insecure_lan=True,allowed_hosts=['testserver'])
    app.state.store.create(planner.project.name)
    app.state.store.save(planner.project.name,planner.project)
    app.state.auth.create_user('operator','system-program-password','planner',bootstrap=True)
    with TestClient(app) as client:
        login=client.post('/api/session/login',json={'username':'operator','password':'system-program-password'})
        client.headers['x-csrf-token']=login.json()['csrf_token']
        root='/api/projects/'+planner.project.name
        fingerprint=client.get(root).json()['fingerprint']
        response=client.post(root+'/operations/run_task',json={'fingerprint':fingerprint,'object_name':system.name,
            'attributes':{'task':'evaluate_experiment_system','repair_limit':0,'compute_budget':{
                'cpu_count':1,'rss_bytes':512*1024**2,'wall_time_s':40.,'cpu_time_s':40.,'simulator_calls':30,'cancel_grace_s':1.}}})
        assert response.status_code==200,response.text
        job_id=response.json()['job']['id']
        run_worker(tmp_path,once=True,job_id=job_id)
        job=JobManager(app.state.store).get(job_id)
        assert job['status']=='COMPLETE',job.get('error')
        project=app.state.store.open(planner.project.name)
        result=project.get_item(job['result_name'])
        assert result.feasible and result.twin.success and result.science is None
        assert result.objectives['exposure' if multiple else 'scheduled_time']==(40. if multiple else 50.)
        assert {a.goal_id for a in result.twin.executed_actions}==(
            {'joint-first','joint-second'} if multiple else {'common-first','common-second'})
        if multiple:
            receipts=result.twin.provenance['model_results']
            assert set(receipts)=={'network-a','network-b'}
            from mission_planner.domain.plans import schedule_hash
            for receipt in receipts.values():
                native=project.get_item(receipt['name'])
                assert native.success
                assert schedule_hash(native.schedule)==receipt['schedule_hash']
        assert project.get_item(source.name).goals.get_items()[0].name=='scan-0'
        compiled=[item for item in project.get_items() if isinstance(item,ExperimentIntent)
                  and item.provenance.get('system_program')]
        assert len(compiled)==1
        assert compiled[0].provenance['system_program']['system_name']==system.name
