"""HTTP привязок использует опубликованные объекты и закрепляет вход через worker."""
from experiment.binding_cases import prepared
from fastapi.testclient import TestClient

from mission_planner.adapters.web.api import create_app
from mission_planner.app.job_manager import JobManager
from mission_planner.app.worker import run_worker
from mission_planner.plugins.experiment.system_bindings import read_bound_system


def test_http_lists_model_objects_and_worker_freezes_single_input(tmp_path):
    planner,source,system = prepared()
    app = create_app(tmp_path,allow_insecure_lan=True,allowed_hosts=['testserver'])
    app.state.store.create(planner.project.name)
    app.state.store.save(planner.project.name,planner.project)
    app.state.auth.create_user('operator','binding-test-password','planner',bootstrap=True)
    with TestClient(app) as client:
        login=client.post('/api/session/login',json={'username':'operator','password':'binding-test-password'})
        client.headers['x-csrf-token']=login.json()['csrf_token']
        root='/api/projects/'+planner.project.name
        catalogue=client.get('/api/catalogue').json()
        assert catalogue['system_inputs']['antenna_input']['scenarios']==['antennaarray']
        description=client.get(root+'/objects/'+source.name+'/tasks/inspect_system_input')
        assert description.status_code==200,description.text
        assert len(description.json()['objects'])==7
        assert client.get('/api/jobs').json()==[]
        version=client.get(root).json()['fingerprint']
        response=client.post(root+'/operations/run_task',json={'fingerprint':version,'object_name':system.name,
            'attributes':{'task':'bind_experiment_system','compute_budget':{'cpu_count':1,'simulator_calls':0,
                'rss_bytes':512*1024**2,'wall_time_s':30.,'cpu_time_s':30.,'cancel_grace_s':1.}}})
        assert response.status_code==200,response.text
        job_id=response.json()['job']['id']
        run_worker(tmp_path,once=True,job_id=job_id)
        job=JobManager(app.state.store).get(job_id)
        assert job['status']=='COMPLETE',job.get('error')
        result=app.state.store.open(planner.project.name).get_item(job['result_name'])
        bound=read_bound_system(result,require_complete=True)
        assert len(bound['inputs'])==1 and not bound['execution_checked']
        inspected=client.get(root+'/objects/'+job['result_name']+'/tasks/inspect_system_bindings')
        assert inspected.status_code==200,inspected.text
        assert inspected.json()['stateful_inputs']==[source.name]
        assert not inspected.json()['physical_inputs_checked']
