"""Сохранение календарного времени через HTTP и обычный worker без браузера."""
import subprocess
from pathlib import Path

from antenna.system_program_cases import observing_system
from fastapi.testclient import TestClient

import mission_planner
from mission_planner.adapters.web.api import create_app
from mission_planner.app.job_manager import JobManager
from mission_planner.app.worker import run_worker
from mission_planner.plugins.experiment.composition import revise_program_time


def test_calendar_client_preserves_drafts_and_does_not_treat_requested_time_as_verified():
    module = Path(mission_planner.__file__).parent/'ui'/'program_calendar.js'
    subprocess.run(['node','tests/interface/program_calendar_ui.js',str(module)],check=True)


def test_calendar_revision_runs_through_the_existing_http_configuration_and_queue(tmp_path):
    planner, _, original = observing_system()
    changed = revise_program_time(original,name='calendar-version',request_id='common-first',start_s=65.,duration_s=25.)
    app=create_app(tmp_path,allow_insecure_lan=True,allowed_hosts=['testserver'])
    app.state.store.create(planner.project.name)
    app.state.store.save(planner.project.name,planner.project)
    app.state.auth.create_user('operator','calendar-program-password','planner',bootstrap=True)
    with TestClient(app) as client:
        login=client.post('/api/session/login',json={'username':'operator','password':'calendar-program-password'})
        client.headers['x-csrf-token']=login.json()['csrf_token']
        root='/api/projects/'+planner.project.name
        fingerprint=client.get(root).json()['fingerprint']
        payload={'fingerprint':fingerprint,'attributes':{'entity':changed.to_dict()}}
        response=client.post(root+'/operations/configure',json=payload)
        assert response.status_code==200,response.text
        after=response.json()['fingerprint']
        assert client.get('/api/jobs').json()==[]
        stale=client.post(root+'/operations/configure',json=payload)
        assert stale.status_code==409,stale.text
        response=client.post(root+'/operations/run_task',json={'fingerprint':after,'object_name':changed.name,
            'attributes':{'task':'evaluate_experiment_system','repair_limit':0,'compute_budget':{
                'cpu_count':1,'rss_bytes':512*1024**2,'wall_time_s':40.,'cpu_time_s':40.,'simulator_calls':30,'cancel_grace_s':1.}}})
        assert response.status_code==200,response.text
        job_id=response.json()['job']['id'];run_worker(tmp_path,once=True,job_id=job_id)
        job=JobManager(app.state.store).get(job_id)
        assert job['status']=='COMPLETE',job.get('error')
        project=app.state.store.open(planner.project.name);result=project.get_item(job['result_name'])
        assert result.feasible and result.twin.success
        action=next(row for row in result.twin.executed_actions if row.goal_id=='common-first')
        assert (action.start_s,action.duration_s)==(65.,25.)
        assert project.get_item(original.name).to_dict()==original.to_dict()
        assert project.get_item(changed.name).data['observations'][0]['window_s']==[60.,90.]
