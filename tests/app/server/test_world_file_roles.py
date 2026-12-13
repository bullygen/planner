"""Choose one registered scientific table before ever opening the project's Python."""
from copy import deepcopy
from pathlib import Path
from runpy import run_path

import pytest

from aps_app.adapters.web.api import create_app
from aps_app.projects.code.physical_sources import rename_references
from aps_app.projects.inputs.uploads import InputUpload
from aps_app.workspaces.service import Workspaces


@pytest.mark.parametrize('scenario', ['S01', 'S03', 'S09'])
def test_change_one_registered_table_on_board(tmp_path, scenario):
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    projects = app.state.project_service
    packaged = tmp_path / 'projects/model-inputs/models'
    packaged.parent.mkdir(parents=True, exist_ok=True)
    packaged.symlink_to(Path('build/aps/projects/model-inputs/models').resolve(), target_is_directory=True)
    made = projects.create('owner', scenario=scenario)
    project, revision = made['project_id'], made['revision']
    inputs = projects.read(project, 'work', 'owner')['project']['items']
    world = inputs[made['world']]
    def choose(selection):
        return projects.preview_world(project, 'work', 'owner', revision=revision, entity=world, file_selection=selection)
    from unittest.mock import patch
    from planner import world_source
    from planner.domain import MissionProject
    expected = list(dict.fromkeys(row['input_ref'] for row in world['data']['model_bindings']))
    with patch.object(MissionProject, 'get_item', autospec=True, side_effect=MissionProject.get_item) as reads, \
            patch.object(world_source, 'file_roles', wraps=world_source.file_roles) as roles:
        listing = choose({})
    assert ([call.args[1] for call in reads.call_args_list], roles.call_count) == (expected, 1)
    rows = listing['roles']
    assert len(rows) == 5
    eop, = (r for r in rows if r['role'] == 'eop')
    assert 'C04' in eop['title']
    owner = eop['owner']
    def refs(w, models):
        if scenario == 'S09':
            return w['data']['joint_science']['config']['delay_model']['file_refs']
        for binding in w['data']['model_bindings']:
            scene = models.get(binding['input_ref'], {}).get('scenario', {})
            delay = scene.get('config', {}).get('science', {}).get('delay_model', {})
            if 'file_refs' in delay:
                return delay['file_refs']
        raise AssertionError('Отсутствует привязка модели РСДБ')
    original = deepcopy(refs(world, inputs))
    from planner.domain import ArtifactRef
    contents = projects.store.artifact_path(project, ArtifactRef.from_dict(original['eop'])).read_bytes() + b'\n'
    upload = InputUpload(projects, project, 'owner', None, len(contents), 'text/plain', 'evening/C04.cat')
    upload.begin()
    try:
        upload.write(contents)
        alternate = upload.finish()
    finally:
        upload.close()
    assert alternate != original['eop']
    assert 'evening/C04.cat' in choose({})['filenames']
    changed = choose({'owner':owner,'role':'eop','name':'evening/C04.cat'})
    assert refs(changed['world'], changed['models']) == {**original, 'eop':alternate}
    assert refs(world,inputs) == original
    selected = changed['world']
    for name, model in changed['models'].items():
        copy = name + '_board'
        saved = projects.configure(project,'work','owner',base_revision=revision,entity={**model,'name':copy},json_origin=name)
        revision = saved['revision']
        rename_references(selected['data'], {name:copy})
    selected['name'] += '_board'
    saved = projects.configure(project,'work','owner',base_revision=revision,entity=selected,json_origin=world['name'])
    source = projects.read_source(project,'work','owner',revision=saved['revision'],object_name=made['graph'])
    bindings = {**source['bindings'],'world':selected['name']}
    graph = inputs[made['graph']]
    accepted = projects.configure(project,'work','owner',base_revision=saved['revision'],entity=graph,
                                  bindings=bindings,source_origin=made['graph'])
    assert accepted['status'] == 'accepted', accepted
    ws = Workspaces(projects)
    box = ws.create(project,'work','owner',revision=accepted['revision'],graph_name=graph['name'])
    with_files = ws.read_file(project,'owner',box['id'],'world.py')['text']
    assert "world.input_file('evening/C04.cat')" in with_files
    assert with_files.count('world.input_file(')==5
    workspace = tmp_path / 'export'
    workspace.mkdir()
    files = projects.read_source(project, 'work', 'owner', object_name=graph['name'])['files']
    for path, content in files.items():
        target = workspace / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    restored = run_path(str(workspace / 'main.py'))['make_project']().to_dict()['items']
    assert refs(restored[selected['name']], restored) == {**original, 'eop': alternate}
    # Publishing a namesake never edits accepted inputs. Re-select it to change the model.
    if scenario == 'S09':
        upload = InputUpload(projects, project, 'owner', None, len(contents)+1, 'text/plain', 'evening/C04.cat',
                             replace_sha256=alternate['sha256'])
        upload.begin()
        try:
            upload.write(contents + b'\n')
            latest = upload.finish()
        finally:
            upload.close()
        frozen = projects.read(project, 'work', 'owner', revision=accepted['revision'])['project']['items']
        previous = frozen[selected['name']]
        assert refs(previous, frozen)['eop'] == alternate
        updated = projects.preview_world(project, 'work', 'owner', revision=accepted['revision'], entity=previous,
            file_selection={'owner':previous['name'], 'role':'eop', 'name':'evening/C04.cat'})
        assert refs(updated['world'], updated['models']) == {**original, 'eop': latest}
