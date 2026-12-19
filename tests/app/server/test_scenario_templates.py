"""Saved scenarios are editable private revisions with the actual tutorial graph and inputs."""
from pathlib import Path

import pytest

from aps_app.projects.inputs.scenarios import SCENARIOS, VARIANTS, variant
from tests.app.server.test_project_http import clients as clients


def test_template_catalogue_and_private_editable_project(clients):
    app, sessions = clients
    owner = sessions['owner']
    catalogue = owner.get('/api/v1/scenarios')
    catalogue.raise_for_status()
    assert [row['id'] for row in catalogue.json()] == [f'S{i:02}' for i in range(1, 10)]
    assert len({filename for _, filename in SCENARIOS.values()}) == 9
    first = owner.post('/api/v1/projects', json={'scenario': 'S02'})
    first.raise_for_status()
    created = first.json()
    assert created['branch_id'] == 'work'
    project = '/api/v1/projects/' + created['project_id']
    work = project + '/branches/' + created['branch_id']
    branch = owner.get(work).json()
    assert not branch['protected'] and 'edit' in branch['access']['capabilities']
    items = branch['project']['items']
    assert items[created['world']]['data']['components']
    graph = items[created['graph']]
    assert graph['type'] == 'PipelineDefinition' and len(graph['steps']) > 4
    source = owner.get(work + '/workflow', params={'object_name':created['graph']}).json()
    assert source['source_path'] == 'main.py' and 'def make_project(' in source['source_text']
    assert source['bindings']['world'] == created['world']
    preview = owner.post(work + '/world-preview', json={'revision':created['revision'], 'entity':items[created['world']]}).raise_for_status().json()
    assert 'needs_inputs' not in preview and 'world_inputs()' in preview['source_text']
    assert all(value in items for value in source['bindings'].values())
    assert sessions['stranger'].get(work).status_code == 404
    assert owner.post('/api/v1/projects', json={'scenario':'S10'}).status_code == 400
    assert len(owner.get('/api/v1/projects').json()) == 1
    assert_prepared_job(owner, created, work, source)


def test_all_nine_inputs_match_the_accepted_python_graph():
    from aps_app.projects.inputs.scenarios import catalogue, load
    from planner.domain import DataProduct, ExperimentIntent, MissionProject
    from planner.domain.jobs import artifact_references

    for scenario in catalogue():
        _, snapshot, source = load(scenario['id'])
        items = MissionProject.from_dict(snapshot['project'])
        assert source['entity']['steps']
        assert all(items.get_item(name) is not None for name in source['bindings'].values())
        world = items.get_item(source['bindings']['world'])
        assert world.format_id == 'experiment-system-1.0' and world.data['components'] and world.data['model_bindings']
        assert all(items.get_item(entry['input_ref']) is not None for entry in world.data['model_bindings'])
        for item in items.get_items():
            if isinstance(item, ExperimentIntent):
                assert item.initial_schedule is None
                assert all(not goal.windows for goal in item.goals.get_items()), (scenario['id'], item.name)
            if isinstance(item, DataProduct) and item.format_id == 'experiment-system-1.0':
                for request in [*item.data['observations'], *item.data.get('transfers', [])]:
                    assert 'window_s' not in request and 'start_s' not in request, (scenario['id'], request['id'])
        assert {ref.sha256 for ref in artifact_references(snapshot['project'])} == {
            ref['sha256'] for ref in snapshot['files'].values()
        }


def test_training_and_transfer_templates_use_the_full_session_horizon():
    from collections import Counter
    from aps_app.projects.inputs.scenarios import load
    from planner.client.project_inputs import version_data
    from planner.domain import ExperimentIntent

    _, training, _ = load('S06')
    families = training['project']['items']['session-families']['config']['generation']['families']
    _, transfer, source = load('S07')
    assert Counter(row['split'] for row in families) == dict(train=2, validation=2, test=2, ood_test=2)
    assert len({row['family_id'] for row in families}) == len(families)
    training_steps = {name: {**step, **step.get('attributes', {})}
                      for name, step in source['entity']['steps'].items() if step['operation'] == 'train'}
    assert {name: step['parameters']['updates'] for name, step in training_steps.items()} == {
        'pretrain': 16, 'scratch': 32, 'adapt': 16}
    assert {name: step.get('initial_model') for name, step in training_steps.items()} == {
        'pretrain': None, 'scratch': None, 'adapt': '@pretrain'}
    assert all(step['training_data'] == '@trajectories' for step in training_steps.values())
    inputs = transfer['project']['items']
    holdouts = inputs['transfer-holdouts']['data']
    assert {case['family_id']: case['split'] for case in holdouts['cases']} == {
        row['family_id']: row['split'] for row in families if row['split'] in {'test', 'ood_test'}}
    base = ExperimentIntent.from_dict(holdouts['base_intent'])
    intents = [family['intent'] for family in families]
    for case in holdouts['cases']:
        intents.append(version_data({'base': base.name, 'changes': case['intent_changes']}, lambda _: base))
    for raw in intents:
        intent = ExperimentIntent.from_dict(raw)
        assert intent.initial_schedule is None
        assert all(not goal.windows for goal in intent.goals.get_items())

    corpus = inputs['training-trajectories']['data']
    assert corpus['dataset_id'] == holdouts['dataset_id']
    training_domains = {}
    for family in families:
        if family['split'] == 'train':
            intent = ExperimentIntent.from_dict(family['intent'])
            training_domains[family['family_id']] = [
                1 + int((intent.scenario.horizon_s - g.duration_s) // intent.scenario.time_quantum_s)
                for g in sorted(intent.goals.get_items(), key=lambda g: g.name)]
    assert {episode['family_id'] for episode in corpus['episodes']} == set(training_domains)
    for episode in corpus['episodes']:
        assert episode['slot_counts'] == training_domains[episode['family_id']]


def test_submit_prepared_inputs_from_sunshade_scenario(clients):
    _, sessions = clients
    owner = sessions['owner']
    created = owner.post('/api/v1/projects', json={'scenario': 'S08'}).json()
    branch = f"/api/v1/projects/{created['project_id']}/branches/work"
    source = owner.get(branch + '/workflow', params={'object_name': created['graph']}).json()
    assert_prepared_job(owner, created, branch, source)


def assert_prepared_job(owner, created, branch, source):
    request = {'revision': created['revision'], 'operation': 'run_pipeline', 'object_name': created['graph'],
               'attributes': {'bindings': source['bindings']}}
    submitted = owner.post(branch + '/jobs', json=request, headers={'Idempotency-Key': 'first-scenario-run'})
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()['job_id']


def test_packaged_generator_rejects_changed_source_and_indirect_model(clients):
    from planner.errors import PlannerError

    from aps_app.projects.inputs.bound_inputs import verify_bound_inputs
    app, sessions = clients
    owner = sessions['owner']
    created = owner.post('/api/v1/projects', json={'scenario': 'S02'}).json()
    project = created['project_id']
    work = f'/api/v1/projects/{project}/branches/work'
    source = owner.get(work + '/workflow', params={'object_name': created['graph']}).json()
    service = app.state.project_service
    with service.database.transaction(write=True) as connection:
        row = service._revision(connection, project, created['revision'])
        snapshot = service._snapshot(project, row)
        files = dict(source['files'])
        files['world.py'] = files['world.py'].replace('1000.0 * u.Jy', '900.0 * u.Jy')
        with pytest.raises(PlannerError, match='SOURCE_PREPARATION_STALE'):
            verify_bound_inputs(service, project, row, snapshot, source['manifest'], files, source['bindings'], connection=connection)

        # A saved branch may contain a changed physical model behind an unchanged world.
        spacecraft = snapshot.get_item('spacecraft-demo')
        spacecraft.scenario.config['science']['radiometer']['parameter_registry']['parameters'][0]['value'] *= 1.1
        revision = service._publish(connection, snapshot, 'owner', parent_id=created['revision'])
    request = {'revision': revision, 'operation': 'run_pipeline', 'object_name': created['graph'],
               'attributes': {'bindings': source['bindings']}}
    rejected = owner.post(work + '/jobs', json=request, headers={'Idempotency-Key': 'edited-model'})
    assert rejected.status_code == 400
    assert rejected.json()['code'] == '1295_SOURCE_PREPARATION_STALE'
    assert rejected.json()['details']['object_name'] == spacecraft.name


def test_authoring_library_supplies_individual_telescopes_and_goals_without_loading_a_project(clients):
    _, sessions=clients
    owner=sessions['owner']
    created=owner.post('/api/v1/projects',json={'title':'Новый радиометр'}).json()
    base='/api/v1/projects/'+created['project_id']
    assert owner.post(base+'/branches',json={'revision':created['revision'],'branch_id':'work'}).is_success
    library=owner.get('/api/v1/authoring-library/S02')
    assert library.is_success,library.text
    rows=library.json()
    assert any(r['kind']=='input' and r['name']=='spacecraft-demo' for r in rows)
    assert {r['name']: r['goal_model'] for r in rows if r['kind']=='observations'} == {
        'point-0': 'spacecraft-demo', 'point-1': 'spacecraft-demo', 'point-2': 'spacecraft-demo'
    }
    assert all(r['kind'] not in ('world','graph','PipelineDefinition') for r in rows)
    assert len(owner.get(base+'/branches/work').json()['project']['items'])==1


def test_analysis_library_offers_the_same_script_as_a_prepared_project(clients, tmp_path):
    from runpy import run_path

    _, sessions = clients
    owner = sessions['owner']
    library = owner.get('/api/v1/authoring-library/analysis')
    library.raise_for_status()
    assert {e['scenario'] for e in library.json()} == set(SCENARIOS)
    entry, = [e for e in library.json() if e['compare']]
    assert entry['name'] == 'variants.py' and entry['scenario'] == 'S08'
    assert 'def compare(' in entry['value'] and 'read_result(' in entry['value']
    created = owner.post('/api/v1/projects', json={'scenario':'S08'}).raise_for_status().json()
    root = '/api/v1/projects/' + created['project_id'] + '/workspaces'
    box = owner.post(root, json={'branch_id':'work', 'revision':created['revision'],
                                'graph_name':created['graph']}).raise_for_status().json()
    folder = Path('tutorials/scenarios/S08')
    assert set(box['project_files']) == {'main.py', 'world.py'}
    assert 'variants.py' not in box['files']
    for path in ('main.py', 'world.py'):
        actual = owner.get(root+'/'+box['id']+'/file', params={'path':path}).raise_for_status().json()
        assert actual['text'].encode() == (folder/path).read_bytes()
    # The IDE runs the optional script on its own with two selected results.
    assert entry['value'] == (folder/'variants.py').read_text()
    script = tmp_path / 'variants.py'
    script.write_text(entry['value'], encoding='utf-8')
    compare = run_path(str(script))['compare']
    plan = {'status': 'FEASIBLE', 'scenario': {'epoch_utc': '2014-08-23T08:29:43', 'horizon_s': 5},
            'actions': [dict(name='scan', goal_id='scan', kind='point', target_id='source',
                             start_s=0, duration_s=2, resources=[], parameters={})]}
    with pytest.raises(ValueError, match=r'^[0-9]{4}_EXAMPLE_EXECUTION_FAILED: .*SOAP'):
        compare(plan, {'success': False}, {}, {}, plan, {}, {}, {}, {})


def test_first_saved_board_joins_the_sketch_without_replacing_personal_code(clients):
    _, sessions = clients
    owner = sessions['owner']
    created = owner.post('/api/v1/projects', json={'scenario':'S08'}).raise_for_status().json()
    root = '/api/v1/projects/' + created['project_id'] + '/workspaces'
    args = {'branch_id':'work', 'revision':created['revision'], 'graph_name':''}
    box = owner.post(root, json=args).raise_for_status().json()
    url = root+'/'+box['id']
    def save(version, changes, key):
        return owner.post(url+'/files', json={'version':version,'changes':changes},
                          headers={'Idempotency-Key':key}).raise_for_status().json()['version']
    original = owner.get(url+'/file',params={'path':'main.py'}).json()['text']
    version = save(box['version'], {'sketch/world.py':'# sketch\n','main.py':'# owned\n'}, 'draft')
    args['graph_name'] = created['graph']
    assert owner.post(root,json=args).json()['version']==version
    assert owner.get(url+'/file',params={'path':'main.py'}).json()['text']=='# owned\n'
    version = save(version, {'main.py':original}, 'clear')
    joined = owner.post(root,json=args).raise_for_status().json()
    assert joined['id']==box['id'] and joined['version']==version+1
    assert joined['graph_name']==created['graph']
    assert {'main.py','world.py','sketch/world.py'} <= joined['files'].keys()
    assert owner.get(url+'/file',params={'path':'sketch/world.py'}).json()['text']=='# sketch\n'
    assert owner.post(root,json=args).json()['version']==joined['version']


def test_component_catalogue_offers_extended_physics_without_creating_more_projects(clients):
    from aps_app.projects.inputs.authoring_library import profile_inputs

    _, sessions = clients
    owner = sessions['owner']
    options = owner.get('/api/v1/scenarios', params={'components': True}).raise_for_status().json()
    variants = {'S05-three': 122, 'S09-separate': 255, 'S09-shared': 900}
    assert variants.keys() <= {option['id'] for option in options}
    assert len(owner.get('/api/v1/scenarios').json()) == 9
    for collection, horizon in variants.items():
        rows = owner.get('/api/v1/authoring-library/' + collection).raise_for_status().json()
        assert all(row['kind'] not in ('world', 'graph', 'PipelineDefinition') for row in rows)
        def values(kind):
            return {row['name']: row['value'] for row in rows if row['kind'] == kind}
        models, settings = values('input'), values('settings')
        assert settings['horizon_s'] == horizon
        assert {item['scenario']['horizon_s'] for item in models.values()} == {horizon}
        for name, item in models.items():
            original, _ = profile_inputs({'collection': collection, 'name': name}, item)
            assert original == item
        transfers = list(values('transfers').values())
        assert len(transfers) == 6 and all(not {'window_s', 'start_s'} & row.keys() for row in transfers)
        if collection == 'S05-three':
            assert len(values('observations')) == len(values('constraints')) == 6
            assert sorted(t['deadline_s'] for t in transfers) == [77, 77, 97, 97, 117, 117]
        else:
            assert len(values('observations')) == 3
            configuration = settings['joint_science']['config']
            station = configuration['participants']['HART15M']
            assert station['input_ref'] == ('hart-observatory' if collection == 'S09-separate' else 'ground-network')
            assert station['input_ref'] in models
            assert len(settings['optimization']['variables'][0]['targets']) == 3
            _, files = profile_inputs({'world_collections': [collection]},
                                      {'format_id': 'experiment-system-1.0', 'data': settings})
            assert {'ephemeris', 'eop'} <= files.keys()
    assert owner.get('/api/v1/authoring-library/S09-missing').status_code == 400


@pytest.mark.parametrize('scenario', [*SCENARIOS, *VARIANTS])
def test_fresh_world_rebuild_and_board_roundtrip(scenario, tmp_path):
    """Recreate from executable Python, then edit and restore through the board's writer."""
    from aps_app.projects.code import physical_sources as board
    from aps_app.projects.inputs.scenarios import load
    from planner.domain import MissionProject
    from planner.domain.content import digest
    from planner.world_source import load_world_project

    _, snapshot, source = load(scenario.partition('-')[0])
    data = variant(scenario) if scenario in VARIANTS else snapshot['project']
    project = MissionProject.from_dict(data)
    initial = board.draft_inputs(project)
    if scenario in VARIANTS:
        # Component variants have different worlds but reuse the base program.
        source = board.board_program(source['entity'], source['bindings'], read_input=initial).document()
    files = source['files']
    worlds = source['manifest']['physical_worlds']
    names = [stem + '.py' for stem in worlds.values()]
    for path, text in files.items():
        (tmp_path / path).write_text(text, encoding='utf-8')
    restored = load_world_project(tmp_path / 'main.py', *names)
    board.verify_worlds(source['manifest'], files, source['bindings'], restored)
    read = board.draft_inputs(restored)
    for item in restored.get_items():
        assert digest(item.to_dict()) == digest(initial(item.name))
    # A blank board has no lesson comments. The generated body must be identical.
    blank = board.board_program(source['entity'], source['bindings'], read_input=read)
    parsed = board.parse(source['manifest'], files)
    changed = dict(parsed.bindings)
    edited = {}
    for alias in worlds:
        model = read(changed[alias])
        model['name'] += '_edited'
        model['data']['system_id'] += ' Edit'
        changed[alias] = model['name']
        edited[model['name']] = model
    update = board.refresh(parsed, parsed.bindings, changed, lambda key: edited.get(key) or read(key))
    again = board.refresh(update, changed, parsed.bindings, read)
    for path in names:
        assert ' Edit' in update.files[path]
    for path in [*names, *({'telescope.py'} & files.keys())]:
        assert again.files[path] == files[path]
        assert files[path].endswith(blank.files[path])


def test_distributed_sources_are_the_accepted_scenario_files():
    from scripts.app.build_reference import project_digest
    from aps_app.projects.inputs.scenarios import load
    for scenario in SCENARIOS:
        _, snapshot, source = load(scenario)
        path = Path('tutorials/scenarios') / scenario
        assert 'world.py' in source['files']
        files = {file.name:file.read_bytes() for file in path.iterdir() if file.suffix in ('.py','.json')}
        assert project_digest(files) == snapshot['source_sha256'], scenario
        from aps_app.projects.code.embedded import declaration
        assert all(name.endswith('.py') for name in files)
        assert source['manifest'] == declaration(files['main.py'].decode())[3]
        assert {name:text.encode() for name,text in source['files'].items()} == {
            name: files[name] for name in ('world.py', 'main.py')}
        assert set(files) == {'world.py', 'main.py', 'variants.py'}



def test_new_independent_python_files_rebuild_in_blank_workspace_without_a_catalogue(monkeypatch):
    from aps_app.projects.inputs import scenarios
    from aps_app.projects.code.project_source import parse
    from aps_app.workspaces.service import Workspaces
    from planner.domain import MissionProject
    from planner.program_source import experiment_program
    from runpy import run_path

    root = Path('tutorials/scenarios/S02')
    main = """from planner.world_source import load_world_project
def make_project():
    return load_world_project(__file__, 'world.py')

def run_experiment(planner, project):
    world = project.get_item('radiometer-world')
    intent = planner.prepare(world)
    return intent

def main():
    raise RuntimeError('Never execute workspace code')
"""
    files = {'main.py': main, 'world.py': (root/'world.py').read_text()}
    parsed = parse(experiment_program(main), files)
    monkeypatch.setattr(scenarios, 'load', lambda *args: pytest.fail("No catalogue needed"))
    fresh = MissionProject(name='new')
    result, objects, refs = Workspaces._physical_updates(parsed, fresh, parsed.manifest)
    assert result.files == files and not refs
    assert objects == run_path(str(root/'main.py'))['make_project']().to_dict()['items']


def test_nine_physical_projects_are_built_from_only_the_installed_python(monkeypatch):
    from aps_app.projects.inputs import scenarios
    import runpy
    scenarios.load.cache_clear()
    monkeypatch.setattr(scenarios, 'files', lambda name: pytest.fail('Unexpected packaged input file'), raising=False)
    for code in SCENARIOS:
        _, data, source = scenarios.load(code)
        path = Path('tutorials/scenarios') / code / 'main.py'
        assert data['project'] == runpy.run_path(str(path))['make_project']().to_dict()
        assert set(source['files']) == {'main.py', 'world.py'}
