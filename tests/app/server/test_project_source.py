"""Owned function regions are static and retain the surrounding user program."""

from copy import deepcopy
from pathlib import Path

import pytest
from aps_app.projects.code.project_source import parse, patch
from aps_app.projects.inputs.scenarios import SCENARIOS

from planner.errors import PlannerError


def manifest():
    return {'format_id': 'aps-project-code-2.0', 'entrypoint': 'main.py:main', 'sections': {
        'world': {'symbol': 'main.py:build_world', 'projection': 'snapshot'},
        'goals': {'symbol': 'main.py:build_goals', 'projection': 'collection',
            'target': {'entity': 'user-program', 'path': '/data/observations', 'id_field': 'id'}},
        'project': {'symbol': 'main.py:build_project', 'projection': 'snapshot'},
        'program': {'symbol': 'main.py:run_experiment', 'projection': 'regions',
            'planner_parameter': 'planner', 'project_parameter': 'project',
            'inputs': {'system': {'entity': 'user-program'}}}}}


def tutorial():
    return Path('tutorials/antenna/19_instruments.py').read_text()


def test_real_tutorial_function_has_stable_ids_and_explicit_order_without_importing_it():
    text = tutorial()
    parsed = parse(manifest(), {'main.py': text}, graph_name='experiment')
    assert list(parsed.entity['steps']) == ['bind', 'compile', 'plan', 'execute']
    assert parsed.entity['steps']['bind']['operation'] == 'run_task'
    assert parsed.entity['steps']['bind']['obj'] == '@system'
    assert parsed.entity['steps']['compile']['obj'] == '@bind'
    assert parsed.entity['steps']['execute']['after'] == ['plan']
    assert parsed.bindings == {'system': 'user-program'}
    assert parsed.text == text and parsed.opaque_ranges
    assert parsed.document()['scope'] == 'selected_function_region'
    renamed = text.replace('bound = planner.', 'attached = planner.').replace('planner.run_task(bound,', 'planner.run_task(attached,')
    assert parse(manifest(), {'main.py': renamed}, graph_name='experiment').entity == parsed.entity


def test_free_code_and_multiple_files_are_never_executed(tmp_path):
    marker = tmp_path / 'not-created'
    text = tutorial() + f'\nopen({str(marker)!r}, "w").write("never")\n'
    value = manifest()
    value['sections']['analysis'] = {'symbol': 'analysis.py:analyze', 'projection': 'opaque'}
    extra = 'import package_that_is_not_installed\ndef analyze(data):\n    return arbitrary_processing(data)\n'
    parsed = parse(value, {'main.py': text, 'analysis.py': extra})
    assert parsed.files['analysis.py'] == extra
    assert not marker.exists()
    assert any(row['path'] == 'analysis.py' for row in parsed.opaque_ranges)


@pytest.mark.parametrize('replace', [
    lambda text: text.replace('bound = planner.run_task', 'bound = unknown.run_task'),
    lambda text: text.replace("task='bind_experiment_system'", '**user_keywords'),
    lambda text: text.replace('# aps:node compile', '# aps:node bind'),
    lambda text: text.replace("system = project.get_item('user-program')", 'system = make_unchecked_input()'),
    lambda text: text.replace('program = planner.run_task(bound,', 'program = planner.run_task(execution,'),
    lambda text: text.replace('# aps:end simulation', '# aps:end other'),
    lambda text: text.replace("system = project.get_item('user-program')", "system = project.get_item('user-program')\n    planner = another_planner"),
    lambda text: text.replace("system = project.get_item('user-program')", "system = project.get_item('user-program')\n    if option:\n        system = other"),
])
def test_unsupported_or_ambiguous_code_stays_out_of_the_graph(replace):
    with pytest.raises(PlannerError):
        parse(manifest(), {'main.py': replace(tutorial())})


def test_manifest_paths_and_required_symbols_cannot_be_inferred_or_escape():
    from aps_app.projects.code.project_manifest import source_paths
    for key, extension in [('dependencies', '.py'), ('data_files', '.json')]:
        paths = [f'f{i}{extension}' for i in range(64)]
        assert set(source_paths({**manifest(), key: paths})) == {'main.py', *paths}
        for invalid in (paths + ['more'+extension], paths[:1]*2, ['aps-project.json']):
            with pytest.raises(PlannerError, match='0947_PROJECT_SOURCE_INVALID'):
                source_paths({**manifest(), key: invalid})
        with pytest.raises(PlannerError, match='файл') as error:
            source_paths({**manifest(), key: paths[:1]*2 + ['mismatch.txt']})
        assert 'повторяется' not in error.value.message
    for symbol in ('../private.py:main', '.aps/key.py:main', '/etc/passwd:main', 'main.py:absent'):
        value = deepcopy(manifest()); value['entrypoint'] = symbol
        with pytest.raises(PlannerError): parse(value, {'main.py': tutorial()})


def test_parameter_edit_keeps_full_builders_free_analysis_comments_and_input_binding():
    text = tutorial().replace("task='compile_experiment_system'", "task='compile_experiment_system',\n        # User seed explanation\n        seed=17")
    parsed = parse(manifest(), {'main.py': text})
    assert patch(parsed.manifest, parsed.files, parsed.entity).text == text
    changed = deepcopy(parsed.entity)
    changed['name'] = 'revised'
    changed['steps']['compile']['attributes']['seed'] = 19
    result = patch(parsed.manifest, parsed.files, changed)
    assert 'seed=19' in result.text
    assert '# User seed explanation' in result.text
    assert result.text[:result.text.index('    # aps:region')] == text[:text.index('    # aps:region')]
    assert result.text[result.text.index('    # aps:end'):] == text[text.index('    # aps:end'):]
    assert result.bindings == parsed.bindings and result.entity == changed


def test_wrapped_calls_inline_comments_and_an_independent_script_survive_graph_edits():
    import json
    text = tutorial().replace("bound = planner.run_task(system, task='bind_experiment_system')", """bound = planner.run_task(
        task='bind_experiment_system',
        obj=system,  # the selected world
        seed=17,  # user's seed comment
    )""")
    declaration = manifest(); declaration['dependencies'] = ['own_analysis.py']
    independent = '# My independent program\nraise RuntimeError("must not execute on graph edit")\n'
    parsed = parse(declaration, {'main.py': text, 'own_analysis.py': independent})
    changed = json.loads(json.dumps(parsed.entity, sort_keys=True))
    changed['steps']['bind']['attributes']['seed'] = 19
    result = patch(declaration, parsed.files, changed)
    assert result.files['own_analysis.py'] == independent
    assert result.text == text.replace('seed=17,', 'seed=19,')
    assert parse(result.manifest, result.files).entity == changed


def test_control_edges_survive_sorted_json_and_new_steps_without_rewriting_other_functions():
    import json
    parsed = parse(manifest(), {'main.py': tutorial()})
    desired = json.loads(json.dumps(parsed.entity, sort_keys=True))
    desired['steps']['report'] = {'operation': 'inspect', 'obj': '@execute',
        'attributes': {'get': 'name'}, 'after': ['execute']}
    result = patch(parsed.manifest, parsed.files, desired)
    assert list(result.entity['steps']) == ['bind', 'compile', 'plan', 'execute', 'report']
    assert '# aps:node report' in result.text and 'def analyze_results' in result.text
    assert set(result.source_map) == set(desired['steps'])
    # The added result is not used in free code and can be removed again.
    back = patch(result.manifest, result.files, parsed.entity)
    assert back.entity == parsed.entity


def test_removal_referenced_by_free_code_and_parallel_control_flow_are_not_silently_changed():
    parsed = parse(manifest(), {'main.py': tutorial()})
    desired = deepcopy(parsed.entity); desired['steps'].pop('execute')
    with pytest.raises(PlannerError, match='SOURCE_OPAQUE_REFERENCE'):
        patch(parsed.manifest, parsed.files, desired)
    desired = deepcopy(parsed.entity); desired['steps']['execute']['after'] = []
    with pytest.raises(PlannerError, match='SOURCE_ORDER_UNSUPPORTED'):
        patch(parsed.manifest, parsed.files, desired)


@pytest.mark.parametrize('filename', [filename for _, filename in SCENARIOS.values()], ids=list(SCENARIOS))
def test_tutorial_source_board_source_roundtrip(filename):
    from aps_app.projects.code.embedded import check, declaration

    source = (Path(__file__).resolve().parents[3] / 'tutorials/scenarios' / filename).read_text()
    description = declaration(source)[3]
    # Меняем открытый аргумент программы и читаем его на доске.
    original = parse(description, {'main.py': source.replace('planner.simulate(checked, seed=42)', 'planner.simulate(checked, seed=17)')})
    assert original.entity['steps']['execute']['attributes']['seed'] == 17
    reverse = deepcopy(original.entity)
    reverse['name'] += '_v2'
    reverse['steps']['execute']['attributes']['seed'] = 23
    bound = {**original.bindings, 'world': original.bindings['world'] + '_v2'}
    changed = patch(original.manifest, original.files, reverse, bindings=bound)
    check(changed.manifest, changed.files)
    restored = parse(declaration(changed.text)[3], {'main.py': changed.text})
    assert restored.entity == reverse and restored.bindings == bound
    assert list(restored.source_map) == list(original.source_map)
    assert source.split('PROJECT_CODE =')[0] == restored.text.split('PROJECT_CODE =')[0]


def test_changed_transmitter_drive_survives_copy_and_native_compilation():
    import runpy
    from aps_app.projects.code.embedded import declaration
    from aps_app.projects.code.preparation.input_versions import export, verify
    from planner import MissionPlanner

    path = Path(__file__).resolve().parents[3] / 'tutorials/scenarios/09_system_downlink.py'
    example = runpy.run_path(str(path))
    project = example['make_project']()
    world = project.get_item('two-spacecraft').clone()
    craft = project.get_item('transmitting-spacecraft').clone()
    craft.name = 'changed-craft'
    craft.scenario.config['system_transmitters']['radio']['mount']['axis_drive']['max_speed_deg_s'][0] = .16
    for row in world.data['model_bindings']:
        if row['input_ref'] == 'transmitting-spacecraft':
            row['input_ref'] = craft.name
    world.name = 'changed-world'
    project.add_item(craft)
    project.add_item(world)
    description = example['PROJECT_CODE']
    before = parse(description, {'main.py':path.read_text()})
    bindings = {'world':world.name}
    files = export(description, before.files, before.bindings, bindings, lambda name:project.get_item(name).to_dict())
    changed = patch(description, files, before.entity, bindings=bindings)
    restored = {'__name__':'copied_tutorial'}
    exec(changed.text, restored)
    reopened = restored['make_project']()
    verify(declaration(changed.text)[3], changed.files, reopened)
    with MissionPlanner(reopened) as planner:
        bound = planner.run_task(reopened.get_item(changed.bindings['world']), task='bind_experiment_system')
        intent = planner.run_task(bound, task='compile_experiment_system')
        native = intent.scenario.config['system_programs'][craft.name]['intent']['scenario']
        assert native['config']['system_transmitters']['radio']['mount']['axis_drive']['max_speed_deg_s'] == [.16,.12]


def test_sunshade_parameter_owns_the_native_surface_and_preserves_the_reference(tmp_path):
    import runpy
    from aps_app.projects.code.preparation import parameters
    from aps_app.projects.code.physical_sources import attach
    from aps_app.projects.code.embedded import declaration
    path=Path(__file__).resolve().parents[3]/'tutorials/scenarios/17_sunshade_geometry.py'
    source=path.read_text()
    bindings={'world':'screen-trial','telescope':'telescope-trial','reference':'screen-reference',
              'reference_telescope':'telescope-reference'}
    original=runpy.run_path(str(path))['make_project'](compact=True)
    description,files,entries=parameters.patch(declaration(source)[3],{'main.py':source},
        {'right_y_m':3.5,'world_version':'new-world','telescope_version':'new-telescope'},bindings)
    copied=tmp_path/'main.py'
    copied.write_text(files['main.py'])
    functions=runpy.run_path(str(copied))
    changed=functions['make_project'](compact=True)
    inputs=[item.to_dict() for item in changed.get_items()]
    mapping={**bindings,'world':'new-world','telescope':'new-telescope'}
    parameters.verify_snapshot(entries,inputs,mapping)
    assert changed.get_item('telescope-reference').fingerprint()==original.get_item('telescope-reference').fingerprint()
    assert changed.get_item('new-telescope').scenario.config['soap_payload']['geometry']['polygons']['parameters'][1]['position'][1]==3.5
    assert description['sections']['program']['inputs']['world']['entity']=='new-world'
    assert 'Координата центра правой секции' in files['main.py']
    program = parse(description, files).document()
    def get(name):
        return changed.get_item(name).to_dict()
    assert attach(program, get, prepared={'new-world', 'screen-reference'}) == program
    assert attach(program, get, prepared={'new-world'}) == program
    upgraded = attach(program, get, prepared={'unrelated'})
    assert set(upgraded['manifest']['physical_worlds']) == {'world', 'reference'}
    with pytest.raises(ValueError,match='центральную полосу'):
        functions['make_project'](right_y_m=0.,compact=True)

def test_board_and_sorted_manifest_keep_untouched_bytes_of_program():
    import json
    from aps_app.projects.code.embedded import declaration, replace

    source = (Path(__file__).resolve().parents[3] / 'tutorials/scenarios/11_svlbi_image_example.py').read_text()
    manifest = declaration(source)[3]
    parsed = parse(manifest, {'main.py': source})
    graph = deepcopy(parsed.entity)
    graph['name'] = 'image-board'
    graph['steps']['measure']['attributes']['seed'] = 43
    result = patch(manifest, parsed.files, graph)
    expected = source.replace("'svlbi-image'", "'image-board'", 1).replace(
        'planner.synthesize(execution, seed=42)', 'planner.synthesize(execution, seed=43)')
    assert result.text == expected
    sidecar = json.loads(json.dumps(result.manifest, sort_keys=True))
    sidecar['sections']['program']['graph_name'] = 'image-editor'
    assert replace(expected, sidecar) == expected.replace("'image-board'", "'image-editor'", 1)
