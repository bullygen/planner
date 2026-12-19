"""Portable world sources agree with static projection, without external data sidecars."""

from pathlib import Path
from runpy import run_path

import pytest

from planner import world_source as source
from planner.errors import PlannerError


def dish():
    project = run_path('tutorials/scenarios/S02/main.py')['make_project']()
    world = project.get_item('radiometer-world').to_dict()
    models = {'spacecraft-demo': project.get_item('spacecraft-demo').to_dict()}
    rendered = source.render_world(world, models, explicit_models=True)
    return world, models, rendered['source_text'], rendered['physical_inputs']


def test_python_world_inputs_and_model_edits(tmp_path):
    world, models, original, inputs = dish()
    inputs['project_inputs'] = {'extra': {'title': 'Корпус', 'data': [1, 2.0, False, None, 2**70]}}
    assert source.world_inputs_from_source(original) == {k:v for k,v in inputs.items() if k != "project_inputs"}
    code = source.with_world_inputs(original, inputs)
    assert 'inputs=world_inputs()' in code and 'source=__file__' not in code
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


def test_no_execution_when_reading_input_literals(tmp_path):
    _, _, original, inputs = dish()
    code = source.with_world_inputs(original, inputs)
    malicious = code.replace('    return {', f"    return open({str(tmp_path / 'unexpected')!r}, 'w') or {{")
    with pytest.raises(PlannerError, match='WORLD_SOURCE_INVALID'):
        source.world_inputs_from_source(malicious)
    assert not (tmp_path / 'unexpected').exists()


@pytest.mark.parametrize('before_sharing', [False, True])
def test_project_relative_shared_instrument_with_inline_settings(tmp_path, monkeypatch, before_sharing):
    folder = Path('tutorials/scenarios/S08')
    project = run_path(str(folder / 'main.py'))['make_project']()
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
    records = run_path(str(path))['world_inputs']()['project_inputs']['families']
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
    code = source.with_world_inputs(original, inputs).replace('    return {\n', '    return {\n        # Входы\n')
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
        assert 'inputs=world_inputs()' in code and '.json' not in code
        assert source.read_world_source(code, world, models) == {'world': world, 'models': {}}
        external = code.replace('inputs=world_inputs()', 'inputs=Path(__file__).with_name("data.json")')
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
