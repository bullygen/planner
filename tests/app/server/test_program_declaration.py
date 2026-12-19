"""The board and a standalone program share the short planner declaration."""
from copy import deepcopy

from aps_app.projects.code.embedded import declaration, replace
from aps_app.projects.code.project_source import parse


def test_compact_program_uses_public_api_and_keeps_user_comments():
    text = '''from planner.program_source import project_program
PROJECT_CODE = project_program(
    "first",  # displayed name
    inputs="array",
)
INPUT_VERSIONS = {}
def main(): pass
def make_project(): pass
def run_experiment(planner, project):
    world = project.get_item("array")
    # aps:region run v2
    # aps:node program
    program = planner.prepare(world)
    # aps:end run
    return program
'''
    found = declaration(text)
    assert found is not None
    scope = {}
    exec(text, scope)
    assert found[3] == scope['PROJECT_CODE']
    parsed = parse(found[3], {'main.py': text})
    assert parsed.entity['steps']['program']['operation'] == 'prepare'
    new = deepcopy(found[3])
    new['sections']['program']['graph_name'] = 'renamed'
    assert replace(text, new) == text.replace('"first"', '"renamed"')


def test_project_program_does_not_evaluate_expressions():
    text = 'PROJECT_CODE = project_program("x", inputs=read_private_file())'
    from planner.errors import PlannerError
    import pytest
    with pytest.raises(PlannerError):
        declaration(text)


def test_graph_created_on_board_uses_public_python_calls_with_the_same_graph():
    from planner.domain import EngineProfile, PipelineDefinition
    from aps_app.projects.code.physical_sources import board_program
    graph = PipelineDefinition(name='board', profile=EngineProfile(name='selected'), steps={
        'program': {'operation':'prepare','obj':'@world','attributes':{},'after':[]},
        'plan': {'operation':'schedule','obj':'@program','attributes':{},'after':['program']}}).to_dict()
    rendered = board_program(graph, {'world':'observatory'})
    assert rendered.entity == graph
    assert set(rendered.files) == {'main.py'}
    assert declaration(rendered.text)[3] == rendered.manifest
    assert 'program = planner.prepare(world)' in rendered.text
    assert 'plan = planner.schedule(program)' in rendered.text
    assert parse(rendered.manifest, rendered.files).entity == rendered.entity


def test_each_tutorial_graph_can_be_drawn_and_reopened_as_python(tmp_path):
    import gzip
    import json
    import runpy
    from unittest.mock import patch
    from aps_app.projects.code import project_source
    from pathlib import Path
    from aps_app.projects.code.physical_sources import board_program
    from aps_app.projects.code.project_manifest import declared_paths
    from aps_app.projects.inputs.scenarios import SCENARIOS
    from planner.domain import MissionProject

    root = Path(__file__).resolve().parents[3]
    for scenario, (_, filename) in SCENARIOS.items():
        folder = (root / 'tutorials/scenarios' / filename).parent
        description = declaration((folder / 'main.py').read_text())[3]
        source = parse(description, {name:(folder/name).read_text() for name in declared_paths(description)})
        with gzip.open(root / 'tests/app/fixtures/benchmarks' / (scenario + '.json.gz')) as stream:
            snapshot = json.load(stream)['project']
        with patch.object(project_source, 'manifest', wraps=project_source.manifest) as validations:
            rendered = board_program(source.entity, source.bindings, read_input=snapshot['items'].__getitem__)
        assert validations.call_count == 1, scenario
        assert max(map(len, rendered.text.splitlines())) <= 120, scenario
        if scenario in ('S04', 'S05', 'S09'):
            code = rendered.files['world.py']
            assert "spacecraft='body'" in code and "roles=['carrier', 'receiver']" in code
        assert parse(rendered.manifest, rendered.files).entity == source.entity, scenario
        # The generated files must also run as ordinary Python in a copied directory.
        directory = tmp_path / scenario
        directory.mkdir()
        for name, content in rendered.files.items():
            (directory / name).write_text(content)
        module = runpy.run_path(str(directory / 'main.py'))
        import ast
        for path, symbol in [('main.py', 'run_experiment'), ('world.py', 'make_world')]:
            tree = ast.parse(rendered.files[path])
            assert [n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)] == [symbol]
        from planner.client.project_inputs import create_project
        reopened = create_project(module['run_experiment'])
        # A local study can read the checked plan, execution and downstream results in both workflows.
        from unittest.mock import MagicMock
        planner = MagicMock()
        outputs = module['run_experiment'](planner, reopened)
        assert isinstance(outputs, tuple) and outputs[:2] == (planner.check.return_value, planner.simulate.return_value), scenario
        if scenario != 'S05':
            assert outputs[3] is planner.infer.return_value
        assert isinstance(reopened, MissionProject)
        for name in source.bindings.values():
            assert reopened.get_item(name).to_dict() == snapshot['items'][name], (scenario, name)


def test_python_project_uses_its_own_declaration_without_json():
    from aps_app.projects.code import embedded
    from aps_app.projects.code.project_manifest import declared_paths
    text = """from planner.program_source import project_program
PROJECT_CODE = project_program("survey", inputs={"world": "dish", "reference": "control"},
    region="study", worlds={"world":"world", "reference":"reference_world"},
    dependencies=["telescope.py"], analysis="compare.py:compare", generator="screen")
"""
    files = {'main.py': text}
    desc = embedded.read_manifest(files, files.__getitem__)
    assert set(desc) == {'entrypoint', 'format_id', 'sections', 'dependencies', 'physical_worlds', 'generators'}
    assert desc['physical_worlds']['reference'] == 'reference_world'
    assert declared_paths(desc) == ['compare.py', 'main.py', 'reference_world.py', 'telescope.py', 'world.py']
    assert sorted(desc['generators']['screen']['files']) == declared_paths(desc)
    assert 'versions' not in desc['sections']['project']
    assert embedded.read_manifest({'main.py'}, lambda _: "print('no project')") is None


def test_unmarked_python_calls_are_the_board_and_the_executable_program():
    from aps_app.projects.code.embedded import read_manifest, check
    from aps_app.projects.code.project_source import patch
    from types import SimpleNamespace
    text = '''def run_experiment(planner, project):
    world = project.get_item("dish")
    # Keep my notes here.
    proposal = planner.prepare(world)
    checked = planner.check(proposal, seed=3)
    return checked
'''
    files = {'main.py': text, 'world.py': ''}
    description = read_manifest(files, files.__getitem__)
    assert description and description['physical_worlds'] == {'world': 'world'}
    parsed = parse(description, files)
    assert list(parsed.entity['steps']) == ['proposal', 'checked']
    graph = deepcopy(parsed.entity)
    graph['steps']['checked']['attributes']['seed'] = 7
    changed = patch(description, files, graph)
    assert changed.text == text.replace('seed=3', 'seed=7')
    check(changed.manifest, changed.files)
    scope = {}
    exec(changed.text, scope)
    result = scope['run_experiment'](SimpleNamespace(prepare=lambda x: x, check=lambda x, seed: (x, seed)),
                                     SimpleNamespace(get_item=lambda x: x))
    assert result == ('dish', 7)
    graph['name'] = 'edited'
    revision = patch(description, files, graph)
    assert declaration(revision.text)[3] == revision.manifest
    assert 'PROJECT_CODE' not in revision.text and '# aps:' not in revision.text


def test_exported_program_runs_with_the_users_local_science_files(tmp_path, monkeypatch):
    from runpy import run_path
    from aps_app.projects.inputs.scenarios import load
    from aps_app.projects.code.physical_sources import board_program
    from pathlib import Path
    from planner.domain.jobs import artifact_references

    _, snapshot, source = load('S03')
    program = board_program(source['entity'], source['bindings'], read_input=snapshot['project']['items'].__getitem__)
    for path, content in program.files.items():
        (tmp_path / path).write_text(content)
    code = run_path(str(tmp_path/'main.py'))
    seen = []
    def check_files(planner, project):
        assert planner.artifact_store is not None
        for ref in artifact_references(project.to_dict()):
            assert planner.artifact_store.artifact_path(project.name, ref).is_file()
            seen.append(ref.sha256)
        assert planner.run_directory.is_dir()
    from planner.client.project_inputs import run_local_experiment, create_project
    path = Path('build/aps/projects/model-inputs/models/ariadna/linux_p1550p2650.440t').resolve()
    run_local_experiment(create_project(code['run_experiment']), check_files, ephemeris=path, data_root=tmp_path/'data')
    assert set(seen) == {ref['sha256'] for ref in snapshot['files'].values()}
    assert 'graph_metadata=' not in program.text and 'profile=' not in program.text


def test_shared_instrument_is_inferred_from_world_use_without_generator():
    from aps_app.projects.code.embedded import read_manifest, check
    from aps_app.projects.code.physical_sources import board_program, source_inputs
    from tests.fixtures.sunshade import two_screens
    from planner.domain import EngineProfile, PipelineDefinition

    items = two_screens().to_dict()['items']
    graph = PipelineDefinition(name='shared', profile=EngineProfile(name='example'), steps={
        'program': dict(operation='prepare', obj='@world', attributes={}, after=[]),
        'baseline': dict(operation='prepare', obj='@reference', attributes={}, after=['program'])})
    files = board_program(graph.to_dict(), {'world':'screen-trial', 'reference':'screen-reference'},
                          read_input=items.__getitem__).files
    files['unrelated.py'] = 'raise RuntimeError()'
    description = read_manifest(files, files.__getitem__)
    assert description['dependencies'].count('telescope.py') == 1
    assert 'generators' not in description
    projected = parse(description, files)
    assert 'unrelated.py' not in projected.files
    check(description, projected.files)
    assert replace(projected.text, description) == projected.text
    models, _ = source_inputs(projected)
    assert set(models) == {'screen-trial', 'screen-reference', 'telescope-trial', 'telescope-reference'}


def test_import_decodes_each_executable_world_only_once(monkeypatch):
    from pathlib import Path
    from time import perf_counter
    from aps_app.projects.code import physical_sources as board
    from planner.client.project_inputs import create_project, load_experiment

    original = board.read_world_source
    calls = []

    def measured(*args, **kwargs):
        calls.append(args[0])
        return original(*args, **kwargs)

    monkeypatch.setattr(board, 'read_world_source', measured)
    elapsed = 0
    for folder in sorted(Path('tutorials/scenarios').glob('S0?')):
        files = {path: (folder / path).read_text() for path in ('main.py', 'world.py')}
        parsed = parse(declaration(files['main.py'])[3], files)
        started = perf_counter()
        models, _ = board.source_inputs(parsed)
        elapsed += perf_counter() - started
        assert models == create_project(load_experiment(folder / 'main.py')).to_dict()['items']
    print('Decoded nine worlds in', round(elapsed, 3), 'seconds')
    assert len(calls) == 9
