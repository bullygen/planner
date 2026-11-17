"""Training §41: состав и revisions на готовых JSON/файлах, без обучения/физики."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import (
    BenchmarkRun,
    DataProduct,
    DatasetManifest,
    ModelRegistryEntry,
    ScenarioGeneratorConfig,
    TrainingRun,
)
from mission_planner.plugins.training.core.storage import publish_json
from mission_planner.plugins.training.graph_transformer.workflow.project import (
    FORMAT,
    REQUIRED_ROLES,
    ROLES,
    read_binding,
    read_project,
    validate_project,
)
from mission_planner.storage.local_project_store import ProjectStore, digest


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


def save(planner, bindings, parent=None):
    return planner.run_task(parent if parent is not None else planner.project, task='training_project', bindings=bindings)


def test_all_roles_share_exact_source_versions_and_do_not_load_weights(project_fixture, monkeypatch):
    planner, bindings = project_fixture
    before = planner.project.to_dict()
    original = planner.artifact_store.read_artifact
    def read(project_id, reference):
        assert reference.role != 'model-weights', 'No torch, pickle or weight bytes in RAM'
        return original(project_id, reference)
    monkeypatch.setattr(planner.artifact_store, 'read_artifact', read)
    result = save(planner, bindings)
    value = validate_project(read_project(planner, result))
    assert set(value['bindings']) == set(ROLES)
    assert all(value['bindings'][role] for role in REQUIRED_ROLES)
    assert read_binding(planner, result, 'TeacherEngineConfig') == {'restarts': 2}
    assert read_binding(planner, result, 'SimulatorConfig') == {'engine': 'lab-twin', 'voltage': 3.5}
    assert read_binding(planner, result, 'L4Config') == {'engine': 'lab-science', 'unit': 'V'}
    assert read_binding(planner, result, 'TrainingRun')['config'] == {'learning_rate': .01}
    assert read_binding(planner, result, 'ModelArtifact').role == 'model-weights'
    assert read_binding(planner, result, 'ModelRegistryEntry')['state'] == 'EXPERIMENTAL'
    assert value['bindings']['ScenarioGeneratorConfig'][0]['source_ref'] == value['bindings']['TeacherEngineConfig'][0]['source_ref']
    assert len([key for key in result.artifacts if key.startswith('source-')]) == 6
    for name, item in before['items'].items():
        if name != 'metadata':
            assert planner.project.get_item(name).to_dict() == item
    from mission_planner.domain.publications import KEY, validate_publications
    validate_publications(planner.project, previous=before)
    old_metadata = dict(before['items']['metadata'])
    new_metadata = planner.project.get_item('metadata').to_dict()
    for metadata in (old_metadata, new_metadata):
        metadata['provenance'] = {key: value for key, value in metadata['provenance'].items() if key != KEY}
    assert old_metadata == new_metadata
    assert save(planner, bindings).to_dict() == result.to_dict()
    assert planner.journal.entries[-1]['operation'] == 'run_task'
    catalogue = planner.get_catalogue()
    assert 'training_project' not in catalogue['operations']
    assert catalogue['tasks']['training_project']['input_formats']['dataproduct'] == (FORMAT,)


def test_initial_composition_does_not_invent_unperformed_steps(project_fixture):
    planner, _ = project_fixture
    source = planner.project.get_item('source-v1')
    result = planner.run_task(source, task='training_project')
    value = read_project(planner, result)
    assert value['parent'] is None
    assert {role for role, rows in value['bindings'].items() if rows} == {'ScenarioGeneratorConfig', 'TeacherEngineConfig'}


def test_configure_revision_keeps_previous_runs_and_archived_sources(project_fixture, tmp_path):
    planner, bindings = project_fixture
    first = save(planner, bindings)
    old_value = deepcopy(first.data)
    old_run = planner.project.get_item('completed').to_dict()
    old_fingerprint = planner.project.fingerprint()
    source = planner.project.get_item('source-v1').to_dict()
    source['name'] = 'source-v2'; source['config']['teacher']['restarts'] = 5
    planner.configure(planner.project, entity=source)
    assert planner.project.fingerprint() != old_fingerprint
    updated = deepcopy(bindings)
    for role in ('ScenarioGeneratorConfig', 'TeacherEngineConfig'):
        updated[role][0]['name'] = 'source-v2'
    second = save(planner, updated, first)
    assert second.data['revision_id'] != first.data['revision_id']
    assert second.data['parent']['revision_id'] == first.data['revision_id']
    assert read_binding(planner, first, 'TeacherEngineConfig') == {'restarts': 2}
    assert read_binding(planner, second, 'TeacherEngineConfig') == {'restarts': 5}
    assert first.data == old_value and planner.project.get_item('completed').to_dict() == old_run
    # Даже изменение объекта Python не подменяет уже сохранённую ссылку.
    planner.project.get_item('source-v1').config['teacher']['restarts'] = 99
    assert read_binding(planner, first, 'TeacherEngineConfig') == {'restarts': 2}
    store = planner.artifact_store
    store.save(planner.project.name, planner.project)
    restored = store.open(planner.project.name)
    assert restored.get_item(first.name).to_dict() == first.to_dict()
    archive = store.export_bundle(planner.project.name, tmp_path / 'project.tar.gz')
    copied = store.import_bundle('copied', archive)
    context = NS(project=copied, artifact_store=store)
    assert read_binding(context, copied.get_item(first.name), 'TeacherEngineConfig') == {'restarts': 2}
    assert read_project(context, copied.get_item(second.name))['parent'] == second.data['parent']


@pytest.mark.parametrize('role,selector', [
    ('TeacherEngineConfig', {'name': 'source-v1', 'path': ['config', 'missing']}),
    ('TeacherEngineConfig', {'name': 'source-v1', 'path': ['config', 'teacher', 'restarts']}),
    ('TeacherEngineConfig', {'name': 'source-v1', 'path': [-1]}),
    ('TeacherEngineConfig', {'name': 'source-v1', 'path': [True]}),
    ('DatasetManifest', {'name': 'completed'}),
    ('TrainingRun', {'name': 'completed', 'path': ['config']}),
    ('ModelArtifact', {'name': 'completed', 'artifact_role': 'training-resume'}),
    ('ModelArtifact', {'name': 'source-v1', 'artifact_role': 'model-weights'}),
    ('L4Config', {'name': 'source-v1', 'module': 'arbitrary.code'}),
    ('SimulatorConfig', {'name': 'not-found'}),
])
def test_invalid_selection_never_changes_project_or_publishes_sources(project_fixture, role, selector):
    planner, _ = project_fixture
    before = planner.project.to_dict()
    root = planner.artifact_store.project_path(planner.project.name)
    files = set(root.rglob('*'))
    with pytest.raises(Exception, match='TRAINING_PROJECT_'):
        save(planner, {role: [selector]})
    assert planner.project.to_dict() == before
    assert set(root.rglob('*')) == files


def test_corrupt_model_file_fails_before_publication(project_fixture):
    planner, bindings = project_fixture
    ref = planner.project.get_item('completed').artifacts[0]
    path = planner.artifact_store.project_path(planner.project.name) / ref.relative_path
    path.write_bytes(b'x' * ref.size_bytes)
    before = planner.project.to_dict()
    with pytest.raises(Exception, match='ARTIFACT_CORRUPTED'):
        save(planner, bindings)
    assert planner.project.to_dict() == before


def test_manifest_failure_does_not_publish_half_composition(project_fixture, monkeypatch):
    from mission_planner.plugins.training.graph_transformer.workflow import project
    planner, bindings = project_fixture
    before = planner.project.to_dict()
    original = project.publish_json
    def publish(planner, role, value):
        if role == 'training-project-manifest':
            raise OSError('fixture write failure')
        return original(planner, role, value)
    monkeypatch.setattr(project, 'publish_json', publish)
    with pytest.raises(Exception, match='fixture write failure'):
        save(planner, bindings)
    assert planner.project.to_dict() == before


def test_externalized_composition_reads_manifest_without_hydrating_payload(project_fixture, monkeypatch):
    planner, bindings = project_fixture
    planner.payload_threshold_bytes = 1
    result = save(planner, bindings)
    assert result.data['bindings'] == {}
    assert result.data['payload_refs']['bindings']['sha256']
    def forbidden(*args, **kwargs):
        raise AssertionError('No bulk hydration')
    monkeypatch.setattr(planner, 'materialize', forbidden)
    assert read_binding(planner, result, 'TeacherEngineConfig') == {'restarts': 2}


def test_manifest_identity_and_display_cannot_differ(project_fixture):
    planner, bindings = project_fixture
    result = save(planner, bindings)
    damaged = deepcopy(result.data)
    damaged['source_project_id'] = 'changed'
    with pytest.raises(Exception, match='TRAINING_PROJECT_CHANGED'):
        validate_project(damaged)
    result.data['source_project_id'] = 'changed'
    with pytest.raises(Exception, match='TRAINING_PROJECT_CHANGED'):
        read_project(planner, result)


def test_saved_roles_and_indices_cannot_silently_select_another_result(project_fixture):
    planner, bindings = project_fixture
    result = save(planner, bindings)
    malformed = deepcopy(result.data)
    malformed['bindings']['DatasetManifest'][0]['entity_type'] = 'TrainingRun'
    malformed['revision_id'] = digest({key: value for key, value in malformed.items() if key != 'revision_id'})
    with pytest.raises(Exception, match='TRAINING_PROJECT_INVALID'):
        validate_project(malformed)
    for role, index in [('ModelArtifact', -1), ('ModelArtifact', True), ('ModelArtifact', 2), ('unknown', 0)]:
        with pytest.raises(Exception, match='TRAINING_PROJECT_BINDING_MISSING'):
            read_binding(planner, result, role, index)
    with pytest.raises(Exception, match='TRAINING_PROJECT_BINDING_INVALID'):
        planner.run_task(result, task='training_project')


def test_http_composition_uses_existing_queue_and_reopens_with_exact_sources(project_fixture, monkeypatch):
    from fastapi.testclient import TestClient

    from mission_planner.adapters.web.api import create_app
    from mission_planner.app import run_controller
    from mission_planner.app.job_manager import JobManager
    planner, bindings = project_fixture
    store = planner.artifact_store
    store.save(planner.project.name, planner.project)
    monkeypatch.setattr(run_controller, 'software_manifest', lambda **kwargs: {'fixture': 'literal-json-only'})
    monkeypatch.setattr('mission_planner.app.provenance.software_manifest', run_controller.software_manifest)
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
