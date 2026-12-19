"""The world board projects an unfinished layout without publishing or running it."""
import pytest
from aps_app.adapters.web.api import create_app
from fastapi.testclient import TestClient


def test_world_preview_and_python_edit(tmp_path):
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    with TestClient(app) as client:
        session = client.post('/api/session/register', json={'username':'author', 'password':'fixture-password-123'}).json()
        client.headers['x-csrf-token'] = session['csrf_token']
        created = client.post('/api/v1/projects', json={}).json()
        revision = created['revision']
        root = '/api/v1/projects/' + created['project_id']
        assert client.post(root+'/branches', json={'revision':revision, 'branch_id':'work'}).is_success
        url = root+'/branches/work'
        world = {'type':'DataProduct','name':'world','data':{'schema_version':'experiment-system-1.0','system_id':'антенна',
            'components':[], 'mounts':[], 'connections':[], 'observations':[], 'transfers':[]}}
        body = {'revision':revision, 'entity':world}
        preview = client.post(url+'/world-preview', json=body)
        assert preview.is_success, preview.text
        text = preview.json()['source_text'].replace('антенна','телескоп') + '\n# Комментарий физика\ndef my_analysis():\n    return 17\n'
        parsed = client.post(url+'/world-preview', json={**body, 'source_text':text})
        assert parsed.is_success and parsed.json()['world']['data']['system_id'] == 'телескоп'
        for links in (None, {}, [None], [{}], [{'input_ref':None}]):
            invalid = {**world, 'data': {**world['data'], 'model_bindings':links}}
            response = client.post(url+'/world-preview', json={**body, 'entity':invalid})
            assert response.status_code == 400 and response.json()['code'] == '0511_INPUT_INVALID'
        assert client.get(url).json()['revision'] == revision


def replay_revision(projects, project, revision):
    """The published journal must reconstruct the whole revision from its parent."""
    import json
    from planner import MissionPlanner
    from planner.domain import ArtifactRef

    with projects.database.transaction() as connection:
        row = projects._revision(connection, project, revision)
        parent = projects._revision(connection, project, row['parent_id'])
        original = projects._snapshot(project, parent)
        target = projects._snapshot(project, row)
    journal = json.loads(projects.store.read_artifact(project, ArtifactRef.from_dict(json.loads(row['journal_ref']))))
    with MissionPlanner(original, plugins=projects.plugins, artifact_store=projects.store) as planner:
        assert not planner.replay(journal).failed
    assert original.to_dict() == target.to_dict()


def test_workspace_has_executable_physics_and_applies_to_the_same_board(tmp_path, monkeypatch):
    import io
    import zipfile
    from aps_app.workspaces.service import Workspaces
    from aps_app.adapters.web.api import check_server_input_paths
    projects=create_app(tmp_path,allow_insecure_lan=True,allowed_hosts=['testserver']).state.project_service
    ws=Workspaces(projects)
    created=projects.create('owner',scenario='S02')
    project=created['project_id']; base=created['revision']; graph=created['graph']
    box=ws.create(project,'work','owner',revision=base,graph_name=graph)
    with zipfile.ZipFile(io.BytesIO(ws.export(project,'owner',box['id']))) as archive:
        assert all(path.endswith('.py') for path in archive.namelist()), archive.namelist()
        assert box['project_manifest'] == 'main.py'
        assert set(box['project_files']) == set(archive.namelist())
        assert 'world.py' in archive.namelist()
        physics=archive.read('world.py').decode()
        assert 'world.goal_series(' in physics and '1000.0 * u.Jy' in physics
        main=archive.read('main.py').decode()
        assert 'world.py' in main and 'def run_experiment(' in main
        assert 'PROJECT_CODE' not in main and '# aps:' not in main
        assert 'prepare_inputs.py' not in archive.namelist()
    change=physics.replace('1000.0 * u.Jy','1.8 * u.kJy').replace('4.0 * u.s','4100 * u.ms',1)+'\n# Laboratory measurement\n'
    saved=ws.save(project,'owner',box['id'],version=box['version'],changes={'world.py':change},request_key='edit-physics')
    checked=ws.validate(project,'owner',box['id'],version=saved['version'],base_revision=base,bindings={},source_guard=check_server_input_paths)
    assert checked['status']=='valid'
    assert checked['entity']['name']==graph
    args=dict(version=saved['version'],base_revision=base,graph_name=checked['entity']['name'],bindings=checked['bindings'],request_key='physical-publish',source_guard=check_server_input_paths)
    applied=ws.apply(project,'owner',box['id'],**args)
    assert applied['status']=='accepted',applied
    replay_revision(projects, project, applied['revision'])
    from runpy import run_path
    from zipfile import ZipFile
    export=tmp_path/'accepted-project'
    with ZipFile(io.BytesIO(ws.export(project,'owner',box['id']))) as archive:
        archive.extractall(export)
    standalone=run_path(str(export/'main.py'))['make_project']()
    import json, sys
    prepared=tmp_path/'prepared.json'; context=tmp_path/'script-context.json'
    context.write_text(json.dumps({'argv':['--prepare-inputs'],'outputs':{'project':str(prepared)}}))
    with monkeypatch.context() as environment:
        environment.setattr(sys,'argv',[str(export/'main.py'),'--prepare-inputs'])
        environment.setenv('APS_SCRIPT_CONTEXT',str(context))
        run_path(str(export/'main.py'),run_name='__main__')
    generated=json.loads(prepared.read_text())
    assert {item['name']:item for item in generated['entities']}=={item.name:item.to_dict() for item in standalone.get_items() if item.name!='metadata'}
    assert ws.apply(project,'owner',box['id'],**args)==applied
    branch=projects.read(project,'work','owner')
    current=branch['project']['items']
    assert branch['active_workflow']==graph
    assert [item['name'] for item in current.values() if item['type']=='PipelineDefinition']==[graph]
    assert projects.read_bindings(project,'work','owner',object_name=graph,revision=base)['bindings']=={'world':created['world']}
    bindings=projects.read_bindings(project,'work','owner',object_name=checked['entity']['name'])['bindings']
    world=current[bindings['world']]
    preview = projects.preview_world(project, 'work', 'owner', revision=branch['revision'], entity=world)
    assert 'world.model(' in preview['source_text'] and "'egm_path': 'EGM2008.dat'" in preview['source_text']
    assert preview['physical_inputs']['items'] == {}
    revised = preview['source_text'].replace('EGM2008.dat', 'EGM96.dat')
    parsed = projects.preview_world(project, 'work', 'owner', revision=branch['revision'], entity=world, source_text=revised)
    model, = parsed['models'].values()
    assert model['scenario']['config']['soap_payload']['filenames']['egm_path'] == 'EGM96.dat'
    assert standalone.get_item(world['name']).data==world['data']
    for binding in world['data']['model_bindings']:
        assert standalone.get_item(binding['input_ref']).to_dict()==current[binding['input_ref']]
    assert world['data']['observations'][0]['duration_s']==4.1
    assert current[created['world']]['data']['observations'][0]['duration_s']==4.0
    accepted_text=ws.read_file(project,'owner',box['id'],'world.py')['text']
    assert '# Laboratory measurement' in accepted_text and '1.8 * u.kJy' in accepted_text


    # Result links stay in the private editor. User-owned data is part of the export.
    index = '.aps-editor/inputs.json'
    links = json.dumps({'analysis.py': {'chosen': {'measurement': {'job_id': 'example'}}, 'bytes': 5}})
    extras = {'analysis.py': '# personal analysis', 'table.json': '[1, 2, 3]', index: links}
    saved = ws.save(project, 'owner', box['id'], version=applied['workspace_version'], changes=extras, request_key='notes')
    assert saved['status'] == 'saved'
    with zipfile.ZipFile(io.BytesIO(ws.export(project,'owner',box['id']))) as archive:
        assert 'analysis.py' in archive.namelist() and archive.read('table.json') == b'[1, 2, 3]'
        assert index not in archive.namelist()
    assert ws.read_file(project, 'owner', box['id'], index)['text'] == links


def test_python_declaration_does_not_consume_user_data_files(tmp_path):
    from aps_app.workspaces.service import Workspaces
    from aps_app.adapters.web.api import check_server_input_paths

    projects = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver']).state.project_service
    ws = Workspaces(projects)
    created = projects.create('owner', scenario='S02')
    project, base = created['project_id'], created['revision']
    box = ws.create(project, 'work', 'owner', revision=base, graph_name=created['graph'])
    extras = {'aps-project.json': '{"note": "unrelated data"}', 'world_inputs.json': '[42]'}
    saved = ws.save(project, 'owner', box['id'], version=box['version'], changes=extras, request_key='private-data')
    assert ws.read(project, 'owner', box['id'])['project_manifest'] == 'main.py'
    checked = ws.validate(project, 'owner', box['id'], version=saved['version'], base_revision=base,
                          bindings={}, source_guard=check_server_input_paths)
    assert checked['status'] == 'valid'
    for name, text in extras.items():
        assert ws.read_file(project, 'owner', box['id'], name)['text'] == text


def test_board_to_existing_ide_three_way_conflict(tmp_path):
    from copy import deepcopy
    from aps_app.workspaces.service import Workspaces
    projects=create_app(tmp_path,allow_insecure_lan=True,allowed_hosts=['testserver']).state.project_service
    ws=Workspaces(projects)
    created=projects.create('owner',scenario='S02')
    project=created['project_id']; base=created['revision']; graph=created['graph']
    box=ws.create(project,'work','owner',revision=base,graph_name=graph)
    text=ws.read_file(project,'owner',box['id'],'world.py')['text']
    saved=ws.save(project,'owner',box['id'],version=box['version'],changes={
        'world.py':text.replace('4.0 * u.s','5.0 * u.s',1)+'\n# private laboratory note\n'},request_key='my-exposure')
    items=projects.read(project,'work','owner')['project']['items']
    world=deepcopy(items[created['world']]);world['name']='board-world'
    world['data']['observations'][0]['duration_s']=6  # Whole seconds arrive from a browser as a JSON integer.
    accepted=projects.configure(project,'work','owner',base_revision=base,entity=world,json_origin=created['world'])
    assert accepted['status']=='accepted',accepted
    replay_revision(projects, project, accepted['revision'])
    saved_world=projects.read(project,'work','owner')['project']['items']['board-world']
    duration=saved_world['data']['observations'][0]['duration_s']
    assert type(duration) is float and duration==6.0
    changed_model=next(row['input_ref'] for row in saved_world['data']['model_bindings'] if row['object_id']=='instrument:radiometer')
    model=projects.read(project,'work','owner')['project']['items'][changed_model]
    assert model['goals']['items']['point-0']['duration_s']==6.0
    assert model['goals']['items']['point-1']['duration_s']==4.0
    pipeline=deepcopy(items[graph]);
    next_revision=projects.configure(project,'work','owner',base_revision=accepted['revision'],entity=pipeline,
        source_origin=graph,bindings={'world':world['name']})
    assert next_revision['status']=='accepted',next_revision
    compared=ws.merge_preview(project,'owner',box['id'],version=saved['version'],target_revision=next_revision['revision'],
                       target_graph=graph,request_key='compare-worlds')
    assert compared['status']=='conflicted' and compared['files']['world.py']['conflict'],compared
    diff=ws.merge_file(project,'owner',box['id'],compared['request_id'],'world.py')
    assert '6.0 * u.s' in diff['incoming'] and '5.0 * u.s' in diff['local'] and '4.0 * u.s' in diff['base']
    resolved=ws.merge_apply(project,'owner',box['id'],compared['request_id'],version=saved['version'],
                            resolutions={'world.py':diff['incoming']+'\n# private laboratory note\n'},request_key='resolve-world')
    assert resolved['status']=='merged',resolved


def test_paired_world_files_are_independent_and_submit_the_edited_inputs(tmp_path):
    from aps_app.adapters.web.api import check_server_input_paths
    from aps_app.workspaces.service import Workspaces
    app=create_app(tmp_path,allow_insecure_lan=True,allowed_hosts=['testserver'])
    projects=app.state.project_service
    ws=Workspaces(projects)
    from tests.app.fixtures.sunshade import paired_project
    created=paired_project(projects, 'owner')
    project=created['project_id']
    box=ws.create(project,'work','owner',revision=created['revision'],graph_name=created['graph'])
    assert {'world.py','reference_world.py'}<=box['files'].keys()
    source=ws.read_file(project,'owner',box['id'],'reference_world.py')['text']
    analysis=ws.read_file(project,'owner',box['id'],'main.py')['text']
    assert 'telescope.py' in box['files']
    common=ws.read_file(project,'owner',box['id'],'telescope.py')['text']
    assert 'world.goal_series(' in common and 'polygons' in common
    assert 'world.use(' in source and 'polygons' not in source
    from runpy import run_path
    from planner.domain.content import digest
    materials=tmp_path/'paired'
    materials.mkdir()
    original=projects.read(project,'work','owner')['project']['items']
    for path in box['files']:
        (materials/path).write_text(ws.read_file(project,'owner',box['id'],path)['text'])
    for filename in ('world.py','reference_world.py'):
        rig=run_path(str(materials/filename))['make_world']()
        assert digest(rig.build().to_dict())==digest(original[rig.name])
        for item in rig.project.get_items():
            assert digest(item.to_dict())==digest(original[item.name])
    import re
    selected=re.search(r'exposure=([\d.]+) \* u.s',source);assert selected
    delta=float(selected.group(1))+0.25
    edited=source[:selected.start()]+f'exposure={delta} * u.s'+source[selected.end():]
    change=ws.save(project,'owner',box['id'],version=box['version'],changes={'reference_world.py':edited, 'main.py':analysis+'\n# custom metric\n'},request_key='reference-exposure')
    checked=ws.validate(project,'owner',box['id'],version=change['version'],base_revision=created['revision'],bindings={},source_guard=check_server_input_paths)
    accepted=ws.apply(project,'owner',box['id'],version=change['version'],base_revision=created['revision'],
                       graph_name=checked['entity']['name'],bindings=checked['bindings'],request_key='save-reference',source_guard=check_server_input_paths)
    assert accepted['status']=='accepted',accepted
    links=projects.read_bindings(project,'work','owner',object_name=checked['entity']['name'])['bindings']
    updated=projects.read(project,'work','owner')['project']['items']
    assert ws.read_file(project,'owner',box['id'],'main.py')['text'].endswith('# custom metric\n')
    assert links['world']=='screen-trial' and links['reference']!='screen-reference'
    assert updated[links['reference']]['data']['observations'][0]['duration_s']==delta
    submit=projects.submit(project,'work','owner',revision=accepted['revision'],operation='run_pipeline',
        object_name=checked['entity']['name'],attributes={'bindings':links},request_key='run-reference')
    assert submit['job_id']


def test_new_board_program_loads_physics_from_one_authoritative_file(tmp_path):
    from planner.world_source import world_inputs_from_source, with_world_inputs
    from runpy import run_path
    from aps_app.projects.code.physical_sources import updates, verify_worlds
    from aps_app.projects.code.project_source import parse
    from planner.errors import PlannerError
    from planner.plugins.experiment.forms.workflow import processing_input_form

    projects = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver']).state.project_service
    scenario = projects.create('owner', scenario='S02')
    inputs = projects.read(scenario['project_id'], 'work', 'owner')['project']['items']
    world = inputs[scenario['world']]
    created = projects.create('owner')
    project, revision = created['project_id'], created['revision']
    projects.fork(project, revision, 'work', 'owner')
    models = list(dict.fromkeys(row['input_ref'] for row in world['data']['model_bindings']))
    settings = processing_input_form().draft
    settings['provenance']['input_form'] = 'analysis_workflow'
    settings['name'] = world['data']['workflow_ref'] = 'radio-processing'
    inputs[settings['name']] = settings
    for name in [*models, settings['name'], world['name']]:
        configured = projects.configure(project, 'work', 'owner', base_revision=revision, entity=inputs[name])
        assert configured['status'] == 'accepted', configured
        revision = configured['revision']
    graph = {'type':'PipelineDefinition', 'name':'my-observation', 'profile':{'type':'EngineProfile', 'name':'selected'}, 'steps':{
        'observe':{'operation':'prepare','obj':'@world','attributes':{},'after':[]}}}
    accepted = projects.configure(project, 'work', 'owner', base_revision=revision,
                                  entity=graph, bindings={'world':scenario['world']})
    assert accepted['status'] == 'accepted', accepted
    source = projects.read_source(project, 'work', 'owner', object_name=graph['name'])
    assert 'world.py' in source['files']
    assert '1000.0 * u.Jy' in source['files']['world.py']
    assert 'load_world_project' in source['files']['main.py']
    assert 'INPUT_VERSIONS' not in source['files']['main.py']
    for path, text in source['files'].items():
        (tmp_path / path).write_text(text)
    restored = run_path(str(tmp_path / 'main.py'))['make_project']()
    reference = restored.get_item(world['name']).data['workflow_ref']
    assert restored.get_item(reference).steps == settings['steps']
    assert source['bindings'] == {'world': world['name']}
    files, manifest = source['files'], source['manifest']
    verify_worlds(manifest, files, source['bindings'], restored)
    assert updates(parse(manifest, files), restored)[1] == {}
    assert all(name.endswith('.py') for name in files)
    altered = world_inputs_from_source(files['world.py'])
    altered['project_inputs'][reference]['steps']['analysis']['channels'][0]['channel_id'] = 'another'
    tampered = {**files, 'world.py': with_world_inputs(files['world.py'], altered)}
    with pytest.raises(PlannerError) as error:
        verify_worlds(manifest, tampered, source['bindings'], restored)
    assert error.value.code.endswith('_SOURCE_PREPARATION_STALE')
    with pytest.raises(PlannerError) as error:
        updates(parse(manifest, tampered), restored)
    assert error.value.code.endswith('_SOURCE_BINDINGS_MISMATCH')

    incomplete = world_inputs_from_source(files['world.py'])
    del incomplete['project_inputs']
    with pytest.raises(PlannerError) as error:
        updates(parse(manifest, {**files, 'world.py': with_world_inputs(files['world.py'], incomplete)}), restored)
    assert error.value.code.endswith('_SOURCE_BINDINGS_MISMATCH')

    without = files['world.py'].replace("    world.settings(workflow_ref='radio-processing')\n", '')
    changed, additions = updates(parse(manifest, {**files, 'world.py': without}), restored)
    assert 'workflow_ref' not in additions[changed.bindings['world']]['data']
    assert 'project_inputs' not in world_inputs_from_source(changed.files['world.py'])
    assert restored.get_item(world['name']).data['workflow_ref'] == reference
    original = projects.read_source(scenario['project_id'], 'work', 'owner', object_name=scenario['graph'], revision=scenario['revision'])
    assert '# Начальное состояние и связь с общим OFF задаются до расчёта.' in original['files']['world.py']
    assert 'две разгрузки' in original['files']['main.py']



@pytest.mark.parametrize('paired', [False, True])
def test_sunshade_scan_optimizes_the_same_edited_geometry(tmp_path, paired):
    from math import cos, radians, sin

    from aps_app.adapters.web.api import check_server_input_paths
    from aps_app.workspaces.service import Workspaces
    projects=create_app(tmp_path,allow_insecure_lan=True,allowed_hosts=['testserver']).state.project_service
    ws=Workspaces(projects)
    from tests.app.fixtures.sunshade import paired_project
    initial=paired_project(projects, 'owner') if paired else projects.create('owner', scenario='S08')
    project=initial['project_id']
    workspace=ws.create(project,'work','owner',revision=initial['revision'],graph_name=initial['graph'])
    text=ws.read_file(project,'owner',workspace['id'],'world.py')['text']
    original=projects.read(project,'work','owner')['project']['items']
    tilt=[-cos(radians(15)), 0., sin(radians(15))]
    if paired:
        reference=ws.read_file(project,'owner',workspace['id'],'reference_world.py')['text']
        before="panel_position_m=[-1.025, 4.0, 0.0]"
        normal="panel_normal=[-1.0, 0.0, 0.0]"
        assert text.count(before)==text.count(normal)==1
        edited=text.replace(before,'panel_position_m=[-1.025, 3.5, 0.0]').replace(normal,f'panel_normal={tilt}')
        shared=ws.read_file(project,'owner',workspace['id'],'telescope.py')['text']+'\n# Detector laboratory notebook\n'
        changes={'world.py':edited,'telescope.py':shared}
    else:
        assert set(workspace['project_files']) == {'world.py','main.py'}
        assert 'world.model(' in text and 'world.goal_series(' in text and 'world.use(' not in text
        before='[-1.025, 4.0, 0.0]'
        normal="'normal': [-1.0, 0.0, 0.0]"
        left, position, right = text.partition(before)
        assert position and before not in right
        split = left.rindex(normal)
        edited = left[:split] + left[split:].replace(normal, f"'normal': {tilt}") + '[-1.025, 3.5, 0.0]' + right
        from pathlib import Path
        analysis = Path('tutorials/scenarios/S08/variants.py').read_text() + '\n# My comparison metric\n'
        assert 'def compare(' in analysis and 'read_result(' in analysis and 'output_path(' in analysis
        changes={'world.py':edited+'\n# Detector laboratory notebook\n', 'variants.py':analysis}
    change=ws.save(project,'owner',workspace['id'],version=workspace['version'],
                   changes=changes,request_key='trial-panel')
    valid=ws.validate(project,'owner',workspace['id'],version=change['version'],base_revision=initial['revision'],bindings={},source_guard=check_server_input_paths)
    result=ws.apply(project,'owner',workspace['id'],version=change['version'],base_revision=initial['revision'],
                    graph_name=valid['entity']['name'],bindings=valid['bindings'],request_key='publish-panel',source_guard=check_server_input_paths)
    assert result['status']=='accepted',result
    objects=projects.read(project,'work','owner')['project']['items']
    trial=objects[valid['bindings']['world']]
    name=next(r['input_ref'] for r in trial['data']['model_bindings'] if r['object_id']=='spacecraft')
    assert name!='telescope-trial'
    variable,=trial['data']['optimization']['variables']
    assert variable['name']=='right_y_m'
    assert variable['targets']==[{'input_ref':name, 'path':[
        'scenario','config','soap_payload','geometry','polygons','parameters',1,'position',1]}]
    panel=objects[name]['scenario']['config']['soap_payload']['geometry']['polygons']['parameters'][1]
    assert panel['position']==[-1.025, 3.5, 0.]
    assert panel['normal']==pytest.approx(tilt)
    accepted=projects.read_source(project,'work','owner',object_name=valid['entity']['name'])
    assert objects['telescope-trial']==original['telescope-trial']
    if paired:
        assert valid['bindings']['reference']=='screen-reference'
        for unchanged in ('screen-reference', 'telescope-reference'):
            assert objects[unchanged]==original[unchanged]
        assert "model_name="+repr(name) in accepted['files']['world.py']
        assert accepted['files']['reference_world.py']==reference
        assert accepted['files']['telescope.py']==shared
    else:
        assert set(valid['bindings']) == {'world'}
        assert set(accepted['files']) == {'main.py', 'world.py'}
        assert 'name=' + repr(name) in accepted['files']['world.py']
        assert '# Detector laboratory notebook' in accepted['files']['world.py']
        assert ws.read_file(project, 'owner', workspace['id'], 'variants.py')['text'] == analysis
        submit=projects.submit(project,'work','owner',revision=result['revision'],operation='run_pipeline',
            object_name=valid['entity']['name'],attributes={'bindings':valid['bindings']},request_key='run-screen')
        assert submit['job_id']
    current=ws.read(project,'owner',workspace['id'])
    assert ws.validate(project,'owner',workspace['id'],version=current['version'],base_revision=result['revision'],
                       bindings={},source_guard=check_server_input_paths)['bindings']==valid['bindings']
    from copy import deepcopy
    from aps_app.projects.code.physical_sources import rename_references
    model=deepcopy(objects[name]);model['name']='laboratory-telescope'
    model['scenario']['config']['soap_payload']['geometry']['polygons']['parameters'][1]['position'][1]=3.25
    saved=projects.configure(project,'work','owner',base_revision=result['revision'],entity=model,json_origin=name)
    assert saved['status']=='accepted',saved
    next_world=deepcopy(trial);next_world['name']='laboratory-world'
    rename_references(next_world['data'],{name:model['name']})
    saved=projects.configure(project,'work','owner',base_revision=saved['revision'],entity=next_world,json_origin=trial['name'])
    assert saved['status']=='accepted',saved
    graph=valid['entity']
    saved=projects.configure(project,'work','owner',base_revision=saved['revision'],entity=graph,
        source_origin=valid['entity']['name'],bindings={**valid['bindings'],'world':next_world['name']})
    assert saved['status']=='accepted',saved
    projected=projects.read_source(project,'work','owner',object_name=graph['name'])
    assert '[-1.025, 3.25, 0.0]' in projected['files']['world.py']
    if paired:
        assert projected['files']['telescope.py']==shared
        assert 'world.use(' in projected['files']['world.py']
        assert f'panel_normal={tilt}' in projected['files']['world.py']
        assert projected['files']['reference_world.py']==accepted['files']['reference_world.py']
    else:
        assert set(projected['files']) == {'main.py', 'world.py'}
        assert f"'normal': {tilt}" in projected['files']['world.py']
        assert '# Detector laboratory notebook' in projected['files']['world.py']
    resized=deepcopy(model);resized['name']='wider-sections';resized['provenance']['screen']['width_m']=1.75
    saved=projects.configure(project,'work','owner',base_revision=saved['revision'],entity=resized,json_origin=model['name'])
    assert saved['status']=='accepted',saved
    final=projects.read(project,'work','owner')['project']['items'][resized['name']]
    resized_panel=final['scenario']['config']['soap_payload']['geometry']['polygons']['parameters'][1]
    assert resized_panel['area']==3.5
    assert resized_panel['normal']==pytest.approx(tilt)




def test_unlinked_observation_edits_leave_native_models_untouched():
    from copy import deepcopy
    from aps_app.projects.code.physical_sources import model_rows
    from aps_app.projects.inputs.scenarios import load
    from planner.world_source import edited_models

    _, snapshot, source = load('S04')
    items = snapshot['project']['items']
    world = items[source['bindings']['world']]
    changed = deepcopy(world)
    for row in changed['data']['observations']:
        row['duration_s'] += 1

    class Model(dict):
        def __deepcopy__(self, memo):
            pytest.fail(f"Unchanged model copied: {self['name']}")

    reads = []

    def fetch(name):
        reads.append(name)
        return Model(items[name])

    models = model_rows(world, fetch)
    assert reads == list(models) == ['transmitting-spacecraft', 'ground-network', 'second-spacecraft']
    assert edited_models(world, changed, models.__getitem__) == {}


@pytest.mark.parametrize('scenario', [f'S0{index}' for index in range(1,10)])
def test_project_world_files_contain_native_goals_and_rebuild_inputs(scenario, tmp_path):
    import gzip
    import json
    from runpy import run_path
    from planner.world_source import render_world, read_world_source
    from pathlib import Path
    snapshot=json.loads(gzip.decompress((Path('tests/app/fixtures/benchmarks')/(scenario+'.json.gz')).read_bytes()))
    items=snapshot['project']['items']
    for world in (obj for obj in items.values() if obj.get('format_id')=='experiment-system-1.0'):
        models={row['input_ref']:items[row['input_ref']] for row in world['data']['model_bindings']}
        package=render_world(world,models,explicit_models=True)
        code=package['source_text']
        assert 'world.model(' in code and 'from planner import World' in code and 'World.draft(' in code
        assert 'data_schema' not in package['physical_inputs']['world_metadata']
        if scenario in ('S01','S02','S03','S06','S07','S08'):
            assert 'world.goal_series(' in code and 'world.observe_goals(' in code
        if scenario in ('S01','S03','S06','S07','S09'):
            import ast
            files = [value for node in ast.walk(ast.parse(code)) if isinstance(node, ast.Dict)
                     for key, value in zip(node.keys, node.values)
                     if isinstance(key, ast.Constant) and key.value == 'file_refs']
            roles, = files
            assert {key.value for key in roles.keys} == snapshot['files'].keys()
            assert len({key.lineno for key in roles.keys}) == len(roles.keys)
            for key, value in zip(roles.keys, roles.values):
                assert value.end_lineno == key.lineno, f'{key.value}: {value.end_lineno-key.lineno+1} lines'
                assert ast.unparse(value) == f'world.input_file({key.value!r})'
            assert package['physical_inputs']['input_files'] == snapshot['files']
        if scenario=='S01':
            assert 'world.sequence(' in code
        if scenario=='S08':
            assert "'width_m': 1.6" in code and "'height_m': 2.0" in code
            native_name=next(iter(models))
            corrected=read_world_source(code.replace("'width_m': 1.6","'width_m': 1.75",1),world,models)
            instrument=corrected['models'][native_name]
            screens=instrument['scenario']['config']['soap_payload']['geometry']['polygons']['parameters']
            assert screens[0]['area']==screens[1]['area']==3.5
            assert instrument['provenance']['screen']['width_m']==1.75
            assert instrument['provenance']['screen']['mass_model'] in code
            assert instrument['provenance']['screen']['shadow_model'] in code

        assert 'world.saved(' not in code
        assert package['physical_inputs']['items']=={}
        assert 'payload_refs={}' not in code and 'initial_schedule=None' not in code
        assert "type='ExperimentIntent'" not in code and 'goals={' not in code
        assert "type='ObservationGoal'" not in code and 'kind=' in code
        if scenario in ('S04','S09'):
            assert 'world.observe_series(' in code
        if world['data'].get('optimization'):
            assert 'optimization={\n' in code
        if scenario=='S04':
            # Both spacecraft use the same receiver calibration and solar source sample table.
            assert code.count("'source_model': {") <= 1
            assert code.count("'signal_segments': [") == 1
        for model in models.values():
            for goal in model['goals']['items'].values():
                assert repr(goal['name']) in code
        (tmp_path/'world.py').write_text(code)
        live=run_path(str(tmp_path/'world.py'))['make_world']()
        assert live.build().data==world['data']
        from planner.domain.content import digest
        assert digest(live.build().to_dict())==digest(world)
        assert digest({k:live.project.get_item(k).to_dict() for k in models})==digest(models)
        assert read_world_source(code,world,models)['models']=={}
        if scenario in ('S04','S05','S09'):
            for setting in ('forces', 'simulation', 'transition'):
                assert code.count(f"    {setting} = {{") == 1
                assert code.count(f"'{setting}': {setting},") == 2
            link = "'filenames': filenames"
            assert code.count('    filenames = {') == 1 and code.count(link) == 2
            assert code.split('    filenames = {')[1].split('}', 1)[0].count("_path': ") == 6
            first, _, tail = code.rpartition(link)
            edited = first + "'filenames': {**filenames, 'eop_path': 'local.txt'}" + tail
            updates = read_world_source(edited, world, models)['models']
            name, = updates
            assert updates[name]['scenario']['config']['soap_payload']['filenames']['eop_path'] == 'local.txt'
            (tmp_path/'world.py').write_text(edited)
            revised = run_path(str(tmp_path/'world.py'))['make_world']().project
            assert {k: revised.get_item(k).to_dict() for k in models} == models | updates
            repeated = render_world(world, models | updates, explicit_models=True)['source_text']
            assert repeated.count("'eop_path': 'local.txt'") == repeated.count("'eop_path': 'eop.txt'") == 1
        if scenario in ('S03','S05','S06','S07'):
            assert code.count("'exclusive_resources': ['front-end']") == 1
            assert code.count("'observation_contract': observation_contract,") == 3
        if scenario in ('S02','S04'):
            assert 'world.calibration(' in code
            assert "status='not_calibrated'" in code
            builder, embedded = code.split('def world_inputs():')
            for field in ('calibration_defaults', 'confirmation_ref', 'retrieval_date'):
                assert field not in builder
            assert 'confirmation_ref' in embedded and 'retrieval_date' in embedded
        if scenario=='S02':
            assert 'model_name=' not in code
            assert 'world.precedence(' in code and '* 7' in code
            original = models['spacecraft-demo']['scenario']['config']
            capacities = original['resources']['storage']['capacity_bytes']
            distinct = list(capacities)
            distinct[2] *= 0.8
            modified = code.replace(f'[{capacities[0]!r}] * 7',repr(distinct),1)
            modified = modified.replace('maximum_gap=0.0 * u.s','maximum_gap=1.5 * u.s',1)
            custom = read_world_source(modified,world,models)
            config = custom['models']['spacecraft-demo']['scenario']['config']
            assert config['resources']['storage']['capacity_bytes']==distinct
            assert config['constraints'][0]['expression']['max_gap_s']==1.5
            assert config['constraints'][1:]==original['constraints'][1:]
            assert 'world.goal_series(' in code and 'pointing_tolerance_rad' in code
            assert 'world.place(' in code and 'world.bind(' not in code and 'world.mount(' not in code
            assert 'world.channel_response(' in code and 'world.frequency_edges(' in code
            text=code.replace('1000.0 * u.Jy','1.8 * u.kJy').replace('4.0 * u.s','4100 * u.ms',1)
            text=text.replace('pointing_tolerance_rad\': 0.0001', 'pointing_tolerance_rad\': 0.0002')
            parsed=read_world_source(text,world,models)
            changed=parsed['models']['spacecraft-demo']
            assert next(iter(changed['goals']['items'].values()))['parameters']['pointing_tolerance_rad']==0.0002

            # Equal measurements remain independently editable even for three records.
            panels = original['soap_payload']['geometry']['solar_panels']
            panels['parameters'].append(dict(panels['parameters'][0], position=[0., 1., 0.]))
            panels['count'] = 3
            original['sources'].append(dict(original['sources'][0], source_id='third'))
            expanded = render_world(world, models, explicit_models=True)
            edited = expanded['source_text']
            for key, rows, value in (('normal', panels['parameters'], [0., 1., 0.]),
                                     ('dec_rad', original['sources'], 0.1)):
                entry = f"{key!r}: {rows[1][key]!r}"
                prefix, second, third = edited.rsplit(entry, 2)
                edited = prefix + f"{key!r}: {value!r}" + second + entry + third
                rows[1][key] = value
            (tmp_path/'world.py').write_text(edited)
            live = run_path(str(tmp_path/'world.py'))['make_world']()
            assert live.project.get_item('spacecraft-demo').to_dict() == models['spacecraft-demo']


def test_private_outline_roundtrip_before_required_fields(tmp_path):
    """The same physical and computation nodes can be completed in the mounted IDE working tree."""
    from aps_app.workspaces.editing.sketch import files_for_sketch, read_files
    from aps_app.workspaces.service import Workspaces
    projects=create_app(tmp_path,allow_insecure_lan=True,allowed_hosts=['testserver']).state.project_service
    ws=Workspaces(projects)
    created=projects.create('owner',title='Blank notebook')
    project=created['project_id']
    fork=projects.fork(project,created['revision'],'my-case','owner')
    branch=fork['branch_id']; revision=fork['revision']
    box=ws.create(project,branch,'owner',revision=revision,graph_name='')
    base=ws.read_file(project,'owner',box['id'],'main.py')['text']
    world={'type':'DataProduct','name':'my-world','format_id':'experiment-system-1.0','data':{
        'system_id':'observatory','components':[{'id':'station','title':'Ground','kind':'ground_antenna','roles':['carrier']},
        {'id':'detector','title':'Receiver','kind':'instrument','roles':['instrument']}],
        'connections':[],'model_bindings':[],'mounts':[{'instrument_id':'detector','carrier_id':'station'}]}}
    graph={'type':'PipelineDefinition','name':'my-graph','profile':{'type':'EngineProfile','name':'selected'},'steps':{
        'intent':{'operation':'prepare','obj':'@world','attributes':{},'after':[]},'schedule':{'operation':'schedule','obj':'@intent','attributes':{},'after':['intent']}}}
    arguments=dict(version=box['version'],revision=revision,world=world,graph=graph,bindings={'world':''},positions={},world_positions={})
    saved=ws.save_sketch(project,'owner',box['id'],request_key='outline',**arguments)
    assert saved['status']=='saved'
    file=ws.read_file(project,'owner',box['id'],'sketch/world.py')['text']
    assert 'world.mount(' in file and "carrier_id='station'" in file
    code=ws.read_file(project,'owner',box['id'],'sketch/main.py')['text']
    assert 'planner.prepare(world)' in code and 'planner.schedule(intent)' in code
    assert 'PROJECT_CODE' not in code and '# aps:' not in code
    updated=file.replace('    return world','    world.settings(horizon_s=7200.0)\n    return world')
    edit=ws.save(project,'owner',box['id'],version=saved['version'],request_key='physical-duration',changes={'sketch/world.py':updated})
    assert edit['status']=='saved'
    current=ws.read_sketch(project,'owner',box['id'])
    assert current['world']['data']['horizon_s']==7200.0
    assert current['world']['data']['mounts']==world['data']['mounts']
    assert current['graph']['steps']['schedule']['obj']=='@intent' and current['bindings']=={'world':''}
    assert set(projects.read(project,branch,'owner')['project']['items'])=={'metadata'}
    assert ws.read_file(project,'owner',box['id'],'main.py')['text']==base
    assert ws.save_sketch(project,'owner',box['id'],request_key='late-tab',**arguments)['status']=='conflict'
    notes=ws.save(project,'owner',box['id'],version=edit['version'],request_key='notes',changes={
        'sketch/world.py':'# local optical bench\n'+updated,'sketch/main.py':'# radio observing sequence\n'+code})
    assert notes['status']=='saved'
    link = {'input_ref':'unpublished', 'component_id':'station', 'object_id':'station:Ground'}
    current['world']['data']['model_bindings'] = [link]
    another=ws.save_sketch(project,'owner',box['id'],request_key='update-my-drawing',
        **{**arguments,'version':notes['version'],'world':current['world']})
    assert another['status']=='saved'
    assert ws.read_sketch(project,'owner',box['id'])['world']['data']['model_bindings'] == [link]
    assert '# local optical bench' in ws.read_file(project,'owner',box['id'],'sketch/world.py')['text']
    assert '# radio observing sequence' in ws.read_file(project,'owner',box['id'],'sketch/main.py')['text']
    assert ws.save_sketch(project,'owner',box['id'],request_key='update-my-drawing',
        **{**arguments,'version':notes['version'],'world':current['world']})==another

    # The program can still use a published world while a different one is being drawn.
    accepted = {**world, 'name':'published', 'data':{**world['data'], 'system_id':'array'}}
    get = {'published': accepted}.get
    sketch = files_for_sketch(current['world'], graph, {'world':'published'}, {}, {}, revision, get)
    files = {path.removeprefix('sketch/'): text for path, text in sketch.items()}
    from aps_app.projects.code.embedded import declaration
    from planner.world_source import world_inputs_from_source
    assert all(path.endswith('.py') for path in files)
    stem = declaration(files['main.py'])[3]['physical_worlds']['world']
    assert "system_id='array'" in files[stem + '.py']
    assert world_inputs_from_source(files[stem + '.py'])['world_name'] == 'published'
    assert read_files(files, get)['world'] == current['world']




def test_standalone_program_rebinds_auxiliary_inputs_without_script_settings(tmp_path):
    from copy import deepcopy
    from runpy import run_path
    from planner.domain.content import digest
    projects=create_app(tmp_path,allow_insecure_lan=True,allowed_hosts=['testserver']).state.project_service
    from pathlib import Path
    models=tmp_path/'projects/model-inputs/models'
    models.parent.mkdir(parents=True,exist_ok=True)
    models.symlink_to(Path('build/aps/projects/model-inputs/models').resolve(),target_is_directory=True)
    original=projects.create('owner',scenario='S07'); project=original['project_id'];branch='work'
    items=projects.read(project,branch,'owner')['project']['items']
    links=projects.read_bindings(project,branch,'owner',object_name=original['graph'])['bindings']
    port=next(k for k,v in links.items() if v=='training-trajectories')
    training=deepcopy(items[links[port]])
    training['name']='my-training-observations'
    saved=projects.configure(project,branch,'owner',base_revision=original['revision'],entity=training,json_origin=links[port])
    assert saved['status']=='accepted',saved
    graph=items[original['graph']]
    links[port]=training['name']
    accepted=projects.configure(project,branch,'owner',base_revision=saved['revision'],entity=graph,source_origin=original['graph'],bindings=links)
    assert accepted['status']=='accepted',accepted
    source=projects.read_source(project,branch,'owner',object_name=graph['name'])
    assert 'INPUT_VERSIONS' not in source['files']['main.py']
    # Export the whole project as the IDE does.
    import io
    import zipfile
    from aps_app.workspaces.service import Workspaces
    workspaces = Workspaces(projects)
    workspace = workspaces.create(project, branch, 'owner', revision=accepted['revision'], graph_name=graph['name'])
    exported = tmp_path / 'rebound'
    with zipfile.ZipFile(io.BytesIO(workspaces.export(project, 'owner', workspace['id']))) as archive:
        assert set(archive.namelist()) == set(source['files'])
        assert all(path.endswith('.py') for path in archive.namelist())
        for path, text in source['files'].items():
            assert archive.read(path).decode() == text
        archive.extractall(exported)
    restored = run_path(str(exported / 'main.py'))['make_project']()
    actual=projects.read(project,branch,'owner')['project']['items'][training['name']]
    assert digest(restored.get_item(training['name']).to_dict())==digest(actual)


def test_shared_telescope_keeps_renamed_model_in_its_variant():
    from aps_app.projects.code.physical_sources import rename_inputs
    source="world.use('telescope.py', model_name='first', panel_position_m=[1, 3.5, 0])  # laboratory\n"
    assert rename_inputs(source,'world','world_copy',{'first':'second'})==source.replace("'first'","'second'")


def test_registered_eop_replaced_in_git_world_and_observing_geometry(tmp_path, database, monkeypatch, record_testsuite_property):
    import io
    import zipfile
    from copy import deepcopy
    from pathlib import Path
    from runpy import run_path
    from astropy.time import Time
    from aps_app.adapters.web.api import check_server_input_paths
    from aps_app.projects.inputs.uploads import InputUpload, download
    from aps_app.workspaces.service import Workspaces
    from planner.plugins.science.astrometry.ariadna_inputs import input_paths
    from planner.presets.geodesy import c04_orientation

    monkeypatch.setenv('APS_DATABASE_URL', database.engine.url.render_as_string(hide_password=False))
    projects = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver']).state.project_service
    assert projects.database.engine.url == database.engine.url
    record_testsuite_property('metadata_database', projects.database.engine.dialect.name)
    models = tmp_path / 'projects/model-inputs/models'
    models.parent.mkdir(parents=True, exist_ok=True)
    models.symlink_to(Path('build/aps/projects/model-inputs/models').resolve(), target_is_directory=True)
    starting = projects.create('owner', scenario='S01')
    project, revision = starting['project_id'], starting['revision']
    ws = Workspaces(projects)
    box = ws.create(project, 'work', 'owner', revision=revision, graph_name=starting['graph'])
    code = ws.read_file(project, 'owner', box['id'], 'world.py')['text']
    assert "'eop': world.input_file('eop')" in code
    original = projects.read(project, 'work', 'owner')['project']['items']['svlbi-demo']['scenario']
    epoch = original['epoch_utc']
    delay = original['config']['science']['delay_model']
    files = input_paths(delay, store=projects.store, project_id=project)
    reference, _ = c04_orientation(epoch, files['eop'], file_refs=delay['file_refs'])
    day = int(Time(epoch, scale='utc').mjd)
    rows = files['eop'].read_text().splitlines(keepends=True)
    for index, row in enumerate(rows):
        fields = row.split()
        if len(fields) > 6 and fields[3] in {str(day), str(day+1)}:
            rows[index] = row.replace(fields[6], f'{float(fields[6])+0.015:.7f}', 1)
    contents = ''.join(rows).encode()
    assert contents != files['eop'].read_bytes()
    def register(name, data, *, replace_sha256=None):
        upload = InputUpload(projects, project, 'owner', None, len(data), 'text/plain', name,
                             replace_sha256=replace_sha256)
        upload.begin()
        try:
            upload.write(data)
            return upload.finish()
        finally:
            upload.close()
    morning = register('morning/C04.cat', files['eop'].read_bytes() + b'\n')
    alternate = register('evening/C04.cat', contents)
    assert morning != alternate and register('evening/C04.cat', contents) == alternate
    source = code.replace("world.input_file('eop')", "world.input_file('evening/C04.cat')") + '\n# Local C04 measurement\n'
    saved = ws.save(project, 'owner', box['id'], version=box['version'], changes={'world.py':source}, request_key='c04')
    base_world = projects.read(project, 'work', 'owner')['project']['items'][starting['world']]
    preview = projects.preview_world(project, 'work', 'owner', revision=revision, entity=base_world, source_text=source)
    preview_delay = preview['models']['svlbi-demo']['scenario']['config']['science']['delay_model']
    assert preview_delay['file_refs'] == {**delay['file_refs'], 'eop':alternate}
    options = dict(version=saved['version'], base_revision=revision, bindings={}, source_guard=check_server_input_paths)
    valid = ws.validate(project, 'owner', box['id'], **options)
    assert valid['status'] == 'valid', valid
    accepted = ws.apply(project, 'owner', box['id'], **{**options,'bindings':valid['bindings']},
                        graph_name=valid['entity']['name'], request_key='accept-c04')
    assert accepted['status'] == 'accepted', accepted
    exported = tmp_path / 'git-project'
    with zipfile.ZipFile(io.BytesIO(ws.export(project, 'owner', box['id']))) as archive:
        archive.extractall(exported)
    standalone = run_path(str(exported/'main.py'))['make_project']()
    items = projects.read(project, 'work', 'owner')['project']['items']
    world = standalone.get_item(valid['bindings']['world'])
    model_name = world.data['model_bindings'][0]['input_ref']
    config = standalone.get_item(model_name).to_dict()['scenario']['config']['science']['delay_model']
    expected = deepcopy(delay)
    expected['file_refs']['eop'] = alternate
    assert config == items[model_name]['scenario']['config']['science']['delay_model'] == expected
    selected = input_paths(config, store=projects.store, project_id=project)
    assert selected['eop'].read_bytes() == contents
    measured, _ = c04_orientation(epoch, selected['eop'], file_refs=config['file_refs'])
    record_testsuite_property('epoch_utc', epoch)
    record_testsuite_property('original_dut1_s', reference['dut1_s'])
    record_testsuite_property('selected_dut1_s', measured['dut1_s'])
    assert measured['dut1_s'] == pytest.approx(reference['dut1_s'] + 0.015)
    assert measured['xp_rad'] == reference['xp_rad'] and measured['yp_rad'] == reference['yp_rad']
    assert '# Local C04 measurement' in (exported/'world.py').read_text()
    # A subsequent board edit keeps both the chosen file and the independently registered table.
    edited_world = deepcopy(items[world.name])
    edited_world['name'] = 'updated-observatory'
    edited_world['data']['system_id'] = 'Observatory with measured C04'
    changed = projects.configure(project, 'work', 'owner', base_revision=accepted['revision'],
                                 entity=edited_world, json_origin=world.name)
    assert changed['status'] == 'accepted', changed
    graph = valid['entity']
    changed = projects.configure(project, 'work', 'owner', base_revision=changed['revision'], entity=graph,
                                 source_origin=valid['entity']['name'], bindings={**valid['bindings'], 'world':edited_world['name']})
    assert changed['status'] == 'accepted', changed
    board = projects.read_source(project, 'work', 'owner', object_name=graph['name'])['files']
    assert "world.input_file('evening/C04.cat')" in board['world.py'] and '# Local C04 measurement' in board['world.py']
    from planner.world_source import world_inputs_from_source
    physical = world_inputs_from_source(board['world.py'])
    assert {**physical['registered_files'], **physical['input_files']}['morning/C04.cat'] == morning
    projects.set_visibility(project, 'owner', revision=changed['revision'], version=0)
    fork = projects.copy_project(project, 'colleague', revision=changed['revision'], title='Copied C04 observation', request_key='copy-c04')
    copied = fork['project_id']
    published = projects.read_source(copied, 'main', 'colleague', object_name=graph['name'])['files']
    assert 'morning/C04.cat' not in published['world.py']
    assert "world.input_file('evening/C04.cat')" in published['world.py']
    copied_box = ws.create(copied, 'main', 'colleague', revision=fork['revision'], graph_name=graph['name'])
    copied_side = world_inputs_from_source(ws.read_file(copied, 'colleague', copied_box['id'], 'world.py')['text'])
    assert copied_side['input_files']['evening/C04.cat'] == alternate
    assert 'morning/C04.cat' not in copied_side.get('registered_files', {})
    assert not (projects.store.project_path(copied) / morning['relative_path']).exists()
    assert download(projects, copied, 'colleague', alternate['sha256'])[0].read_bytes() == contents

    # Replace the owner's table under the same name, restoring the original DUT1.
    replacement = register('evening/C04.cat', files['eop'].read_bytes() + b'\n\n', replace_sha256=alternate['sha256'])
    owner_path, name = download(projects, project, 'owner', replacement['sha256'])
    assert name == 'evening/C04.cat' and replacement != alternate
    assert c04_orientation(epoch, owner_path)[0] == reference

    branch = projects.read(copied, 'main', 'colleague')
    links = projects.read_bindings(copied, 'main', 'colleague', object_name=branch['active_workflow'])['bindings']
    copied_items = branch['project']['items']
    model = copied_items[links['world']]['data']['model_bindings'][0]['input_ref']
    scenario = copied_items[model]['scenario']
    copied_delay = scenario['config']['science']['delay_model']
    assert copied_delay == expected and scenario['epoch_utc'] == epoch
    copied_path = input_paths(copied_delay, store=projects.store, project_id=copied)['eop']
    assert download(projects, copied, 'colleague', alternate['sha256']) == (copied_path, 'evening/C04.cat')
    assert copied_path.read_bytes() == contents
    orientation, _ = c04_orientation(scenario['epoch_utc'], copied_path, file_refs=copied_delay['file_refs'])
    assert orientation == measured
    record_testsuite_property('copied_dut1_s', orientation['dut1_s'])


def test_copy_spacecraft_keeps_array_names_in_world_python_and_rebinds_optimization_targets():
    from copy import deepcopy
    from aps_app.projects.code.physical_sources import rename_inputs, rename_references
    from aps_app.projects.inputs.scenarios import load
    from planner.world_source import render_world, read_world_source

    _, snapshot, source = load('S09')
    items = snapshot['project']['items']
    original = items[source['bindings']['world']]
    world = deepcopy(original)
    data = world['data']
    participants = data['joint_science']['config']['participants']
    # Previous worlds used the spacecraft input name itself as the station key.
    name = 'second-spacecraft'
    participants[name].pop('input_ref', None)
    models = {r['input_ref']: items[r['input_ref']] for r in data['model_bindings']}
    package = render_world(world, models, explicit_models=True)
    comment = '# Keep the station identity second-spacecraft'
    text = package['source_text'] + '\n' + comment + '\n'
    copy_name = name + '_copy'
    aliases = {name: copy_name}
    rename_references(data, aliases)
    assert participants[name]['input_ref'] == copy_name
    assert {t['input_ref'] for t in data['optimization']['variables'][0]['targets']} == {
        copy_name, 'transmitting-spacecraft'}
    updated = rename_inputs(text, world['name'], world['name'], aliases)
    assert comment in updated
    models[copy_name] = {**models.pop(name), 'name': copy_name}
    from planner.world_source import with_world_inputs, world_inputs_from_source
    inputs = world_inputs_from_source(updated)
    if name in inputs.get('model_headers', {}):
        inputs['model_headers'][copy_name] = inputs['model_headers'].pop(name)
        updated = with_world_inputs(updated, inputs)
    parsed = read_world_source(updated, world, models)
    assert parsed['world'] == world and parsed['models'] == {}
    assert participants.keys() == original['data']['joint_science']['config']['participants'].keys()
