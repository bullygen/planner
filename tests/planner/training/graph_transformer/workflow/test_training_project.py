"""Training §41: состав и revisions на готовых JSON/файлах, без обучения/физики."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from planner.plugins.training.graph_transformer.workflow.project import (
    FORMAT,
    REQUIRED_ROLES,
    ROLES,
    project_schema,
    read_binding,
    read_project,
    validate_project,
)
from planner.storage.local_project_store import digest
from tests.fixtures.training_workflow import project_fixture as project_fixture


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
    from planner.domain.jobs.publications import KEY, validate_publications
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
    ('ModelArtifact', {'name': 'completed', 'artifact_role': ['model-weights']}),
    ('TrainingRun', {'name': 'completed', 'artifact_role': None}),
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
    from planner.plugins.training.graph_transformer.workflow import project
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


def test_training_project_schema_is_independent_of_cached_validator():
    schema = project_schema()
    schema.clear()
    assert project_schema()['type'] == 'object'
