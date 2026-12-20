"""Owned function regions are static and retain the surrounding user program."""

from copy import deepcopy
from pathlib import Path

import pytest
from aps_app.projects.code.project_source import parse, patch
from aps_app.projects.inputs.examples import EXAMPLES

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
    with pytest.raises(PlannerError, match='0947_PROJECT_SOURCE_INVALID'):
        parse(manifest(), {'main.py': replace(tutorial())})


def test_manifest_paths_and_required_symbols_cannot_be_inferred_or_escape():
    from aps_app.projects.code.project_manifest import source_paths
    paths = [f'f{i}.py' for i in range(64)]
    assert set(source_paths({**manifest(), 'dependencies': paths})) == {'main.py', *paths}
    for invalid in (paths + ['more.py'], paths[:1]*2, ['bad.json']):
        with pytest.raises(PlannerError, match='0947_PROJECT_SOURCE_INVALID'):
            source_paths({**manifest(), 'dependencies': invalid})
    with pytest.raises(PlannerError, match='файл') as error:
        source_paths({**manifest(), 'dependencies': paths[:1]*2 + ['mismatch.txt']})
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


def _example_sources(example):
    from aps_app.projects.code.project_manifest import declared_paths
    from aps_app.projects.code.embedded import declaration

    root = Path('tutorials/scenarios') / example
    description = declaration((root / 'main.py').read_text())[3]
    return description, {path:(root / path).read_text() for path in declared_paths(description)}


@pytest.mark.parametrize('example', list(EXAMPLES))
def test_tutorial_source_board_source_roundtrip(example):
    from aps_app.projects.code.embedded import read_manifest

    description, files = _example_sources(example)
    source = files['main.py']
    # Меняем открытый аргумент программы и читаем его на доске.
    files['main.py'] = source.replace('planner.simulate(check, seed=42)', 'planner.simulate(check, seed=17)')
    original = parse(description, files)
    assert original.entity['steps']['execute']['attributes']['seed'] == 17
    reverse = deepcopy(original.entity)
    reverse['name'] += '_v2'
    reverse['steps']['execute']['attributes']['seed'] = 23
    bound = {**original.bindings, 'world': original.bindings['world'] + '_v2'}
    changed = patch(original.manifest, original.files, reverse, bindings=bound)
    assert read_manifest(changed.files, changed.files.__getitem__) == changed.manifest
    restored = parse(changed.manifest, changed.files)
    assert restored.entity == reverse and restored.bindings == bound
    assert list(restored.source_map) == list(original.source_map)
    # Only the name of the experiment changes before the calculation.
    before = source.split('def run_experiment(')[0]
    expected = before.replace(repr(original.entity['name']), repr(reverse['name']), 1)
    assert expected == restored.text.split('def run_experiment(')[0]
    assert all(restored.files[name] == text for name,text in files.items() if name != 'main.py')


def test_changed_transmitter_drive_survives_copy_and_native_compilation(tmp_path):
    from aps_app.projects.code.physical_sources import refresh, verify_worlds
    from planner import MissionPlanner

    path = Path(__file__).resolve().parents[3] / 'tutorials/scenarios/S05/main.py'
    from planner.world_source import load_world_project
    project = load_world_project(path)
    world = project.get_item('two-spacecraft').clone()
    craft = project.get_item('transmitting-spacecraft').clone()
    craft.name = 'changed-craft'
    craft.snapshot.config['system_transmitters']['radio']['mount']['axis_drive']['max_speed_deg_s'][0] = .16
    for row in world.data['model_bindings']:
        if row['input_ref'] == 'transmitting-spacecraft':
            row['input_ref'] = craft.name
    world.name = 'changed-world'
    project.add_item(craft)
    project.add_item(world)
    before = parse(*_example_sources('S05'))
    changed = refresh(before, before.bindings, {'world':world.name}, lambda name:project.get_item(name).to_dict())
    for name,text in changed.files.items():
        (tmp_path / name).write_text(text)
    reopened = load_world_project(tmp_path / 'main.py')
    verify_worlds(changed.manifest, changed.files, changed.bindings, reopened)
    with MissionPlanner(reopened) as planner:
        bound = planner.run_task(reopened.get_item(changed.bindings['world']), task='bind_experiment_system')
        intent = planner.run_task(bound, task='compile_experiment_system')
        native = intent.snapshot.config['system_programs'][craft.name]['intent']['snapshot']
        assert native['config']['system_transmitters']['radio']['mount']['axis_drive']['max_speed_deg_s'] == [.16,.12]


def test_sunshade_parameter_owns_the_native_surface_and_preserves_the_reference(tmp_path):
    import runpy
    from aps_app.projects.code.preparation import parameters
    from aps_app.projects.code.embedded import declaration
    path=Path(__file__).resolve().parents[3]/'tests/app/fixtures/generators/screen.py'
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
    assert changed.get_item('new-telescope').snapshot.config['soap_payload']['geometry']['polygons']['parameters'][1]['position'][1]==3.5
    assert description['sections']['program']['inputs']['world']['entity']=='new-world'
    assert 'Координата центра правой секции' in files['main.py']
    assert parse(description, files).bindings['world'] == 'new-world'
    with pytest.raises(ValueError,match='центральную полосу'):
        functions['make_project'](right_y_m=0.,compact=True)

def test_board_and_sorted_manifest_keep_untouched_bytes_of_program():
    import json
    from aps_app.projects.code.embedded import declaration, replace

    manifest, files = _example_sources('S01')
    source = files['main.py']
    assert declaration(source)[3] == manifest
    parsed = parse(manifest, files)
    graph = deepcopy(parsed.entity)
    graph['name'] = 'image-board'
    graph['steps']['measure']['attributes']['seed'] = 43
    result = patch(manifest, parsed.files, graph)
    expected = source.replace("'svlbi-image'", "'image-board'", 1).replace(
        'planner.synthesize(execute, seed=42)', 'planner.synthesize(execute, seed=43)')
    assert result.text == expected
    sorted_declaration = json.loads(json.dumps(result.manifest, sort_keys=True))
    sorted_declaration['sections']['program']['graph_name'] = 'image-editor'
    assert replace(expected, sorted_declaration) == expected.replace("'image-board'", "'image-editor'", 1)


@pytest.mark.parametrize('code', list(EXAMPLES))
def test_every_example_preserves_all_calls_references_and_parameters(code):
    """The stage overview is presentation only, all its individual calls must survive."""
    from aps_app.projects.code.physical_sources import board_program
    from aps_app.projects.inputs.examples import load
    from planner.workflow import arguments

    _, snapshot, source = load(code)
    items = snapshot['project']['items']
    original = source['entity']
    graph = deepcopy(original)
    # Board operations can use the flat MSB spelling, including a scalar predecessor.
    for step in graph['steps'].values():
        step.update(step.pop('attributes'))
        if step['after']:
            step['after'] = step['after'][0]
    generated = board_program(graph, source['bindings'], read_input=items.__getitem__)
    restored = parse(generated.manifest, generated.files)
    assert restored.entity == original
    assert restored.bindings == source['bindings']
    assert list(restored.source_map) == list(source['source_map'])
    changed = deepcopy(graph)
    for step in changed['steps'].values():
        if 'seed' in step:
            step['seed'] += 1
        if 'configuration' in step and 'inference' in step['configuration']:
            step['configuration']['inference']['beam_width'] = 3
        if 'parameters' in step and 'updates' in step['parameters']:
            step['parameters']['updates'] += 1
    reverse = patch(source['manifest'], source['files'], changed)
    for name, step in parse(reverse.manifest, reverse.files).entity['steps'].items():
        assert arguments(step) == arguments(changed['steps'][name])
        assert step['obj'] == original['steps'][name]['obj']
        assert step['after'] == original['steps'][name]['after']


def test_nested_training_edit_keeps_multiline_layout_and_inline_comment():
    from aps_app.projects.inputs.examples import load

    _, _, source = load('S06')
    text = source['files']['main.py'].replace("'max_training_steps': 48,", "'max_training_steps': 48,  # бюджет")
    parsed = parse(source['manifest'], {**source['files'], 'main.py': text})
    changed = deepcopy(parsed.entity)
    changed['steps']['train']['attributes']['configuration']['max_training_steps'] = 31
    repaired = patch(parsed.manifest, parsed.files, changed)
    assert repaired.text == text.replace("'max_training_steps': 48,", "'max_training_steps': 31,")


def test_only_main_declares_a_project():
    from aps_app.projects.code.embedded import read_manifest
    from aps_app.projects.code.project_manifest import manifest as validate
    import json

    files = {'aps-project.json': json.dumps(manifest())}
    assert read_manifest(files, files.__getitem__) is None
    files['main.py'] = "PROJECT_CODE = project_program('graph', inputs='sky')\n"
    assert read_manifest(files, files.__getitem__)['sections']['program']['graph_name'] == 'graph'
    with pytest.raises(PlannerError):
        validate(files['aps-project.json'])
    with pytest.raises(PlannerError):
        validate({**manifest(), 'data_files': ['world_inputs.json']})


@pytest.mark.parametrize('code', list(EXAMPLES))
def test_executed_calls_match_the_board_before_and_after_editing(code, tmp_path):
    """Trace real Python execution, including the references inside the two training pipelines."""
    import gzip
    import json
    import runpy
    from types import SimpleNamespace
    from aps_app.projects.inputs.examples import load
    from aps_app.projects.code.physical_sources import board_program
    from aps_app.projects.code.embedded import read_manifest

    from aps_app.projects.code.physical_sources import source_inputs

    _, snapshot, source = load(code)
    with gzip.open(Path('tests/app/fixtures/benchmarks') / (code + '.json.gz')) as stream:
        benchmark = json.load(stream)['project']['items']

    class Value(str):
        def __getitem__(self, key):
            return self if key == 'transfers' else super().__getitem__(key)

    def verify(files, expected):
        parsed = parse(read_manifest(files, files.__getitem__), files)
        assert parsed.entity == expected
        for path, content in files.items():
            (tmp_path / path).write_text(content)
        module = runpy.run_path(str(tmp_path / 'main.py'))
        from planner.client.project_inputs import create_project
        project = create_project(module['run_experiment'])
        assert source_inputs(parsed)[0] == project.to_dict()['items'] == snapshot['project']['items']
        for target in parsed.bindings.values():
            assert project.get_item(target).to_dict() == benchmark[target]
        trace = {}
        order = iter(parsed.source_map)
        aliases = {name: alias for alias, name in parsed.bindings.items()}
        def item(name):
            assert project.get_item(name) is not None
            return Value('@' + aliases[name])

        class Recorder:
            def __getattr__(self, operation):
                def call(obj, **attributes):
                    key = next(order)
                    after = [next(reversed(trace))] if trace else []
                    trace[key] = dict(operation=operation, obj=obj, attributes=attributes, after=after)
                    return Value('@' + key)
                return call

        outputs = module['run_experiment'](Recorder(), SimpleNamespace(get_item=item))
        assert outputs == tuple('@' + key for key in expected['provenance']['python_return'])
        assert trace == expected['steps']
        assert outputs[:2] == ('@check', '@execute')
        if code != 'S05':
            assert outputs[3] == '@estimate'

    verify(source['files'], source['entity'])
    changed = deepcopy(source['entity'])
    changed['steps']['execute']['attributes']['seed'] = 106
    edited = patch(source['manifest'], source['files'], changed)
    verify(edited.files, changed)
    for graph in (source['entity'], changed):
        generated = board_program(graph, source['bindings'], read_input=benchmark.__getitem__)
        assert max(map(len, generated.text.splitlines())) <= 120
        if code in ('S04', 'S05', 'S09'):
            world = generated.files['world.py']
            assert "spacecraft='body'" in world and "roles=['carrier', 'receiver']" in world
        verify(generated.files, graph)
