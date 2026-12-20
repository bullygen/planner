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


def test_analysis_step_variant_and_external_samples(rig):
    import json
    from planner.domain import DataProduct, OptimizationResult, ScheduleCandidate
    from planner.domain.jobs.publications import record_publication, validate_publications
    from planner.presets.antenna import build_antenna_input
    from planner.workflow import FORMAT
    projects, _, project, _, _ = rig
    store = projects.store
    snapshot = store.open(project)
    intent = build_antenna_input(scan_count=1)
    ref = store.put_artifact(project, b'[{"time_s":7}]', role='ScheduleCandidate.state_trace')
    plan = ScheduleCandidate(name='picked', snapshot=intent.snapshot, goals=intent.goals, payload_refs={'state_trace':ref})
    point = dict(schedule=plan.name, objectives={'duration':20.}, objective_units={'duration':'s'})
    front = OptimizationResult(name='search', mode='pareto', results={'front':[dict(schedule='lost'), point]})
    output = DataProduct(name='series', format_id=FORMAT, data={'steps':{
        'fit':{'status':'COMPLETE', 'output':{'value':front.to_dict()}}, 'late':{'status':'RUNNING'},
        'sample': {'status':'COMPLETE', 'output':{'value':{'type':'SyntheticDataset'}}},
        'analysis': {'status':'COMPLETE', 'output':{'value':{'type':'ScienceEvaluation'}}}}})
    for item in (plan, output):
        snapshot.add_item(item)
        record_publication(snapshot, item)
    index = validate_publications(snapshot)
    from aps_app.scripts.results import choices, freeze_result
    args = snapshot, index, output, 'run_pipeline'
    options = list(choices(*args))
    assert [(row['step'],row['variant']) for row in options] == [
        ('fit', None), ('fit', '/front/1'), ('sample', None), ('analysis', None)]
    assert [row['description'] for row in options[2:]] == ['Синтетические измерения', 'Научная оценка L4']
    assert options[0]['description'] == 'Фронт Парето L1'
    assert '20' in options[1]['description'] and 's' in options[1]['description']
    with pytest.raises(PlannerError, match='CALENDAR_VARIANT_UNAVAILABLE'):
        freeze_result(store, *args, step='fit', variant='/front/0')
    saved, origin = freeze_result(store, *args, step='fit', variant='/front/1')
    assert origin['payloads'] == [ref.to_dict()]
    assert origin['schedule_sha256'] == index[plan.name]
    value = json.loads(store.read_artifact(project, saved))
    assert value['point'] == point and value['schedule']['name'] == plan.name
    with pytest.raises(PlannerError, match='RUN_STEP_UNAVAILABLE'):
        freeze_result(store, *args, step='late', variant=None)


def test_script_pins_named_inputs_before_submit_and_keeps_old_bytes(rig):
    from aps_app.projects.inputs.uploads import InputUpload
    from planner.domain import ArtifactRef
    service, workspaces, project, workspace, config = rig
    name = 'орбиты/source.bsp'

    def upload(data, previous=None):
        stream = InputUpload(service, project, 'owner', None, len(data), 'application/octet-stream',
                             name, replace_sha256=previous)
        try:
            stream.begin()
            stream.write(data)
            return stream.finish()
        finally:
            stream.close()

    data = b'DAF/SPK ' + bytes(range(256)) * 3000
    before = upload(data)
    args = dict(version=workspace['version'], base_revision=workspace['base_revision'], name='before',
                configuration=config | {'inputs': {name: name}}, request_key='first')
    first = workspaces.apply_script(project, 'owner', workspace['id'], **args)
    assert first['status'] == 'accepted', first
    after = upload(data + b'new', before['sha256'])
    assert workspaces.apply_script(project, 'owner', workspace['id'], **args) == first
    for expected in [before, after]:
        spec = {name: dict(filename=name, sha256=expected['sha256'])}
        save = dict(version=first['workspace_version'], base_revision=first['revision'], name='after',
                    configuration=config | {'inputs':spec}, request_key='second')
        if expected is before:
            with pytest.raises(PlannerError, match='REVISION_CONFLICT'):
                workspaces.apply_script(project, 'owner', workspace['id'], **save)
        else:
            assert workspaces.apply_script(project, 'owner', workspace['id'], **save)['status'] == 'accepted'
    items = service.read(project, 'work', 'owner')['project']['items']
    for key, expected in [('before', data), ('after', data + b'new')]:
        ref = ArtifactRef.from_dict(items[key]['data']['inputs'][name])
        assert service.store.read_artifact(project, ref) == expected


def test_local_input_is_private_revision_bound_and_never_accepts_raw_artifacts(rig):
    from aps_app.projects.inputs.uploads import InputUpload
    import base64

    service, workspaces, project, workspace, config = rig
    service.set_member(project, 'owner', 'other', role='editor')
    file = InputUpload(service, project, 'owner', None, 3, 'application/octet-stream', 'table.csv')
    try:
        file.begin()
        file.write(b'1,2')
        selected = dict(filename='table.csv', sha256=file.finish()['sha256'])
    finally:
        file.close()

    def read(source, user='owner'):
        return workspaces.local_inputs(project, user, workspace['id'], inputs={'raw': source}, results={})

    assert base64.b64decode(read(selected)['raw']['bytes']) == b'1,2'
    with pytest.raises(PlannerError, match='WORKSPACE_NOT_FOUND'):
        read(selected, 'other')
    with pytest.raises(PlannerError, match='SCRIPT_INPUT_FORBIDDEN'):
        read(config['inputs']['input'])
    with pytest.raises(PlannerError, match='REVISION_CONFLICT'):
        read(dict(selected, sha256='0'*64))
    assert workspaces.read(project, 'owner', workspace['id'])['version'] == workspace['version']
