"""Private file versions publish explicit Script DataProducts through existing MSB revisions."""

import pytest
from aps_app.projects.service import ProjectService
from aps_app.scripts.operation import application_plugin
from aps_app.workspaces.service import Workspaces

from planner.errors import PlannerError
from planner.storage.local_project_store import ProjectStore


@pytest.fixture
def rig(database, tmp_path):
    service = ProjectService(database, ProjectStore(tmp_path / 'data'), plugins=(application_plugin(),))
    created = service.create('owner')
    project = created['project_id']
    service.fork(project, created['revision'], 'work', 'owner')
    ref = service.store.put_artifact(project, b'{"value":7}', role='user-input')
    accepted = service.configure(project, 'work', 'owner', base_revision=created['revision'],
        entity={'type': 'DataProduct', 'name': 'input', 'format_id': 'fixture', 'artifacts': {'input': ref.to_dict()}})
    workspaces = Workspaces(service)
    workspace = workspaces.create(project, 'work', 'owner', revision=accepted['revision'], graph_name='')
    config = {'files': ['main.py'], 'entrypoint': 'main.py', 'argv': [], 'environment': {}, 'inputs': {'input': ref.to_dict()},
        'outputs': {'answer': {'path': 'answer.json', 'media_type': 'application/json', 'max_bytes': 1024,
            'json_schema': {'type': 'integer'}}}, 'seed': 1, 'network': 'none', 'disk_bytes': 8 * 1024**2, 'log_bytes': 1024}
    return service, workspaces, project, workspace, config


def test_empty_workspace_needs_no_fake_graph_and_script_apply_is_idempotent(rig):
    projects, workspaces, project, workspace, config = rig
    assert set(workspace['files']) == {'main.py'}
    saved = workspaces.save(project, 'owner', workspace['id'], version=1,
        changes={'main.py': '# preserved comment\nprint("ordinary Python")\n', 'private.txt': 'personal draft'}, request_key='edit')
    args = {'version': saved['version'], 'base_revision': workspace['base_revision'], 'name': 'program',
        'configuration': config, 'request_key': 'apply'}
    accepted = workspaces.apply_script(project, 'owner', workspace['id'], **args)
    assert accepted['status'] == 'accepted', accepted
    assert workspaces.apply_script(project, 'owner', workspace['id'], **args) == accepted
    current = projects.read(project, 'work', 'owner')
    program = current['project']['items']['program']
    assert program['type'] == 'DataProduct' and program['format_id'] == 'aps-script-1.0'
    assert program['provenance']['workspace']['code_commit'] == saved['code_commit']
    assert set(program['artifacts']) == {'code/main.py'}
    assert not any(item['type'] == 'PipelineDefinition' for item in current['project']['items'].values())
    assert workspaces.read(project, 'owner', workspace['id'])['graph_name'] == ''


def test_invalid_python_keeps_file_and_request_without_changing_branch(rig):
    projects, workspaces, project, workspace, config = rig
    workspaces.save(project, 'owner', workspace['id'], version=1, changes={'main.py': 'unfinished('}, request_key='edit')
    failed = workspaces.apply_script(project, 'owner', workspace['id'], version=2, base_revision=workspace['base_revision'],
        name='broken', configuration=config, request_key='invalid')
    assert failed['status'] == 'invalid' and failed['code'] == '1187_SCRIPT_SYNTAX'
    assert projects.read(project, 'work', 'owner')['revision'] == workspace['base_revision']
    assert workspaces.read_file(project, 'owner', workspace['id'], 'main.py')['text'] == 'unfinished('
    assert workspaces.draft(project, 'owner', workspace['id'], failed['request_id'])['payload']['configuration'] == config


def test_private_workspace_and_unpublished_artifact_cannot_be_borrowed(rig):
    projects, workspaces, project, workspace, config = rig
    projects.set_member(project, 'owner', 'other', role='editor')
    with pytest.raises(PlannerError, match='WORKSPACE_NOT_FOUND'):
        workspaces.apply_script(project, 'other', workspace['id'], version=1, base_revision=workspace['base_revision'],
            name='foreign', configuration=config, request_key='other')
    private = projects.store.put_artifact(project, b'not present in accepted revision')
    failed = workspaces.apply_script(project, 'owner', workspace['id'], version=1, base_revision=workspace['base_revision'],
        name='forbidden-input', configuration=config | {'inputs': {'private': private.to_dict()}}, request_key='bad-input')
    assert failed['code'] == '1176_SCRIPT_INPUT_FORBIDDEN'
    assert projects.read(project, 'work', 'owner')['revision'] == workspace['base_revision']
