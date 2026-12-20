"""The board exchanges physical inputs and editable Python with the same planner API."""
from copy import deepcopy
from runpy import run_path
from unittest.mock import patch

import pytest
from astropy import units as u
from planner import World
from planner.world_source import load_world_project, render_world, read_world_source, with_world_inputs


@pytest.fixture
def dish():
    return load_world_project('tutorials/scenarios/S02/main.py', 'world.py')


def execute_world(folder, code):
    (folder / 'world.py').write_text(code)
    return run_path(str(folder / 'world.py'))['make_world']()


def test_world_program_can_be_run_and_edited(tmp_path, dish):
    model = dish.get_item('spacecraft-demo')
    world = dish.get_item('radiometer-world').to_dict()
    inputs = {model.name: model.to_dict()}
    result = render_world(world, inputs)
    code = result['source_text']
    assert '1000.0 * u.Jy' in code and '4.0 * u.s' in code
    assert 'world.mount(' in code and 'world.observe(' in code
    declaration = code[code.index('    world.settings('):]
    assert 'schema_version' not in declaration and 'fingerprint' not in declaration
    code = code.replace('1000.0 * u.Jy', '1.8 * u.kJy').replace('4.0 * u.s', '4100 * u.ms', 1)
    code += '\n# Комментарий физика\ndef my_analysis():\n    return 17\n'
    executed = execute_world(tmp_path, code)
    assert executed.build().data['observations'][0]['duration_s'] == 4.1
    assert executed.receiver('radiometer').sefd.value == pytest.approx(1800)
    parsed = read_world_source(code, world, inputs)
    assert parsed['world']['data'] == executed.build().data
    assert parsed['models'][model.name] == executed.project.get_item(model.name).to_dict()
    assert world['data']['observations'][0]['duration_s'] == 4

    # Continue editing the same receiver after adding a goal in the IDE.
    receiver = executed.receiver('radiometer')
    executed.goal(name='later', kind='point', target_id='synthetic-point', resources=['radiometer'], exposure=5000*u.ms)
    receiver.sefd = 2*u.kJy
    assert executed.receiver('radiometer').sefd.to_value(u.Jy) == pytest.approx(2000)
    assert executed.project.get_item(model.name).goals['later'].duration_s == 5


def test_calibration_limits_preserve_unfinished_measurements(tmp_path, dish):
    model = dish.get_item('spacecraft-demo').to_dict()
    world = dish.get_item('radiometer-world').to_dict()
    models = {model['name']: model}
    registry = model['snapshot']['config']['science']['radiometer']['parameter_registry']
    sefd = next(row for row in registry['parameters'] if row['parameter_id'] == 'sefd')
    sefd.update(value=None, unknown_reason='Pending', parameter_bounds=[0.1, 0.2])
    for unit in ('unrecognizedunit', 'Jy'):
        sefd['unit'] = unit
        rendered = render_world(world, models, explicit_models=True)
        code, inputs = rendered['source_text'], rendered['physical_inputs']
        assert ('world.calibration(' in code) == (unit == 'Jy')
        assert bool(inputs.get('calibrations')) == (unit == 'Jy')
        assert read_world_source(code, world, models)['models'] == {}
        live = execute_world(tmp_path, code)
        assert live.project.get_item(model['name']).to_dict() == model


def test_series_keeps_individual_exposures_and_selects_one_model():
    from tests.fixtures.antenna import demo_intent

    world = World.draft('series')
    world.goal_series(goals=iter(()))
    model = demo_intent(scan_count=2)
    world.project.add_item(model)
    rows = [dict(name=f'scan-{i}') for i in range(300)]
    rows[1].update(duration_s=5., parameters={'gain': 2})
    with patch.object(type(world.project), 'get_all', autospec=True, side_effect=type(world.project).get_all) as reads:
        world.goal_series(goals=iter(rows), exposure=4100*u.ms, parameters={'gain': 1, 'band': 'L'},
                          kind='science_scan', target_id='source-0', resources=['synthetic-0'])
        assert reads.call_count <= 1
    goals = world.project.get_item(model.name).goals
    assert goals['scan-1'].parameters == {'gain': 2, 'band': 'L'}
    assert goals['scan-1'].duration_s == 5 and goals['scan-299'].duration_s == 4.1


def test_unfinished_world_can_be_run_before_physical_fields_exist(tmp_path):
    world = {'type':'DataProduct', 'name':'draft', 'data':{'schema_version':'experiment-system-1.0', 'system_id':'sketch',
        'components':[{'id':'dish','title':'Антенна','kind':'antenna','roles':['carrier']}],
        'mounts':[], 'connections':[], 'observations':[], 'transfers':[]}}
    result = render_world(world, {})
    path = tmp_path / 'world.py'
    path.write_text(result['source_text'])
    draft = run_path(str(path))['make_world']()
    assert draft.definition == world['data']
    draft.observe_series(exposure=4*u.s, requests=[dict(id='a'), dict(id='b', exposure=500*u.ms)])
    assert [row['duration_s'] for row in draft.observations] == [4., .5]
    assert read_world_source(result['source_text'], world, {})['world'] == world

    # A board can select processing before any instrument has a model.
    from planner.plugins.experiment.forms.workflow import processing_input_form
    settings = processing_input_form().draft
    settings['name'] = world['data']['workflow_ref'] = 'radio'
    rendered = render_world(world, {}, explicit_models=True, partial=True)
    inputs = dict(rendered['physical_inputs'], project_inputs={'radio': settings})
    draft = execute_world(tmp_path, with_world_inputs(rendered['source_text'], inputs))
    assert draft.additional[draft.definition['workflow_ref']] == settings
    assert "id='dish'" in rendered['source_text']  # Keep the draft editable field by field.
    assert draft.definition['components'] == world['data']['components']
    draft.component(ground_antenna='station', title='Станция')
    assert draft.definition['components'][-1] == dict(
        id='station', title='Станция', kind='ground_antenna', roles=['carrier'])
    explicit = dict(id='ground-a', kind='antenna', title='Станция')
    for extra in ({}, {'roles': []}, {'roles': ['carrier', 'receiver']}, {'roles': ['carrier'], 'notes': 'A'}):
        row = {**explicit, **extra}
        draft.component(**row)
        assert draft.definition['components'][-1] == row


def test_world_changes_preserve_notes_and_independent_functions():
    from planner.world_source import refresh_world_source
    item = {'name':'world','data':{'components':[], 'mounts':[], 'connections':[], 'observations':[], 'transfers':[]}}
    original = render_world(item, {})['source_text'].replace('    return world', '    # Проверить эфемериды\n    return world')
    original += '\n# Local analysis\ndef flux():\n    return 17\n'
    item['data']['components'].append({'id':'dish','title':'Антенна','kind':'antenna','roles':['carrier']})
    updated = refresh_world_source(original, render_world(item, {})['source_text'])
    assert "id='dish'" in updated
    assert '# Проверить эфемериды' in updated
    assert updated.endswith('# Local analysis\ndef flux():\n    return 17\n')


def test_world_source_rejects_an_invalid_board_shape():
    item = {'name':'world','data':{'components':[], 'mounts':[], 'connections':[], 'observations':[], 'transfers':[]}}
    source = render_world(item, {})['source_text'].replace('    return world','    world.settings(components=17)\n    return world')
    with pytest.raises(ValueError, match='2632_WORLD_OBJECT_LIST'):
        read_world_source(source, item, {})


def test_spectral_response_handles_individual_gain_and_preserves_irregular_response():
    from planner.world_source import _spectral_expression

    physics=World.draft('antenna')
    assert physics.frequency_edges(first=1*u.GHz,spacing=2*u.MHz,count=3)==[1e9,1.002e9,1.004e9]
    response=physics.channel_response(channels=6,weights=[0.25,0.5,0.25],overrides={(2,1):0.125})
    assert response[2]==[0,0.125,0.25,0.5,0.25,0]
    assert _spectral_expression('response',response) is None


def test_unbound_native_model_cannot_disappear_on_publication(dish):
    world=dish.get_item('radiometer-world').to_dict()
    models={'spacecraft-demo':dish.get_item('spacecraft-demo').to_dict()}
    rendered=render_world(world,models,explicit_models=True)
    assert "    world.place(source='synthetic-point')\n" in rendered['source_text']
    assert "instrument='radiometer',\n" in rendered['source_text']
    source=rendered['source_text'].replace('    return world','    world.model(type="DataProduct", name="extra", format_id="spectrum", data={})\n    return world')
    with pytest.raises(ValueError):
        read_world_source(source,world,models)


def test_shared_telescope_keeps_each_world_panel_orientation_and_exposure(tmp_path):
    from math import cos, radians, sin
    from planner.world_source import shared_telescope

    from tests.fixtures.sunshade import two_screens

    project = two_screens(y=3.5)
    worlds = {'trial': 'world', 'reference': 'reference_world'}
    models = {k: project.get_item('telescope-' + k).to_dict() for k in worlds}
    scenes = {k: project.get_item('screen-' + k).to_dict() for k in worlds}

    def sources():
        files = {}
        for key, stem in worlds.items():
            model = models[key]
            rendered = render_world(scenes[key], {model['name']: model}, explicit_models=True)
            files[stem + '.py'] = rendered['source_text']
        return files

    original = sources()
    initial = shared_telescope(original, worlds)
    panels = models['trial']['snapshot']['config']['soap_payload']['geometry']['polygons']['parameters']
    panels[1]['normal'] = [-cos(radians(15)), 0., sin(radians(15))]
    edited = sources()
    normal = repr(panels[1]['normal'])
    edited['world.py'] = edited['world.py'].replace(normal, normal.replace(', ', ',\n            '), 1)
    changed = shared_telescope(edited, worlds, previous=initial['telescope.py'])
    assert changed and changed['telescope.py'] == initial['telescope.py']
    assert changed['reference_world.py'] == initial['reference_world.py']
    assert 'panel_normal=' in changed['world.py'] and 'panel_normal=' in changed['reference_world.py']
    assert "'width_m': 1.6" in changed['telescope.py']
    changed['world.py'] = changed['world.py'].replace('exposure=4.0 * u.s', 'exposure=4500 * u.ms')
    (tmp_path / 'telescope.py').write_text(changed['telescope.py'])
    for key, stem in worlds.items():
        code = changed[stem + '.py']
        path = tmp_path / (stem + '.py')
        path.write_text(code)
        name = models[key]['name']
        live = run_path(str(path))['make_world']().project.get_item(name).to_dict()
        parsed = read_world_source(code, scenes[key], {name: models[key]}, templates=changed)
        assert live == parsed['models'].get(name, models[key])
        assert live['snapshot'] == models[key]['snapshot']
        assert {goal['duration_s'] for goal in live['goals']['items'].values()} == ({4.5} if key == 'trial' else {4.})

    panels[1]['position'][1] = 2.
    assert shared_telescope(sources(), worlds)['telescope.py'] == initial['telescope.py']
    panels[0]['position'][1] = -2.5
    assert shared_telescope(sources(), worlds) is None
    assert shared_telescope(sources(), worlds, previous=initial['telescope.py']) is None
    panels[0]['position'][1] = -2.
    panels[1]['normal'] = [-1., 0., 0.]
    assert shared_telescope(sources(), worlds, previous=initial['telescope.py'])['telescope.py'] == initial['telescope.py']
    legacy = initial['telescope.py'].replace('panel_normal, exposure', 'exposure').replace('panel_normal', '[-1.0, 0.0, 0.0]')
    restored = shared_telescope(original, worlds, previous=legacy + '\n# panel_normal в новой модели\n')
    assert restored['telescope.py'] == legacy


def test_changed_screen_dimensions_recalculate_only_geometric_areas():
    from planner.world_source import apply_screen_dimensions
    from planner.plugins.experiment.world.measurements import screen

    assert screen(None, {'soap_payload': None}, authored=False) is None

    original = {
        'provenance': {'screen': {'width_m': 1.6, 'height_m': 2.0, 'right_polygon_index': 1}},
        'snapshot': {'config': {'soap_payload': {'geometry': {
            'polygons': {'parameters': [{'area': 3.2}, {'area': 3.1}, {'area': 6.0}]}
        }}}},
    }
    edited = deepcopy(original)
    edited['provenance']['screen']['width_m'] = 1.75
    with patch('planner.plugins.experiment.world.measurements.deepcopy', wraps=deepcopy) as copy:
        result = apply_screen_dimensions(original, edited)
        assert all(call.args[0] is not original['snapshot']['config'] for call in copy.call_args_list)
    assert original['snapshot'] == edited['snapshot']
    geometry = result['snapshot']['config']['soap_payload']['geometry']
    assert [face['area'] for face in geometry['polygons']['parameters']] == [3.5, 3.1, 6.0]
    edited['snapshot']['config']['soap_payload']['geometry']['polygons']['parameters'][0]['area'] = 3.0
    result = apply_screen_dimensions(original, edited)
    assert result['snapshot']['config']['soap_payload']['geometry']['polygons']['parameters'][0]['area'] == 3.0


def test_multi_spacecraft_bindings_keep_individual_objects_and_order(tmp_path):
    import ast

    project = load_world_project('tutorials/scenarios/S05/main.py', 'world.py')
    world = project.get_item('two-spacecraft').to_dict()
    bindings = world['data']['model_bindings']
    models = {row['input_ref']: project.get_item(row['input_ref']).to_dict() for row in bindings}
    result = render_world(world, models, explicit_models=True)
    source = result['source_text']
    assert source.count('**deepcopy(mount),') == len(world['data']['mounts'])
    edited = source.replace('**deepcopy(mount),', "**deepcopy(mount), 'position_m': [0.1, 0., 0.],", 1)
    positions = deepcopy(world['data']['mounts'])
    positions[0]['position_m'][0] = 0.1
    assert execute_world(tmp_path, edited).definition['mounts'] == positions
    assert read_world_source(edited, world, models)['world']['data']['mounts'] == positions
    groups = [
        arg.value for call in ast.walk(ast.parse(source))
        if isinstance(call, ast.Call) and ast.unparse(call.func) == 'world.bind'
        for arg in call.keywords if arg.arg == 'objects'
    ]
    assert groups and all(len({key.lineno for key in group.keys}) == len(group.keys) for group in groups)
    executed = execute_world(tmp_path, source).build().data
    assert executed == world['data']
    sketch = execute_world(tmp_path, source)
    sketch.definition['mounts'][0]['position_m'][0] = 0.1
    assert sketch.definition['mounts'] == positions
    parsed = read_world_source(source, world, models)
    assert parsed['world']['data'] == executed


def test_world_files_use_project_names_and_embedded_inputs(tmp_path, dish):
    from pathlib import Path
    from planner.errors import PlannerError
    from planner.storage.local_project_store import artifact_reference
    from planner.world_source import select_file

    model = dish.get_item('spacecraft-demo').to_dict()
    world = dish.get_item('radiometer-world').to_dict()
    first, second = [artifact_reference(digit * 64, 15, role='project-input', media_type='text/plain').to_dict()
                     for digit in ('a', 'b')]
    model['snapshot']['config']['science']['delay_model'] = {'file_refs': {'eop':first}}
    models = {model['name']: model}
    files = {'morning/C04.cat':first, 'evening/C04.cat':second}
    rendered = render_world(world, models, explicit_models=True, input_files=files)
    code = rendered['source_text']
    assert "'eop': world.input_file('morning/C04.cat')" in code
    edited = code.replace("world.input_file('morning/C04.cat')", "world.input_file('evening/C04.cat')")
    side = rendered['physical_inputs']
    sketch = World.draft(inputs=side)
    scratch = sketch.input_file('morning/C04.cat')
    scratch['provenance']['note'] = 'private copy'
    assert sketch.input_file('morning/C04.cat') == first
    actual = read_world_source(edited, world, models)['models'][model['name']]
    original_science = model['snapshot']['config']['science']
    assert actual['snapshot']['config']['science'] == {**original_science, 'delay_model':{'file_refs':{'eop':second}}}
    with patch.object(World, 'draft', side_effect=AssertionError('Selecting one table must not build a world')):
        selection = select_file(world, models, owner=model['name'], role='eop',
                                name='evening/C04.cat', registered_files=files)
    assert selection == {'world': world, 'models': {model['name']: actual}}
    assert original_science['delay_model']['file_refs']['eop'] == first
    assert selection['models'][model['name']]['snapshot']['config']['science']['delay_model']['file_refs']['eop'] is not second
    assert execute_world(tmp_path, edited).project.get_item(model['name']).to_dict() == actual
    for name in ('C04.cat', '../C04.cat', str(Path('/tmp')/'C04.cat')):
        bad = code.replace("world.input_file('morning/C04.cat')", f'world.input_file({name!r})')
        with pytest.raises(PlannerError, match='1905_WORLD_INPUT_FILE_INVALID'):
            read_world_source(bad, world, models)
        with pytest.raises(PlannerError, match='1905_WORLD_INPUT_FILE_INVALID'):
            World.draft(inputs=side).input_file(name)


def test_catalogue_proof_stays_with_its_measured_direction(dish):
    from planner.world_source import _model_fields

    model = dish.get_item('spacecraft-demo').to_dict()
    config = model['snapshot']['config']
    origin = {'source_sha256':'a' * 64, 'source_url':'https://example.org/catalogue.txt', 'line':1}
    first = {**config['sources'][0], 'source_id':'A', 'provenance':origin}
    second = {**first, 'source_id':'B', 'provenance':{**origin,'line':2,'source_sha256':'b'*64}}
    config['sources'] = [first, second]
    fields, _, header = _model_fields(model)
    rows = fields['config']['sources']
    assert all('source_sha256' not in row['provenance'] for row in rows)
    def restored(sources):
        chosen = deepcopy(fields)
        chosen['config']['sources'] = sources
        sketch = World.draft(inputs={'model_headers':{model['name']:header}})
        sketch.model(**chosen)
        return sketch.project.get_item(model['name']).snapshot.config['sources']
    assert restored(list(reversed(rows))) == [second, first]
    added = {**rows[0], 'source_id':'new'}
    assert restored([added, rows[1]]) == [added, second]
    for edit in ({'ra_rad':0.0}, {'frame':'GCRS'}, {'provenance':{**rows[0]['provenance'],'line':3}}):
        changed = {**rows[0], **edit}
        assert restored([changed]) == [changed]
    assert all('source_sha256' not in row['provenance'] for row in restored([rows[1], rows[1]]))
    # A new calibration contract must remain explicit until its parameter binding can be checked.
    calibration = {'validity_scope':'measured', 'rows':[{'parameter_id':'gain', 'status':'bound'}]}
    config['parameter_registry_binding'] = calibration
    explicit, _, _ = _model_fields(model)
    assert explicit['config']['parameter_registry_binding'] == calibration
    config['sources'].append(deepcopy(first))
    ambiguous, _, _ = _model_fields(model)
    assert ambiguous['config']['sources'][0] == ambiguous['config']['sources'][2] == first


def test_external_receiver_mode_in_world_source_and_constructor(tmp_path):
    from tests.planner.antenna.test_instruments import instrument_system

    parameters = dict(mode='difference', on=['shared-exposure'], reference='off', gain=2.)
    source, system, _ = instrument_system(models={'rx_a': dict(observation='contrast', parameters=parameters)})
    world = system.to_dict()
    scans = world['data']['observations']
    scans.extend(dict(scans[0], id=name) for name in ['off', 'another'])
    inputs = {source.name: source.to_dict()}
    preview = render_world(world, inputs)['source_text']
    assert "world.receiver('rx_a').configure(" in preview
    updated = read_world_source(preview.replace("reference='off'", "reference='another'"), world, inputs)
    result = render_world(world, inputs, explicit_models=True)
    code = result['source_text']
    assert "world.receiver('rx_a').configure(" in code and code.count("'difference'") == 1
    assert not read_world_source(code, world, inputs)['models']
    code = code.replace("reference='off'", "reference='another'")
    executed = execute_world(tmp_path, code)
    changed = read_world_source(code, world, inputs)['models'][source.name]
    assert changed == executed.project.get_item(source.name).to_dict() == updated["models"][source.name]
    model = changed['snapshot']['config']['system_instruments']['rx_a']['measurement_model']
    assert model['parameters'] == dict(parameters, reference='another')


def test_shared_program_fields_allow_individual_edits(tmp_path, dish):
    world = dish.get_item('radiometer-world').to_dict()
    model = dish.get_item('spacecraft-demo').to_dict()
    models = {model['name']: model}
    rendered = render_world(world, models, explicit_models=True)
    source = rendered['source_text']
    goals = model['goals']['items']
    attitude = goals['point-0']['parameters']['target_quaternion_wxyz']
    assert source.count(repr(attitude[0])) == 1
    assert source.count("'sample_rate_hz':") == 1
    assert source.count("'max_thrust_n':") == 1
    override = [1., 0., 0., 0.]
    live = execute_world(tmp_path, source).project.get_item(model['name'])
    live.goals['point-0'].parameters['target_quaternion_wxyz'][0] = 1.
    assert live.goals['point-1'].parameters['target_quaternion_wxyz'] == attitude
    field = "'target_quaternion_wxyz': "
    edited = source.replace(field + 'deepcopy(target_quaternion_wxyz)', field + repr(override), 1)
    assert edited != source
    changed = read_world_source(edited, world, models)['models']
    goals['point-0']['parameters']['target_quaternion_wxyz'] = override
    assert changed == models
    assert execute_world(tmp_path, edited).project.get_item(model['name']).to_dict() == model


def test_integer_receiver_from_board_runs_with_native_python_numbers(tmp_path, dish):
    from planner.plugins.science.spacecraft.radiometer_model import configuration

    model = dish.get_item('spacecraft-demo').to_dict()
    world = dish.get_item('radiometer-world').to_dict()
    registry = model['snapshot']['config']['science']['radiometer']['parameter_registry']
    sefd = next(row for row in registry['parameters'] if row['parameter_id'] == 'sefd')
    sefd['value'] = 1000  # JSON sent by the browser for 1000.0 Jy
    models = {model['name']: model}
    code = render_world(world, models, explicit_models=True)['source_text']
    edited = code.replace('1000 * u.Jy', '1.8 * u.kJy')
    for source, expected in ((code, 1000), (edited, 1800)):
        executed = execute_world(tmp_path, source).project.get_item(model['name'])
        _, actual = configuration(executed.snapshot)
        assert actual.get('sefd').value == pytest.approx(expected)
        parsed = read_world_source(source, world, models)
        assert parsed['models'].get(model['name'], model) == executed.to_dict()


def test_installed_module_use_in_world_matches_execution(tmp_path, monkeypatch):
    from importlib.metadata import EntryPoint
    import sys
    from types import ModuleType
    from planner.integration import Module, plugin
    from planner.runtime import extensions
    from planner.errors import PlannerError

    def compute(intent, context):
        raise AssertionError('Projection must not execute a scheduler')

    provider = ModuleType('lab_provider')
    provider.solver = Module('lab-scheduler', 'L2', compute, ('spacecraft',), parameters={
        'type': 'object', 'properties': {'slots': {'type': 'array', 'items': {'type': 'number'}}},
        'required': ['slots'], 'additionalProperties': False})
    provider.application_plugin = plugin(provider.solver)
    monkeypatch.setitem(sys.modules, 'lab_provider', provider)
    entry = EntryPoint(name='lab', value='lab_provider:application_plugin', group='planner.plugins')
    monkeypatch.setattr(extensions, '_plugin_entries', lambda: iter([entry]))
    from pathlib import Path
    code = 'from lab_provider import solver as custom\n' + Path('tutorials/scenarios/S02/world.py').read_text()
    code = code.replace('    return world\n', '''    intent = world.project.get_item("spacecraft-demo")
    custom.use(intent, slots=[5., 7.])
    return world
''', 1)
    executed = execute_world(tmp_path, code)
    expected = executed.project.get_item('spacecraft-demo').to_dict()
    assert expected['snapshot']['profile']['scheduler'] == 'lab-scheduler'
    entity = {'name': 'radiometer-world'}
    parsed = read_world_source(code, entity, {})
    assert parsed['models']['spacecraft-demo'] == expected
    for invalid in [code.replace('lab_provider', 'nonexistent_provider'),
                    code.replace('slots=[5., 7.]', 'slots=23'),
                    code.replace('slots=[5., 7.]', 'slots=unknown()')]:
        with pytest.raises(PlannerError):
            read_world_source(invalid, entity, {})
