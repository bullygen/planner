"""Создать обработку полями, выбрать её в составе и запустить обычную очередь."""

from copy import deepcopy

from fastapi.testclient import TestClient
from tests.app.antenna.system_program_cases import observing_system

from aps_app.adapters.web.api import create_app
from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.run_controller import execute_job
from planner.plugins.science_channels import read_channel_result


def test_forms_create_and_bind_workflow_then_execute_it_through_http(tmp_path):
    planner, _, system = observing_system()
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.store.create(planner.project.name)
    app.state.store.save(planner.project.name, planner.project)
    app.state.auth.create_user('operator', 'workflow-form-password', 'planner')
    with TestClient(app, base_url='https://testserver') as client:
        login = client.post('/api/session/login', json={'username':'operator','password':'workflow-form-password'})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        catalogue = client.get('/api/catalogue').json()
        assert not any(item['name'] == 'processing' for item in catalogue['web_extensions'])
        form = catalogue['input_forms']['analysis_workflow']
        value = deepcopy(form['draft']); value['name'] = 'saved-processing'
        root = '/api/projects/' + planner.project.name
        def configure(entity, form_name):
            return client.post(root + '/operations/configure', json={
                'fingerprint':client.get(root).json()['fingerprint'],
                'attributes':{'entity':entity,'input_form':form_name}})
        saved = configure(value, 'analysis_workflow')
        assert saved.status_code == 200, saved.text
        draft = system.to_dict(); draft['name'] = 'composition-before-program'
        draft['data']['observations'] = []
        draft['data']['workflow_ref'] = value['name']
        saved_draft = configure(draft, 'experiment_system')
        assert saved_draft.status_code == 200, saved_draft.text
        experiment = system.to_dict(); experiment['name'] = 'with-processing'
        experiment['data']['workflow_ref'] = 'missing'
        before = client.get(root).json()['fingerprint']
        rejected = configure(experiment, 'experiment_system')
        assert rejected.status_code == 400 and rejected.json()['code'] == '1477_SYSTEM_WORKFLOW_MISSING'
        assert client.get(root).json()['fingerprint'] == before
        experiment['data']['workflow_ref'] = value['name']
        saved = configure(experiment, 'experiment_system')
        assert saved.status_code == 200, saved.text
        response = client.post(root + '/operations/run_task', json={
            'object_name':experiment['name'],'fingerprint':client.get(root).json()['fingerprint'],
            'attributes':{'task':'evaluate_experiment_system','repair_limit':0}})
        assert response.status_code == 200, response.text
        job = response.json()['job']
    jobs = JobManager(app.state.store)
    claim = jobs.claim(kind='worker',job_id=job['id'])
    execute_job(app.state.store.root,job['id'],claim['token'])
    final = jobs.get(job['id'])
    assert final['status'] == 'COMPLETE', final['error']
    project = app.state.store.open(planner.project.name)
    evaluation = project.get_item(final['result_name'])
    workflow = evaluation.provenance['system_workflow']
    assert evaluation.feasible and workflow['status'] == 'COMPLETE'
    output = workflow['outputs']['analysis']
    assert output['placeholder'] is True
    assert read_channel_result(project.get_item(output['name']))['workflow_status'] == 'COMPLETE'
    assert project.get_item('saved-processing').steps == value['steps']
