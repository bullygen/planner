"""Environment approval, provider-independent catalogue reads and worker pinning."""

import json
from copy import deepcopy

import pytest
from aps_app.catalogue.manifest import export_environment, validate_environment
from aps_app.catalogue.store import EnvironmentStore
from aps_app.jobs.environment import environment_digest
from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.queue_store import SQLQueueStore
from aps_app.jobs.worker import run_worker
from aps_app.projects.service import ProjectService
from msb_arch import Super

from planner import MissionPlanner
from planner.domain import DataProduct, EngineProfile, MissionProject, PipelineDefinition
from planner.domain.models import Entity
from planner.errors import PlannerError
from planner.ports.operation import OperationDescriptor, object_schema
from planner.runtime.extensions import ApplicationPlugin
from planner.storage.local_project_store import ProjectStore, digest


def test_runtime_profile_and_job_fingerprint_use_their_own_soap_inputs(monkeypatch):
    from aps_app.catalogue.manifest import verify_environment
    from planner.plugins import runtime_provenance
    from planner.runtime.provenance import software_manifest
    from soap_adapter import provenance
    def installation(*args,**kwargs):
        return {'actual_binary_sha256':'a'*64,'actual_assets_sha256':{'station.dat':'b'*64}}
    monkeypatch.setattr(runtime_provenance,'soap_manifest',installation)
    monkeypatch.setattr(provenance,'soap_manifest',installation)
    with MissionPlanner(MissionProject(name='empty-input'),model_inputs={'soap':{}}) as empty, \
            MissionPlanner(MissionProject(name='with-input'),model_inputs={'soap':{'station.dat':{'sha256':'c'*64}}}) as science:
        profile=export_environment(planner=empty,allow_checkout=True)
        assert verify_environment(science,profile)['digest']==profile['digest']
        inputs=software_manifest(planner=science)['plugin_inputs']['aps.builtin']['soap_active']
        assert inputs['actual_assets_sha256']=={'station.dat':'c'*64}
        assert profile['software']['plugin_inputs']['aps.builtin']['soap_active']=={'actual_binary_sha256':'a'*64}
        legacy=export_environment(planner=empty,allow_checkout=True,include_project_inputs=True)
        with pytest.raises(PlannerError,match='ENVIRONMENT_MISMATCH'):
            verify_environment(science,legacy)


class CatalogueInput(Entity):
    """A provider type unknown to the API interpreter until its package is installed."""
    sample_rate: float = 1.


class Measure(Super):
    OPERATION = 'laboratory__measure'
    calls = 0

    def _laboratory__measure_catalogueinput(self, obj, attributes):
        type(self).calls += 1
        return DataProduct(name='measured', format_id='fixture', data={'value': obj.sample_rate})


def declared_planner():
    descriptor = OperationDescriptor(id='laboratory__measure', operation='laboratory__measure', provider_id='laboratory',
        provider_version='1.0', role='science', input_types=(CatalogueInput,), result_types=(DataProduct,),
        parameters_schema=object_schema({'gain': {'type': 'number', 'default': 1.}}), permissions=('write',),
        presentation={'title': 'Измерение', 'group': 'measurements', 'level': 'L4',
                      'input_port': {'unit': 'Hz'}, 'output_port': {'unit': 'Hz'}, 'render_hints': ['table']})
    plugin = ApplicationPlugin(name='laboratory', version='1.0', operations=((Measure, descriptor),))
    return MissionPlanner(MissionProject(name='catalogue'), plugins=(plugin,))


def reseal(value):
    value['catalog_digest'] = digest(value['catalogue'])
    value['engine_digest'] = environment_digest(value['software'], value['executor'])
    value['digest'] = digest({key: item for key, item in value.items() if key != 'digest'})
    return value


@pytest.fixture
def manifest():
    planner = declared_planner()
    try:
        return export_environment(planner=planner, allow_checkout=True)
    finally:
        planner.close()


def test_registered_type_and_operation_appear_without_execution(manifest):
    row = manifest['catalogue']['operations']['laboratory__measure']
    assert row['input_port']['types'] == ['CatalogueInput'] and row['input_port']['unit'] == 'Hz'
    assert row['output_port']['unit'] == 'Hz' and row['level'] == 'L4'
    typed = manifest['catalogue']['types']['CatalogueInput']
    assert typed['presentation_schema']['properties']['sample_rate'] == {'type': 'number'}
    assert typed['validation'] == 'MSB/provider'
    assert manifest['scientific_readiness'] == 'not_validated' and Measure.calls == 0
    assert manifest['catalogue']['operations']['inspect']['input_port']['unit'] is None


def test_immutable_snapshots_approval_conflicts_and_disabled_profiles(database, manifest):
    registry = EnvironmentStore(database)
    initial = registry.publish('lab', manifest)
    assert initial['revision'] == 1
    with pytest.raises(PlannerError, match='ENVIRONMENT_REVISION_CONFLICT'):
        registry.publish('lab', manifest)
    changed = registry.publish('lab', manifest, expected_revision=1, enabled=False)
    assert changed['revision'] == 2 and not changed['enabled']
    assert registry.manifest(initial['manifest_digest']) == manifest
    with pytest.raises(PlannerError, match='ENVIRONMENT_DISABLED'):
        registry.select('lab', 2)
    with pytest.raises(PlannerError, match='ENVIRONMENT_REVISION_CONFLICT'):
        registry.select('lab', 1)


def test_saved_manifest_never_imports_named_types(database, manifest, monkeypatch):
    import importlib
    saved = deepcopy(manifest)
    saved['catalogue']['types']['CatalogueInput']['module'] = 'provider_absent_from_api.module'
    reseal(saved)
    registry = EnvironmentStore(database)
    registry.publish('remote', saved)
    original = importlib.import_module
    def reject(name, *args, **kwargs):
        assert not name.startswith('provider_absent_from_api')
        return original(name, *args, **kwargs)
    monkeypatch.setattr(importlib, 'import_module', reject)
    assert registry.manifest(saved['digest'])['catalogue']['types']['CatalogueInput']['module'].startswith('provider_absent')


def test_bad_hash_unpinned_image_and_presentation_cannot_override_contract(manifest):
    broken = deepcopy(manifest)
    broken['catalogue']['operations']['inspect']['title'] = 'tampered'
    with pytest.raises(PlannerError, match='ENVIRONMENT_MANIFEST_CHANGED'):
        validate_environment(broken)
    image = deepcopy(manifest) | {'image_ref': 'registry.example/app:latest'}
    with pytest.raises(PlannerError, match='ENVIRONMENT_IMAGE_INVALID'):
        validate_environment(reseal(image))
    with pytest.raises(PlannerError, match='OPERATION_DESCRIPTOR_INVALID'):
        OperationDescriptor(id='bad', provider_id='lab', provider_version='1.0', role='science',
            input_types=(CatalogueInput,), result_types=(DataProduct,), presentation={'input_port': {'types': ['Other']}})


def test_selected_environment_is_pinned_and_worker_checks_it(database, tmp_path, monkeypatch):
    monkeypatch.setenv('APS_DATABASE_URL', database.engine.url.render_as_string(hide_password=False))
    store = ProjectStore(tmp_path / 'data')
    manager = JobManager(store, queue_store=SQLQueueStore(database))
    service = ProjectService(database, store, jobs=manager, plugins=(), default_environment='local')
    planner = MissionPlanner(MissionProject(name='producer'), plugins=manager.registry.application_plugins(), artifact_store=store)
    try:
        manifest = export_environment(planner=planner, allow_checkout=True)
    finally:
        planner.close()
    registry = EnvironmentStore(database)
    registry.publish('local', manifest)
    created = service.create('owner'); project = created['project_id']; revision = created['revision']
    service.fork(project, revision, 'work', 'owner')
    for entity in (DataProduct(name='input', format_id='fixture', data={'value': 5}),
            PipelineDefinition(name='graph', profile=EngineProfile(name='explicit'),
                               steps={'read': {'operation': 'inspect', 'obj': '@input', 'get': 'data'}})):
        revision = service.configure(project, 'work', 'owner', base_revision=revision, entity=entity.to_dict())['revision']
    args = {'revision': revision, 'operation': 'run_pipeline', 'object_name': 'graph',
            'attributes': {'bindings': {'input': 'input'}}, 'environment': {'id': 'local', 'revision': 1}}
    job = service.submit(project, 'work', 'owner', request_key='fixed-env', **args)['job_id']
    request = manager.read_request(manager.get(job))
    assert request['provenance']['environment']['manifest_digest'] == manifest['digest']
    registry.publish('local', manifest, expected_revision=1, enabled=False)
    with pytest.raises(PlannerError, match='ENVIRONMENT_DISABLED'):
        service.submit(project, 'work', 'owner', request_key='disabled-default', **(args | {'environment': None}))
    run_worker(store.root, once=True, job_id=job)
    assert manager.get(job)['status'] == 'COMPLETE', manager.get(job)
    result = service.read_job(project, job, 'owner', result=True)
    assert result['manifest']['provenance']['environment']['revision'] == 1
    assert result['result']['data']['steps']['read']['output']['value'] == {'value': 5}
    from importlib.metadata import version
    adapter = 'asc-soap-adapter'
    assert result['manifest']['versions']['packages'][adapter] == version(adapter)
    incompatible = deepcopy(manifest)
    incompatible['software']['packages'][adapter] = '999.0'
    registry.publish('different', reseal(incompatible))
    with pytest.raises(PlannerError, match='ENVIRONMENT_MISMATCH'):
        service.submit(project, 'work', 'owner', request_key='wrong-runtime',
            **(args | {'environment': {'id': 'different', 'revision': 1}}))
    assert len(manager.list(project)) == 1
    assert 'manifest_ref' in json.dumps(result)
    # The executor checks again even when admission was valid. This change is
    # injected into the worker's metadata projection, not the saved request.
    registry.publish('local', manifest, expected_revision=2)
    second = service.submit(project, 'work', 'owner', request_key='runtime-drift',
        **(args | {'environment': None}))['job_id']
    assert manager.read_request(manager.get(second))['provenance']['environment']['revision'] == 3
    registry.publish('local', manifest, expected_revision=3, enabled=False)
    retry = service.submit(project, 'work', 'owner', request_key='runtime-drift', **(args | {'environment': None}))
    assert retry['job_id'] == second and retry['reused']
    from aps_app.catalogue import manifest as export_module
    from aps_app.jobs.run_controller import execute_job
    original = export_module.catalogue_manifest
    def drift(planner):
        changed = original(planner)
        changed['types']['DataProduct']['description'] = 'different runtime contract metadata'
        return changed
    monkeypatch.setattr(export_module, 'catalogue_manifest', drift)
    claim = manager.claim(job_id=second)
    before = store.open(project).fingerprint()
    execute_job(store.root, second, claim['token'])
    failed = manager.get(second)
    assert failed['status'] == 'FAILED' and '0383_ENVIRONMENT_MISMATCH' in failed['error']
    assert store.open(project).fingerprint() == before


def test_http_reads_approved_foreign_catalogue_without_loading_its_provider(tmp_path, manifest, monkeypatch):
    from aps_app.adapters.web.api import create_app
    from fastapi.testclient import TestClient
    app = create_app(tmp_path, plugins=(), allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('owner', 'catalogue-test-password', 'admin')
    app.state.auth.create_user('reader', 'catalogue-reader-password', 'viewer')
    with TestClient(app) as owner, TestClient(app) as reader:
        for client, name, password in ((owner, 'owner', 'catalogue-test-password'),
                                       (reader, 'reader', 'catalogue-reader-password')):
            result = client.post('/api/session/login', json={'username': name, 'password': password})
            client.headers['x-csrf-token'] = result.json()['csrf_token']
        project = owner.post('/api/v1/projects', json={}).json()['project_id']
        saved = deepcopy(manifest)
        saved['catalogue']['types']['CatalogueInput']['module'] = 'not_installed_on_api.provider'
        reseal(saved)
        answer = owner.put('/api/admin/environments/science', json={'manifest': saved, 'expected_revision': 0})
        assert answer.status_code == 200, answer.text
        assert reader.put('/api/admin/environments/denied', json={'manifest': saved, 'expected_revision': 0}).status_code == 403
        url = '/api/v1/projects/' + project + '/environments/science/catalogue'
        assert reader.get(url).status_code == 404
        owner.put('/api/v1/projects/' + project + '/members/reader', json={'role': 'reader'}).raise_for_status()
        def forbidden(*args, **kwargs):
            pytest.fail('A catalogue GET must not load providers or instantiate MissionPlanner')
        monkeypatch.setattr('planner.runtime.extensions.installed_plugins', forbidden)
        monkeypatch.setattr('aps_app.projects.service.MissionPlanner', forbidden)
        result = reader.get(url)
        assert result.status_code == 200, result.text
        assert 'CatalogueInput' in result.json()['catalogue']['types']
        assert 'software' not in result.json() and 'executor' not in result.json()
        assert 'source_sha256' not in result.text and 'input_port' in result.text
