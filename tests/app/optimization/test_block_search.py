"""Общий L1/L2 перенос двух синтетических действий; без SOAP, L3/L4 и обучения."""

from planner.domain import ExperimentIntent
from tests.fixtures.gds_inputs import fixture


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
