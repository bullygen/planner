"""The board exchanges physical inputs and editable Python with the same planner API."""
import json
import pytest
from runpy import run_path


def test_world_program_can_be_run_and_edited(tmp_path):
    from planner.world_source import render_world, read_world_source

    project = run_path('tutorials/scenarios/13_single_dish_program.py')['make_project']()
    model = project.get_item('spacecraft-demo')
    world = project.get_item('radiometer-world').to_dict()
    inputs = {model.name: model.to_dict()}
    result = render_world(world, inputs)
    code = result['source_text']
    assert '1000.0 * u.Jy' in code and '4.0 * u.s' in code
    assert 'world.mount(' in code and 'world.observe(' in code
    assert 'schema_version' not in code and 'fingerprint' not in code
    code = code.replace('1000.0 * u.Jy', '1.8 * u.kJy').replace('4.0 * u.s', '4100 * u.ms', 1)
    code += '\n# Комментарий физика\ndef my_analysis():\n    return 17\n'
    (tmp_path / 'world.py').write_text(code)
    (tmp_path / 'physical_inputs.json').write_text(json.dumps(result['physical_inputs']))
    executed = run_path(str(tmp_path / 'world.py'))['make_world']()
    assert executed.build().data['observations'][0]['duration_s'] == 4.1
    assert executed.receiver('radiometer').sefd.value == pytest.approx(1800)
    parsed = read_world_source(code, world, inputs)
    assert parsed['world']['data'] == executed.build().data
    assert parsed['models'][model.name] == executed.project.get_item(model.name).to_dict()
    assert world['data']['observations'][0]['duration_s'] == 4


def test_unfinished_world_can_be_run_before_physical_fields_exist(tmp_path):
    from planner.world_source import render_world, read_world_source

    world = {'type':'DataProduct', 'name':'draft', 'data':{'schema_version':'experiment-system-1.0', 'system_id':'sketch',
        'components':[{'id':'dish','title':'Антенна','kind':'antenna','roles':['carrier']}],
        'mounts':[], 'connections':[], 'observations':[], 'transfers':[]}}
    result = render_world(world, {})
    path = tmp_path / 'world.py'
    path.write_text(result['source_text'])
    draft = run_path(str(path))['make_world']()
    assert draft.definition == world['data']
    assert read_world_source(result['source_text'], world, {})['world'] == world


def test_world_changes_preserve_notes_and_independent_functions():
    from planner.world_source import render_world, refresh_world_source
    item = {'name':'world','data':{'components':[], 'mounts':[], 'connections':[], 'observations':[], 'transfers':[]}}
    original = render_world(item, {})['source_text'].replace('    return world', '    # Проверить эфемериды\n    return world')
    original += '\n# Local analysis\ndef flux():\n    return 17\n'
    item['data']['components'].append({'id':'dish','title':'Антенна','kind':'antenna','roles':['carrier']})
    updated = refresh_world_source(original, render_world(item, {})['source_text'])
    assert "id='dish'" in updated
    assert '# Проверить эфемериды' in updated
    assert updated.endswith('# Local analysis\ndef flux():\n    return 17\n')


def test_world_source_rejects_an_invalid_board_shape():
    from planner.world_source import render_world, read_world_source
    item = {'name':'world','data':{'components':[], 'mounts':[], 'connections':[], 'observations':[], 'transfers':[]}}
    source = render_world(item, {})['source_text'].replace('    return world','    world.settings(components=17)\n    return world')
    with pytest.raises(ValueError):
        read_world_source(source, item, {})


def test_spectral_response_handles_individual_gain_and_preserves_irregular_response():
    from planner import World
    from planner.world_source import _spectral_expression
    from astropy import units as u

    physics=World.draft('antenna')
    assert physics.frequency_edges(first=1*u.GHz,spacing=2*u.MHz,count=3)==[1e9,1.002e9,1.004e9]
    response=physics.channel_response(channels=6,weights=[0.25,0.5,0.25],overrides={(2,1):0.125})
    assert response[2]==[0,0.125,0.25,0.5,0.25,0]
    assert _spectral_expression('response',response) is None


def test_unbound_native_model_cannot_disappear_on_publication():
    from planner.world_source import render_world, read_world_source
    project=run_path('tutorials/scenarios/13_single_dish_program.py')['make_project']()
    world=project.get_item('radiometer-world').to_dict()
    models={'spacecraft-demo':project.get_item('spacecraft-demo').to_dict()}
    rendered=render_world(world,models,explicit_models=True)
    assert "    world.place(source='synthetic-point')\n" in rendered['source_text']
    assert "instrument='radiometer',\n" in rendered['source_text']
    source=rendered['source_text'].replace('    return world','    world.model(type="DataProduct", name="extra", format_id="spectrum", data={})\n    return world')
    with pytest.raises(ValueError):
        read_world_source(source,world,models,physical_inputs=rendered['physical_inputs'])


def test_changed_screen_dimensions_recalculate_only_geometric_areas():
    from copy import deepcopy
    from planner.world_source import apply_screen_dimensions

    original = {
        'provenance': {'screen': {'width_m': 1.6, 'height_m': 2.0, 'right_polygon_index': 1}},
        'scenario': {'config': {'soap_payload': {'geometry': {
            'polygons': {'parameters': [{'area': 3.2}, {'area': 3.1}, {'area': 6.0}]}
        }}}},
    }
    edited = deepcopy(original)
    edited['provenance']['screen']['width_m'] = 1.75
    result = apply_screen_dimensions(original, edited)
    geometry = result['scenario']['config']['soap_payload']['geometry']
    assert [face['area'] for face in geometry['polygons']['parameters']] == [3.5, 3.1, 6.0]
    edited['scenario']['config']['soap_payload']['geometry']['polygons']['parameters'][0]['area'] = 3.0
    result = apply_screen_dimensions(original, edited)
    assert result['scenario']['config']['soap_payload']['geometry']['polygons']['parameters'][0]['area'] == 3.0


def test_multi_spacecraft_bindings_keep_individual_objects_and_order(tmp_path):
    import ast
    from planner.world_source import render_world, read_world_source

    project = run_path('tutorials/scenarios/09_system_downlink.py')['make_project']()
    world = project.get_item('two-spacecraft').to_dict()
    bindings = world['data']['model_bindings']
    models = {row['input_ref']: project.get_item(row['input_ref']).to_dict() for row in bindings}
    result = render_world(world, models, explicit_models=True)
    source = result['source_text']
    groups = [
        arg.value for call in ast.walk(ast.parse(source))
        if isinstance(call, ast.Call) and ast.unparse(call.func) == 'world.bind'
        for arg in call.keywords if arg.arg == 'objects'
    ]
    assert groups and all(len({key.lineno for key in group.keys}) == len(group.keys) for group in groups)
    (tmp_path / 'world.py').write_text(source)
    (tmp_path / 'physical_inputs.json').write_text(json.dumps(result['physical_inputs']))
    executed = run_path(str(tmp_path / 'world.py'))['make_world']().build().data
    assert executed == world['data']
    parsed = read_world_source(source, world, models, physical_inputs=result['physical_inputs'])
    assert parsed['world']['data'] == executed
