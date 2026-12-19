"""Start with an empty branch and only the Python that runs independently of the editor."""

from pathlib import Path
import runpy

import pytest

from aps_app.projects.inputs.scenarios import SCENARIOS
from tests.app.server.test_project_http import clients as clients


@pytest.mark.parametrize('scenario', SCENARIOS)
def test_empty_branch_builds_edited_program_directly_from_python(clients, scenario, tmp_path):
    _, sessions = clients
    owner = sessions['owner']
    models = tmp_path / 'projects/model-inputs/models'
    models.parent.mkdir(parents=True, exist_ok=True)
    models.symlink_to(Path('build/aps/projects/model-inputs/models').resolve(), target_is_directory=True)
    created = owner.post('/api/v1/projects', json={'title': 'Author ' + scenario}).raise_for_status().json()
    base = '/api/v1/projects/' + created['project_id']
    start = {'revision': created['revision'], 'branch_id': 'work'}
    owner.post(base + '/branches', json=start).raise_for_status()
    branch = base + '/branches/work'
    assert set(owner.get(branch).json()['project']['items']) == {'metadata'}
    box = owner.post(base + '/workspaces', json={**start, 'graph_name': ''}).raise_for_status().json()
    url = base + '/workspaces/' + box['id']
    source = Path('tutorials/scenarios') / scenario
    files = {path.name: path.read_text() for path in source.glob('*.py')}
    # No installed tutorial has this name or this execution seed.
    path = tmp_path / 'main.py'
    name = 'locally-written-' + scenario
    text = files['main.py']
    name_start = text.index("@experiment('") + len("@experiment('")
    text = text[:name_start] + name + text[text.index("'", name_start):]
    files['main.py'] = text.replace('planner.simulate(check, seed=42)', 'planner.simulate(check, seed=791)')
    for filename, code in files.items():
        (tmp_path / filename).write_text(code)
    local = runpy.run_path(str(path))['make_project']().to_dict()
    saved = owner.post(url + '/files', json={'version': box['version'], 'changes': files},
                       headers={'Idempotency-Key': 'write'}).raise_for_status().json()
    values = {'base_revision': start['revision'], 'version': saved['version'], 'bindings': {}}
    validation = owner.post(url + '/validate', json=values)
    assert validation.is_success, validation.text
    graph = validation.json()['entity']
    assert graph['name'] == name and graph['steps']['execute']['attributes']['seed'] == 791
    applied = owner.post(url + '/apply', json={**values, 'graph_name': ''}, headers={'Idempotency-Key': 'apply'})
    assert applied.is_success and applied.json()['status'] == 'accepted', applied.text
    accepted = owner.get(branch).json()
    items = accepted['project']['items']
    assert accepted['active_workflow'] == name and items[name] == graph
    assert {key: value for key, value in items.items() if key not in ('metadata', name)} == local['items']
    published = owner.get(branch + '/workflow', params={'object_name': name}).raise_for_status().json()
    assert published['files'] == files


def test_science_tables_are_selected_without_opening_a_scenario(monkeypatch):
    from aps_app.projects.inputs import scenarios
    from planner.world_source import world_inputs_from_source
    world = Path('tutorials/scenarios/S03/world.py').read_text()
    tables = world_inputs_from_source(world)['input_files']
    monkeypatch.setattr(scenarios, 'load', lambda *args: pytest.fail('Loaded a built-in scenario'))
    requested = {**tables, '../some-user-file': tables['eop']}
    assert scenarios.installed_files(requested) == tables
