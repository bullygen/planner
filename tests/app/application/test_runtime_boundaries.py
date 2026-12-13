"""Новый условный прибор: общий check, управление и worker без встроенных моделей."""

import json

from planner import MissionPlanner
from planner.domain import DataProduct
from tests.fixtures.laboratory import PLUGIN, ReadSensor


def test_worker_completes_without_builtin_engines_or_simulator_installation(tmp_path, monkeypatch):
    from soap_adapter import provenance as soap_provenance

    from aps_app.jobs.execution import invocation
    from aps_app.jobs import run_controller
    from aps_app.jobs.job_manager import JobManager
    from planner.storage.local_project_store import ProjectStore

    def forbidden(*args, **kwargs):
        raise AssertionError('Unrelated simulator installation must not be inspected')

    monkeypatch.setattr(soap_provenance, 'soap_manifest', forbidden)
    monkeypatch.setattr(invocation, 'MissionPlanner', lambda *args, plugins=None, **kwargs: MissionPlanner(*args, plugins=(PLUGIN,), **kwargs))
    store = ProjectStore(tmp_path)
    project = store.create('laboratory')
    product = DataProduct(name='input', format_id='laboratory-readings-1.0')
    project.add_item(product)
    store.save(project.name, project)
    jobs = JobManager(store, plugins=(PLUGIN,))
    job = jobs.enqueue(project.name, 'run_task', product.name, {'task': ReadSensor.TASK}, 'test', project.fingerprint())
    claim = jobs.claim(job_id=job['id'])
    run_controller.execute_job(store.root, job['id'], claim['token'])
    final = jobs.get(job['id'])
    assert final['status'] == 'COMPLETE', final
    assert store.open(project.name).get_item(final['result_name']).data == {'value': 1., 'fixture': True}
    manifest = json.loads((store.project_path(project.name) / 'runs' / job['id'] / 'manifest.json').read_text())
    assert manifest['versions']['plugin_inputs'] == {}
    assert {row['spec']['plugin_id'] for row in manifest['versions']['engines']} == {'laboratory'}
