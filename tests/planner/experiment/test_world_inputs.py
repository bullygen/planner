"""Portable world sources agree with static projection, without external data sidecars."""

import ast
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path

import pytest

from planner import world_source as source
from planner.errors import PlannerError


def dish():
    project = source.load_world_project('tutorials/scenarios/S02/main.py', 'world.py')
    world = project.get_item('radiometer-world').to_dict()
    models = {'spacecraft-demo': project.get_item('spacecraft-demo').to_dict()}
    rendered = source.render_world(world, models, explicit_models=True)
    return world, models, rendered['source_text'], rendered['physical_inputs']


def test_python_world_inputs_and_model_edits(tmp_path):
    world, models, original, inputs = dish()
    inputs['project_inputs'] = {'extra': {'title': 'Корпус', 'data': [1, 2.0, False, None, 2**70]}}
    assert source.world_inputs_from_source(original) == {k:v for k,v in inputs.items() if k != "project_inputs"}
    code = source.with_world_inputs(original, inputs)
    assert 'inputs={' in code and 'source=__file__' not in code
    assert 'physical_inputs.json' not in code and 'from pathlib import Path' not in code
    assert "'world_fields'" not in code and "'world_metadata'" not in code
    assert source.world_inputs_from_source(code) == inputs
    assert source.with_world_inputs(code, inputs) == code
    assert source.read_world_source(code, world, models) == {'world': world, 'models': {}}
    edited = code.replace('1000.0 * u.Jy', '2.0 * u.kJy')
    path = tmp_path / 'world.py'
    path.write_text(edited)
    live = run_path(str(path))['make_world']()
    assert live.additional == inputs['project_inputs']
    assert live.receiver('radiometer').sefd.value == pytest.approx(2000)
    assert source.read_world_source(edited, world, models)['models']['spacecraft-demo'] == live.project.get_item('spacecraft-demo').to_dict()


def test_updating_values_keeps_independent_functions_and_comments():
    _, _, original, inputs = dish()
    inputs['project_inputs'] = {'параметр': [1, 2.0]}
    code = source.with_world_inputs(original, inputs).replace("[1, 2.0]", "[1, 2.0]  # сохранить\n        ")
    code += '\ndef own():\n    return 17\n'
    inputs['project_inputs']['параметр'][0] = 1.0
    assert source.with_world_inputs(code, inputs) == code.replace('[1, 2.0]', '[1.0, 2.0]')
    generated = source.with_world_inputs(original, inputs).replace('1000.0 * u.Jy', '1200.0 * u.Jy')
    after = source.refresh_world_source(code, generated)
    assert '1200.0 * u.Jy' in after and '# сохранить' in after and 'def own():' in after
    assert source.world_inputs_from_source(after)['project_inputs'] == {'параметр': [1, 2.]}


def test_removing_additional_inputs_keeps_the_authors_notes():
    _, _, original, inputs = dish()
    code = source.with_world_inputs(original, dict(inputs, project_inputs={'samples': [1, 2]}))
    code = code.replace("'samples': [1, 2]}", "'samples': [1, 2]}  # проверить на реальном архиве")
    result = source.with_world_inputs(code, inputs)
    assert 'world.additional' not in result
    assert '# проверить на реальном архиве' in result
    assert source.world_inputs_from_source(result) == inputs


def test_no_execution_when_reading_input_literals(tmp_path):
    _, _, original, inputs = dish()
    code = source.with_world_inputs(original, inputs)
    malicious = code.replace('inputs={', f"inputs=open({str(tmp_path / 'unexpected')!r}, 'w') or {{")
    with pytest.raises(PlannerError, match='WORLD_SOURCE_INVALID'):
        source.world_inputs_from_source(malicious)
    assert not (tmp_path / 'unexpected').exists()


@pytest.mark.parametrize('before_sharing', [False, True])
def test_project_relative_shared_instrument_with_inline_settings(tmp_path, monkeypatch, before_sharing):
    from tests.fixtures.sunshade import two_screens

    project = two_screens()
    scenes = {'trial': 'world', 'reference': 'reference_world'}
    models = {k: project.get_item('telescope-' + k).to_dict() for k in scenes}
    worlds = {k: project.get_item('screen-' + k).to_dict() for k in scenes}
    renders = {k: source.render_world(worlds[k], {models[k]['name']: models[k]}, explicit_models=True) for k in scenes}
    if before_sharing:
        for record in renders.values():
            record['source_text'] = source.with_world_inputs(record['source_text'], record['physical_inputs'])
    files = source.shared_telescope({v + '.py': renders[k]['source_text'] for k, v in scenes.items()}, scenes)
    for key, stem in scenes.items():
        name = stem + '.py'
        assert 'source=__file__' in files[name]
        parsed = source.read_world_source(files[name], worlds[key], {models[key]['name']: models[key]}, templates=files)
        assert parsed == {'models': {}, 'world': worlds[key]}
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    monkeypatch.chdir(tmp_path.parent)
    restored = source.load_world_project(tmp_path / 'main.py', 'reference_world.py', 'world.py')
    assert restored.to_dict() == project.to_dict()


def test_repeated_training_inputs_use_independent_named_copies(tmp_path):
    _, _, original, inputs = dish()
    samples = [{'name': f'scan-{i}', 'duration_s': i + 0.1} for i in range(10)]
    inputs['project_inputs'] = {'families': [{'scans': samples}, {'scans': samples}]}
    code = source.with_world_inputs(original, inputs)
    assert code.count("'scan-9'") == 1 and 'deepcopy(scans)' in code
    assert source.world_inputs_from_source(code) == inputs
    assert source.with_world_inputs(code, inputs) == code
    path = tmp_path / 'world.py'
    path.write_text(code)
    records = run_path(str(path))['make_world']().additional['families']
    records[1]['scans'][3]['duration_s'] = 7.
    assert records[0]['scans'][3]['duration_s'] == 3.1
    inputs['project_inputs']['families'] = records
    changed = source.with_world_inputs(code, inputs)
    assert source.world_inputs_from_source(changed) == inputs
    assert source.with_world_inputs(changed, inputs) == changed
    invalid = code.replace('deepcopy(scans)', 'unknown(scans)', 1)
    with pytest.raises(PlannerError, match='WORLD_SOURCE_INVALID'):
        source.world_inputs_from_source(invalid)


def test_registered_files_keep_compact_training_inputs_and_comments():
    _, _, original, inputs = dish()
    samples = [{'name': f'scan-{i}', 'duration_s': i + 0.1} for i in range(10)]
    inputs['project_inputs'] = {'families': [{'scans': samples}, {'scans': samples}]}
    code = source.with_world_inputs(original, inputs).replace('    return world', '    # Входы\n    return world')
    inputs['registered_files'] = {'catalogue': {'sha256': 'c' * 64}}
    changed = source.with_world_inputs(code, inputs)
    assert changed.count('deepcopy(scans)') == 2 and '# Входы' in changed
    assert source.world_inputs_from_source(changed) == inputs
    del inputs['registered_files']
    restored = source.with_world_inputs(changed, inputs)
    assert restored == code


def test_render_and_read_only_python_drafts(tmp_path):
    from planner import World
    world, models, _, _ = dish()
    for explicit in (True, False):
        rendered = source.render_world(world, models, explicit_models=explicit)
        assert set(rendered) == {'source_text', 'physical_inputs'}
        code = rendered['source_text']
        assert 'inputs={' in code and '.json' not in code
        assert source.read_world_source(code, world, models) == {'world': world, 'models': {}}
        external = code.replace('inputs={', 'inputs=Path(__file__).with_name("data.json") or {')
        with pytest.raises(PlannerError, match='WORLD_SOURCE_INVALID'):
            source.world_inputs_from_source(external)
        with pytest.raises(PlannerError, match='WORLD_SOURCE_INVALID'):
            source.read_world_source(external, world, models)
    path = tmp_path / 'data.json'
    path.write_text('{}')
    for item in (path, str(path)):
        with pytest.raises(PlannerError, match='WORLD_SOURCE_INVALID'):
            World.draft('scope', inputs=item)


def test_handwritten_world_needs_no_placeholder_before_a_board_edit():
    minimal = """from planner import World


def make_world():
    world = World.draft('scope')
    world.settings(system_id='one')
    return world
"""
    data = source.world_inputs_from_source(minimal)
    assert source.with_world_inputs(minimal, data) == minimal
    generated = source.render_world({'name': 'scope', 'data': {'system_id': 'two'}}, {}, partial=True)
    updated = source.refresh_world_source(minimal, generated['source_text'])
    scope = {}
    exec(updated, scope)
    assert scope['make_world']().definition['system_id'] == 'two'
    data['world_metadata'] = {'provenance': {'lab': 'B'}}
    enriched = source.with_world_inputs(minimal, data)
    assert source.world_inputs_from_source(enriched) == data
    exec(enriched, scope)
    assert scope['make_world']()._world_metadata == data['world_metadata']


@pytest.mark.parametrize('case', range(1, 10))
def test_tutorial_world_is_one_function_and_reproduces_its_physical_inputs(case):
    path = Path(f'tutorials/scenarios/S{case:02}/world.py')
    code = path.read_text()
    tree = ast.parse(code)
    assert [n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)] == ['make_world']
    assert all(isinstance(n, (ast.ImportFrom, ast.Import, ast.FunctionDef)) for n in tree.body)
    expected = run_path(str(path))['make_world']()
    inputs = source.world_inputs_from_source(code)
    assert expected.additional == inputs.get('project_inputs', {})
    assert source.with_world_inputs(code, inputs) == code
    models = {n: item.to_dict() for n, item in expected.project.get_all().items()}
    entity = expected.build().to_dict()
    assert source.read_world_source(code, entity, models) == {'world': entity, 'models': {}}
    project = source.load_world_project(path.with_name('main.py'))
    assert project.get_item(entity['name']).to_dict() == entity
    for name, value in {**models, **expected.additional}.items():
        assert project.get_item(name).to_dict() == value


def test_repeated_training_inputs_are_declared_once_and_copied():
    scan = {'name': 'scan-1', 'values': list(range(100))}
    data = {'project_inputs': {'examples': [[scan], [scan, scan]]}}
    text = "def make_world():\n    world = World.draft('test')\n    return world\n"
    body = source.with_world_inputs(text, data)
    assert body.count("'values'") == 1
    restored = source.world_inputs_from_source(body)['project_inputs']
    assert restored == data['project_inputs']
    restored['examples'][0][0]['values'].clear()
    assert restored['examples'][1][0] == scan


def test_native_project_reuses_the_model_and_only_reads_one_module(monkeypatch):
    sketch = run_path('tutorials/scenarios/S02/world.py')['make_world']()
    model = sketch.project.get_item('spacecraft-demo')
    monkeypatch.setattr('runpy.run_path', lambda path: {'make_world': lambda: sketch})
    project = source.load_world_project('main.py', 'world.py')
    assert project.get_item(model.name) is model


@pytest.mark.parametrize('case,digest', [
    ('S06', 'fc7d80609f6f66f33720a7e27f84f9938fcc8f050b6e67925fd1e1a5a66dd416'),
    ('S07', 'de98a43e7b90bb3d4728590fe6cfea503bc3e51fbb6bfde4ec6dd4cd55b4e067'),
])
def test_embedded_training_records_match_the_complete_original_inputs(case, digest):
    path = Path('tutorials/scenarios') / case / 'world.py'
    inputs = source.world_inputs_from_source(path.read_text())
    records = inputs['project_inputs']
    encoded = json.dumps(records, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    assert sha256(encoded.encode()).hexdigest() == digest
    assert run_path(str(path))['make_world']().additional == records
    assert '**deepcopy(' in path.read_text()
    assert "'isactive': True" not in path.read_text().split('    world.additional = ')[1]
    physical = {key:value for key,value in inputs.items() if key != 'project_inputs'}
    standalone = source.with_world_inputs(path.read_text(), physical)
    assert source.with_world_inputs(standalone, inputs) == path.read_text()
    project = source.load_world_project(path.with_name('main.py'))
    restored = {name:project.get_item(name).to_dict() for name in records}
    assert source.with_world_inputs(standalone, dict(physical, project_inputs=restored)) == path.read_text()


def test_common_goal_fields_are_editable_and_their_copies_are_independent():
    from planner.domain import ObservationGoal

    minimal = "from planner import World\n\ndef make_world():\n    world = World.draft('scope')\n    return world\n"
    rows = [ObservationGoal(name=str(i), target_id=str(i), kind='scan', duration_s=10.,
                            resources=['station']).to_dict() for i in range(4)]
    rows[2]['isactive'] = False
    rows[3]['provenance'] = {'owner': 'test'}
    inputs = dict(source.world_inputs_from_source(minimal), project_inputs={'reviews': rows})
    code = source.with_world_inputs(minimal, inputs)
    assert code.count("'duration_s': 10.0") == 1
    assert source.world_inputs_from_source(code) == inputs
    scope = {}
    exec(code, scope)
    copies = scope['make_world']().additional['reviews']
    copies[0]['resources'].append('other')
    assert copies[1:] == rows[1:]
    code = code.replace('    world.additional =', '    # оставить заметку\n    world.additional =')
    rows[1]['duration_s'] = 7.
    updated = source.with_world_inputs(code, inputs)
    assert source.world_inputs_from_source(updated) == inputs
    assert '# оставить заметку' in updated
    assert source.with_world_inputs(updated, inputs) == updated
    assert updated.count("'duration_s': 10.0") == 1
    with pytest.raises(PlannerError, match='WORLD_SOURCE_INVALID'):
        source.world_inputs_from_source(code.replace('**deepcopy(', '**unknown(', 1))


def test_physical_header_is_available_before_constructing_the_world():
    code = "from planner import World\n\ndef make_world():\n    world = World.draft('scope', inputs={})\n    return world\n"
    inputs = source.world_inputs_from_source(code)
    inputs['world_metadata'] = {'object': {'type': 'Goals', 'name': 'set', 'isactive': True, 'items': {}}}
    changed = source.with_world_inputs(code, inputs)
    scope = {}
    exec(changed, scope)
    assert scope['make_world']()._world_metadata == inputs['world_metadata']
    with pytest.raises(PlannerError, match='WORLD_SOURCE_INVALID'):
        source.world_inputs_from_source(code.replace('inputs={}', "inputs={**world.defaults('Goals')}"))


def test_editing_one_training_station_keeps_another_stations_local_changes(tmp_path):
    code = Path('tutorials/scenarios/S06/world.py').read_text()
    assert code.count('**deepcopy(common_station_BADARY)') == 8
    code = code.replace('**deepcopy(common_station_BADARY),',
                        "**deepcopy(common_station_BADARY), 'max_az_speed_deg_s': 9.5,  # местная правка\n", 1)
    inputs = source.world_inputs_from_source(code)
    families = inputs['project_inputs']['session-families']['config']['generation']['families']
    stations = [row['intent']['scenario']['config']['stations'] for row in families]
    assert stations[0][0]['max_az_speed_deg_s'] == 9.5
    assert stations[1][0]['max_az_speed_deg_s'] == 10.
    stations[0][1]['name'] = 'Новое название'
    stations[1][2]['ecef_m'][0] += 5.
    revised = source.with_world_inputs(code, inputs)
    assert '# местная правка' in revised
    assert revised.count('**deepcopy(common_station_KALYAZIN)') == 8
    assert revised.count('**deepcopy(common_station_HART15M)') == 8
    assert source.world_inputs_from_source(revised) == inputs
    path = tmp_path / 'world.py'
    path.write_text(revised)
    assert run_path(str(path))['make_world']().additional == inputs['project_inputs']
    project = source.load_world_project(tmp_path / 'main.py')
    assert project.get_item('session-families').to_dict() == inputs['project_inputs']['session-families']
