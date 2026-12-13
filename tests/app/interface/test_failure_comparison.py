"""Сводка и просмотр отказов: готовые строки и буквальный oracle, без миссий."""

import pytest

from planner.domain import EnsembleResult
from planner.plugins.twin.failures.comparison import group, report

SPECS = [{'name':'delay','metric':'duration','direction':'min','unit':'s'},
         {'name':'completion','metric':'completion','direction':'max','unit':'1'}]


def snapshot(identity='fixture'):
    rows = [dict(success=index==0,execution_success=True,observation_success=index==0,
        failure_modes=[] if index==0 else ['DATA_LOSS','DATA_LOSS'], science_degradation={
            'delay': {'reference':10.,'realized':12.+index,'signed_loss':2.+index},
            'completion':{'reference':1.,'realized':.5,'signed_loss':.5}}) for index in range(2)]
    return report(identity,'stratified_monte_carlo',SPECS,
        [group('nominal / outage',.25,rows,SPECS,interval=[.1,.9])])


def test_http_reader_and_externalized_samples_never_load_blobs_or_start_engines(tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    from aps_app.adapters.web.api import create_app
    from planner.runtime.registry import EngineRegistry
    from planner.storage.payloads import externalize
    app=create_app(tmp_path,allow_insecure_lan=True,allowed_hosts=['testserver'])
    app.state.auth.create_user('operator','fixture-password','admin',bootstrap=True)
    store=app.state.store;project=store.create('comparison')
    mc=EnsembleResult(name='mc',schedule_hash='fixture',summary={'failure_comparison':snapshot()},samples=[{'large':'must_not_read'}])
    project.add_item(externalize(mc,store,project.name,threshold_bytes=1));store.save(project.name,project)
    before=project.fingerprint()
    def forbidden(*args,**kwargs):pytest.fail('Просмотр не должен читать blobs или вызывать модели')
    monkeypatch.setattr(type(store),'read_artifact',forbidden)
    monkeypatch.setattr(EngineRegistry,'resolve',forbidden)
    with TestClient(app) as client:
        url='/api/projects/comparison/objects/mc/tasks/failure_comparison'
        assert client.get(url).status_code==401
        assert client.post('/api/session/login',json={'username':'operator','password':'fixture-password'}).status_code==200
        response=client.get(url+'?metric=delay&limit=1')
        assert response.status_code==200 and response.json()['rows'][0]['science']['signed_loss_mean']==2.5
        assert 'must_not_read' not in response.text
        catalogue = client.get('/api/catalogue')
        assert catalogue.status_code == 200
        assert catalogue.json()['tasks']['failure_comparison']['read_only']
        # The constructor reads the installed contract. Removed legacy fragments
        # must not become an alternate view or cause a calculation.
        for asset in ('failure-comparison.html', 'failure-comparison.js'):
            answer = client.get('/api/extensions/failure_comparison/' + asset)
            assert answer.json()['code'] == '0086_ARTIFACT_FORBIDDEN'
        assert client.get('/api/jobs').json() == []
    assert store.open(project.name).fingerprint()==before
