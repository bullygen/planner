"""A25: счётчики на крошечных двойниках контракта, без научной кампании."""

import json
from types import SimpleNamespace as NS

from planner import MissionPlanner
from planner.runtime.runs.evaluation_measurements import FILENAME
from tests.fixtures.measurement_engines import registry, setup


def test_worker_publishes_measurement_for_authenticated_export(tmp_path, monkeypatch):
    """Реальный controller/очередь/store/HTTP, вычислительные плагины — doubles."""
    from fastapi.testclient import TestClient
    from aps_app.adapters.web.api import create_app
    from aps_app.jobs.execution import invocation
    from aps_app.jobs import run_controller
    from aps_app.jobs.job_manager import JobManager
    from planner.storage import ProjectStore
    store = ProjectStore(tmp_path); project = store.create('measured')
    _, intent = setup(); project.add_item(intent); store.save('measured', project)
    custom = registry()
    from planner.domain import EngineSpec
    custom.engines['twin', 'soap'] = NS(spec=EngineSpec(name='soap', kind='twin', plugin_id='soap',
        plugin_version='fixture', implementation_digest='b'*64, scenarios=['spacecraft']), cancelled=None)
    monkeypatch.setattr(invocation, 'MissionPlanner', lambda project, **options: MissionPlanner(project, registry=custom, **options))
    versions = lambda **kw: {'source_sha256': 'a'*64}
    # Admission and execution describe the same deliberately synthetic providers.
    monkeypatch.setattr(run_controller, 'software_manifest', versions)
    monkeypatch.setattr('planner.runtime.provenance.software_manifest', versions)
    jobs = JobManager(store)
    job = jobs.enqueue('measured', 'evaluate', intent.name, {}, 'fixture', project.fingerprint())
    claim = jobs.claim(job_id=job['id'])
    run_controller.execute_job(tmp_path, job['id'], claim['token'])
    final = jobs.get(job['id'])
    assert final['status'] == 'COMPLETE', final
    reopened = store.open('measured')
    run = reopened.get_item(job['id'])
    assert run.provenance['evaluation_measurements'].role == 'evaluation-measurements'
    directory = store.project_path('measured')/'runs'/job['id']
    output = json.loads((directory/'output-project.json').read_text())
    assert job['id'] not in output['items']  # Недиетерминированный manifest вне replay graph.
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('reader', 'short-counter-password', 'viewer')
    with TestClient(app) as client:
        url = f"/api/projects/measured/objects/{final['result_name']}/tasks/evaluation_measurements"
        assert client.get(url).status_code == 401
        assert client.post('/api/session/login', json={'username': 'reader', 'password': 'short-counter-password'}).status_code == 200
        response = client.get(url)
        assert response.status_code == 200, response.text
        metadata = response.json()['measurement']
        assert metadata['l3_simulator_calls'] == metadata['l4_synthetic_runs'] == 1
        assert response.json()['source']['run_name'] == job['id']
        assert response.json()['source']['source_sha256'] == 'a'*64
        log = client.get(f"/api/jobs/{job['id']}/artifacts/{FILENAME}")
        assert log.status_code == 200
        assert json.loads(log.content)['evaluation_ref'] == final['result_name']
