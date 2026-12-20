"""Start with an empty branch and only the Python that runs independently of the editor."""

from pathlib import Path

import pytest

from aps_app.projects.inputs.scenarios import SCENARIOS
from tests.app.server.test_project_http import clients as clients


@pytest.mark.parametrize('scenario', SCENARIOS)
def test_empty_branch_builds_edited_program_directly_from_python(clients, scenario, tmp_path, monkeypatch):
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
    files = {name: (source/name).read_text() for name in ('main.py', 'world.py')}
    # No installed tutorial has this name or this execution seed.
    path = tmp_path / 'main.py'
    name = 'locally-written-' + scenario
    text = files['main.py']
    name_start = text.index("@experiment('") + len("@experiment('")
    text = text[:name_start] + name + text[text.index("'", name_start):]
    files['main.py'] = text.replace('planner.simulate(check, seed=42)', 'planner.simulate(check, seed=791)')
    for filename, code in files.items():
        (tmp_path / filename).write_text(code)
    from planner.world_source import load_world_project
    local = load_world_project(path).to_dict()
    import libcst
    calls = []
    original = libcst.parse_module
    def measured(text, **kwargs):
        if text == files['main.py']:
            calls.append(text)
        return original(text, **kwargs)
    monkeypatch.setattr(libcst, 'parse_module', measured)
    saved = owner.post(url + '/files', json={'version': box['version'], 'changes': files},
                       headers={'Idempotency-Key': 'write'}).raise_for_status().json()
    counts = [len(calls)]
    calls.clear()
    values = {'base_revision': start['revision'], 'version': saved['version'], 'bindings': {}}
    validation = owner.post(url + '/validate', json=values)
    assert validation.is_success, validation.text
    graph = validation.json()['entity']
    assert graph['name'] == name and graph['steps']['execute']['attributes']['seed'] == 791
    counts.append(len(calls))
    calls.clear()
    applied = owner.post(url + '/apply', json={**values, 'graph_name': ''}, headers={'Idempotency-Key': 'apply'})
    assert applied.is_success and applied.json()['status'] == 'accepted', applied.text
    assert [*counts, len(calls)] == [1, 1, 1]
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


def direct_program():
    from planner.presets.antenna import build_antenna_input
    from planner.domain import EngineProfile, PipelineDefinition
    from aps_app.projects.code.physical_sources import board_program
    model = build_antenna_input(scan_count=1)
    model.scenario.config['module_parameters'] = {'custom': {'slots_s': [61.25, 120.]}}
    graph = PipelineDefinition(name='scheduling', profile=EngineProfile(name='selected'), steps={
        'plan': {'operation': 'schedule', 'obj': '@array', 'attributes': {}, 'after': []}}).to_dict()
    return board_program(graph, {'array': model.name}, read_input=lambda name: model.to_dict()), model


def test_direct_program_uses_storage_and_run_directory_for_external_training():
    program, _ = direct_program()
    assert 'run_local_experiment(make_project(), run_experiment)' in program.text
    assert 'INPUT_VERSIONS' not in program.text


def test_import_and_version_direct_model_in_empty_branch(clients):
    _, sessions = clients
    owner = sessions['owner']
    program, model = direct_program()
    created = owner.post('/api/v1/projects', json={'title': 'Antenna model'}).raise_for_status().json()
    base = '/api/v1/projects/' + created['project_id']
    start = {'revision': created['revision'], 'branch_id': 'work'}
    owner.post(base + '/branches', json=start).raise_for_status()
    branch = base + '/branches/work'
    box = owner.post(base + '/workspaces', json={**start, 'graph_name': ''}).raise_for_status().json()
    url = base + '/workspaces/' + box['id']
    original = program.text + '\n# Local notes\n'
    for i, value in enumerate((61.25, 90.)):
        text = original.replace('61.25', repr(value))
        saved = owner.post(url + '/files', json={'version': box['version'], 'changes': {'main.py': text}},
                           headers={'Idempotency-Key': 'write'+str(i)}).raise_for_status().json()
        values = {'base_revision': box['base_revision'], 'version': saved['version'], 'bindings': {}}
        checked = owner.post(url + '/validate', json=values)
        assert checked.is_success, checked.text
        target = checked.json()['bindings']['array']
        accepted = owner.post(url + '/apply', json={**values, 'graph_name': ''},
                              headers={'Idempotency-Key': 'apply'+str(i)}).raise_for_status().json()
        assert accepted['status'] == 'accepted', accepted
        box = owner.get(url).raise_for_status().json()
        items = owner.get(branch).raise_for_status().json()['project']['items']
        assert items[model.name] == model.to_dict()
        assert items[target]['scenario']['config']['module_parameters']['custom']['slots_s'] == [value, 120.]
        published = owner.get(branch + '/workflow', params={'object_name': 'scheduling'}).raise_for_status().json()
        assert published['bindings']['array'] == target
        code = published['files']['main.py']
        assert '# Local notes' in code
        module = {}
        exec(code, module)
        assert module['make_project']().get_item(target).to_dict() == items[target]


def test_direct_input_preview_in_both_directions():
    from copy import deepcopy
    from types import SimpleNamespace
    from planner.domain import MissionProject
    from aps_app.workspaces.editing.live_projection import editor_projection, board_projection

    program, model = direct_program()
    project = MissionProject(name='antenna')
    project.add_item(model)
    service = SimpleNamespace(projection=lambda *args, **kw: program)
    read = editor_projection(service, {}, {}, project, program.bindings)
    assert read['inputs']['array'] == model.to_dict()
    proposed = deepcopy(read['inputs'])
    proposed['array']['scenario']['config']['module_parameters']['custom']['slots_s'][0] = 77.
    preview = board_projection(service, {}, {'inputs': proposed}, project, program.bindings)
    code = preview['files']['main.py']
    namespace = {}
    exec(code, namespace)
    assert namespace['make_project']().get_item(model.name).to_dict() == proposed['array']
    assert read['inputs']['array'] == model.to_dict()


def test_external_project_can_run_after_generation_and_import(clients):
    """Use all five installed tutorial packages when available, otherwise a native scheduling input."""
    from importlib.util import find_spec
    from aps_app.jobs.worker import run_worker
    from aps_app.projects.code.physical_sources import board_program
    from planner.domain import EngineProfile, PipelineDefinition

    installed = all(find_spec(name) for name in ('scipy_plan_optimizer', 'scipy_scheduler_example',
        'scipy_spectrum_example', 'mujoco_planner_example', 'external_ppo_example'))
    if installed:
        from external_ppo_example import training_module
        from scipy_plan_optimizer import example_intent as optimizer
        from scipy_scheduler_example import scheduler_module
        from scipy_spectrum_example import example_intent as observation
        from mujoco_planner_example import example_intent as mechanism
        choice, variables = optimizer()
        choice.name = 'choice'
        training_module.use(choice, steps=4)
        scheduler_module.use(choice, slots_s=[60.], slot_duration_s=30.)
        spectrum = observation(science=True)
        spectrum.name = 'spectrum'
        scheduler_module.use(spectrum, slots_s=[60., 120., 180.], slot_duration_s=30.)
        models = {item.name: item.to_dict() for item in (spectrum, mechanism(), choice)}
        steps = {}

        def step(name, operation, obj, **params):
            after = [next(reversed(steps))] if steps else []
            steps[name] = dict(operation=operation, obj='@' + obj, attributes=params, after=after)

        step('plan', 'schedule', 'sky')
        step('flight', 'simulate', 'plan')
        step('measure', 'synthesize', 'flight', seed=7)
        step('estimate', 'infer', 'measure')
        step('machine', 'evaluate', 'body')
        step('search', 'optimize', 'station', variables=variables, parameters={'maxiter': 0, 'popsize': 5})
        step('trained', 'train', 'station')
        step('proposed', 'propose', 'station', model_entry='@trained', sandbox=True)
        graph = PipelineDefinition(name='external', profile=EngineProfile(name='selected'), steps=steps)
        bindings = {'station': 'choice', 'sky': 'spectrum', 'body': 'mujoco-example'}
        program = board_program(graph.to_dict(), bindings, read_input=models.__getitem__)
    else:
        program, _ = direct_program()

    app, users = clients
    owner = users['owner']
    created = owner.post('/api/v1/projects', json={'title': 'External methods'}).raise_for_status().json()
    base = '/api/v1/projects/' + created['project_id']
    start = {'revision': created['revision'], 'branch_id': 'work'}
    owner.post(base + '/branches', json=start).raise_for_status()
    box = owner.post(base + '/workspaces', json={**start, 'graph_name': ''}).raise_for_status().json()
    url = base + '/workspaces/' + box['id']
    def send(suffix, **body):
        response = owner.post(url + '/' + suffix, json=body, headers={'Idempotency-Key': suffix})
        assert response.is_success, response.text
        return response.json()

    saved = send('files', version=box['version'], changes=program.files)
    values = dict(base_revision=start['revision'], version=saved['version'], bindings={})
    checked = send('validate', **values)
    assert checked['entity'] == program.entity
    applied = send('apply', graph_name='', **values)
    assert applied['status'] == 'accepted'
    job = send('jobs', version=applied['workspace_version'], bindings={}, budget=None, environment=None)
    run_worker(app.state.store.root, once=True, job_id=job['job_id'], kind='trainer' if installed else 'worker')
    endpoint = url + '/jobs/' + job['job_id']
    response = owner.get(endpoint, params={'result': True})
    assert response.is_success, owner.get(endpoint).text
    result = response.json()
    assert result['manifest']['provenance']['experiment_revision']['revision'] == applied['revision']
    assert set(result['result']['data']['steps']) == set(program.entity['steps'])


def test_direct_method_selection_in_make_project():
    from importlib.util import find_spec
    from aps_app.projects.code.preparation import direct_models
    from planner.errors import PlannerError

    program, model = direct_program()
    text = 'from scipy_scheduler_example import scheduler_module as scheduler\n' + program.text
    text = text.replace('return MissionProject.from_dict', 'project = MissionProject.from_dict')
    text = text.replace('@experiment(', f'''    antenna = project.get_item({model.name!r})
    scheduler.use(antenna, slots_s=[60.], slot_duration_s=30.)  # one slot
    return project


@experiment(''')
    files = {'main.py': text}
    if not find_spec('scipy_scheduler_example'):
        with pytest.raises(PlannerError, match='scipy_scheduler_example'):
            direct_models.read(program.manifest, files, program.bindings)
        return
    namespace = {}
    exec(text, namespace)
    expected = namespace['make_project']().get_item(model.name).to_dict()
    models = direct_models.read(program.manifest, files, program.bindings)
    assert models == {model.name: expected}
    assert direct_models.write(program.manifest, files, models) == files
    parameters = models[model.name]['scenario']['config']['module_parameters']
    parameters[expected['scenario']['profile']['scheduler']]['slots_s'] = [85.]
    edited = direct_models.write(program.manifest, files, models)
    assert '# one slot' in edited['main.py']
    exec(edited['main.py'], namespace)
    assert namespace['make_project']().get_item(model.name).to_dict() == models[model.name]
    unsafe = {'main.py': text.replace('slots_s=[60.]', 'slots_s=custom()')}
    with pytest.raises(PlannerError):
        direct_models.read(program.manifest, unsafe, program.bindings)
