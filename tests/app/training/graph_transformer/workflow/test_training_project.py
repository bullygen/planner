"""Training §41: состав и revisions на готовых JSON/файлах, без обучения/физики."""
from types import SimpleNamespace as NS

import pytest

from planner import MissionPlanner
from planner.domain import (
    BenchmarkRun,
    DataProduct,
    DatasetManifest,
    ModelRegistryEntry,
    ScenarioGeneratorConfig,
    TrainingRun,
)
from planner.plugins.training.core.storage import publish_json

from planner.plugins.training.graph_transformer.workflow.project import ROLES, read_binding
from planner.storage.local_project_store import ProjectStore, digest


@pytest.fixture
def project_fixture(tmp_path):
    store = ProjectStore(tmp_path / 'data')
    project = store.create('training-composition')
    planner = MissionPlanner(project, artifact_store=store, run_directory=tmp_path / 'run')
    source = ScenarioGeneratorConfig(name='source-v1', config={'generation': {'families': []},
        'teacher': {'restarts': 2}, 'simulation': {'workers': 1}, 'science': {'enabled': False}})
    # Неизвестный прибор: JSON-пути не требуют его схемы в domain или в MSB.
    settings = DataProduct(name='laboratory-v1', format_id='lab-settings-1.0',
        data={'simulator': {'engine': 'lab-twin', 'voltage': 3.5}, 'science': {'engine': 'lab-science', 'unit': 'V'}})
    weights = store.put_artifact(project.name, b'fixed-file-not-a-real-checkpoint', role='model-weights', media_type='application/octet-stream')
    contract = publish_json(planner, 'model-contract', {'fixture': True, 'weights_sha256': weights.sha256})
    dataset = DatasetManifest(name='dataset', manifest={'dataset_id': 'ready-fixture'})
    run = TrainingRun(name='completed', config={'learning_rate': .01}, state='COMPLETE', artifacts=[weights, contract])
    benchmark = BenchmarkRun(name='comparison', model_hash=contract.sha256, dataset_hash=digest(dataset.manifest))
    entry = ModelRegistryEntry(name='experimental', contract={'fixture': True}, artifacts=[weights, contract])
    for item in (source, settings, dataset, run, benchmark, entry):
        project.add_item(item)
    bindings = {role: [] for role in ROLES}
    bindings.update({
        'ScenarioGeneratorConfig': [{'name': source.name}],
        'TeacherEngineConfig': [{'name': source.name, 'path': ['config', 'teacher']}],
        'SimulatorConfig': [{'name': settings.name, 'path': ['data', 'simulator']}],
        'L4Config': [{'name': settings.name, 'path': ['data', 'science']}],
        'DatasetManifest': [{'name': dataset.name}], 'TrainingRun': [{'name': run.name}],
        'ModelArtifact': [{'name': entry.name, 'artifact_role': role} for role in ('model-weights', 'model-contract')],
        'BenchmarkRun': [{'name': benchmark.name}], 'ModelRegistryEntry': [{'name': entry.name}]})
    return planner, bindings


def test_http_composition_uses_existing_queue_and_reopens_with_exact_sources(project_fixture, monkeypatch):
    from fastapi.testclient import TestClient

    from aps_app.adapters.web.api import create_app
    from aps_app.jobs import run_controller
    from aps_app.jobs.job_manager import JobManager
    planner, bindings = project_fixture
    store = planner.artifact_store
    store.save(planner.project.name, planner.project)
    monkeypatch.setattr(run_controller, 'software_manifest', lambda **kwargs: {'fixture': 'literal-json-only'})
    monkeypatch.setattr('planner.runtime.provenance.software_manifest', run_controller.software_manifest)
    app = create_app(store.root, allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('fixture', 'test-password-with-length', 'admin', bootstrap=True)
    with TestClient(app) as client:
        login = client.post('/api/session/login', json={'username': 'fixture', 'password': 'test-password-with-length'})
        client.headers['x-csrf-token'] = login.json()['csrf_token']
        catalogue = client.get('/api/catalogue').json()
        assert 'training_project' in catalogue['tasks']
        asset = next(view for view in catalogue['web_extensions'] if view['name'] == 'training')
        assert 'Сохранить состав' in client.get(asset['module']).text
        response = client.post('/api/projects/' + planner.project.name + '/operations/run_task', json={
            'object_name': 'source-v1', 'fingerprint': planner.project.fingerprint(),
            'attributes': {'task': 'training_project', 'bindings': bindings}})
        assert response.status_code == 200, response.text
        job = response.json()['job']
        jobs = JobManager(store)
        assert job['execution_kind'] == 'trainer'
        claim = jobs.claim(kind='trainer', job_id=job['id'])
        run_controller.execute_job(store.root, job['id'], claim['token'])
        finished = jobs.get(job['id'])
        assert finished['status'] == 'COMPLETE', finished
        reopened = store.open(planner.project.name)
        result = reopened.get_item(finished['result_name'])
        assert read_binding(NS(project=reopened, artifact_store=store), result, 'TeacherEngineConfig') == {'restarts': 2}
        assert reopened.get_item('completed').config == {'learning_rate': .01}
        # Публикация только конфигураций: исходная fixture-модель не объявляется
        # полноценным DatasetManifest, поэтому берём начальный состав без неё.
        response = client.post('/api/projects/' + planner.project.name + '/operations/run_task', json={
            'object_name': 'source-v1', 'fingerprint': reopened.fingerprint(),
            'attributes': {'task': 'training_project'}})
        initial_job = response.json()['job']
        claim = jobs.claim(kind='trainer', job_id=initial_job['id'])
        run_controller.execute_job(store.root, initial_job['id'], claim['token'])
        initial = jobs.get(initial_job['id'])
        assert initial['status'] == 'COMPLETE'
        response = client.post('/api/projects/' + planner.project.name + '/operations/run_task', json={
            'object_name': initial['result_name'], 'fingerprint': store.open(planner.project.name).fingerprint(),
            'attributes': {'task': 'training_project_files'}})
        assert response.status_code == 200, response.text
        files_job = response.json()['job']
        claim = jobs.claim(kind='trainer', job_id=files_job['id'])
        run_controller.execute_job(store.root, files_job['id'], claim['token'])
        finished = jobs.get(files_job['id'])
        assert finished['status'] == 'COMPLETE', finished
        layout = store.open(planner.project.name).get_item(finished['result_name'])
        assert (store.project_path(planner.project.name) / layout.data['manifest_path']).is_file()
