"""§§4–5: сохранённые контракты и несколько размещений в сетке 10 s, без SOAP."""

from planner.runtime.extensions import ApplicationPlugin

from planner.plugins.science.spacecraft.spacecraft_observations import SpacecraftObservations
from tests.fixtures.spacecraft import observation_intent as intent


def test_authenticated_api_runs_read_only_view_for_saved_intent(tmp_path):
    from fastapi.testclient import TestClient
    from aps_app.adapters.web.api import create_app
    from planner.runtime.extensions import ExampleTemplate
    plugin=ApplicationPlugin(name='observations',tasks=(SpacecraftObservations,),
        examples={'tiny':ExampleTemplate(title='Контракт',factory=lambda **kwargs:intent(),instruction='Проверьте контракт',default=True)})
    app=create_app(tmp_path,plugins=(plugin,),allow_insecure_lan=True,allowed_hosts=['testserver'])
    app.state.auth.create_user('operator','test-password-with-length','admin',bootstrap=True)
    with TestClient(app) as client:
        url='/api/projects/tiny/objects/intent/tasks/spacecraft_observations'
        assert client.get(url).status_code==401
        response=client.post('/api/session/login',json={'username':'operator','password':'test-password-with-length'})
        client.headers['x-csrf-token']=response.json()['csrf_token']
        assert client.post('/api/projects',json={'id':'tiny'}).status_code==200
        fingerprint=client.get('/api/projects/tiny').json()['fingerprint']
        created=client.post('/api/projects/tiny/demo',json={'fingerprint':fingerprint})
        assert created.status_code==200,created.text
        response=client.get(url+'?offset=0&limit=1')
        assert response.status_code==200,response.text
        assert response.json()['observations'][0]['obs_type']['status']=='PENDING'
        assert client.get(url+'?limit=101').json()['code']=='0760_OBSERVATION_PAGE_INVALID'
        assert client.get(url+'?unknown=1').json()['code']=='0760_OBSERVATION_PAGE_INVALID'
