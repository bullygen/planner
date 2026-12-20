"""The board and a standalone program share the short planner declaration."""
from copy import deepcopy

import pytest
from planner.errors import PlannerError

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
    with pytest.raises(PlannerError, match='1270_SOURCE_GRAMMAR'):
        declaration(text)


def test_graph_created_on_board_uses_public_python_calls_with_the_same_graph():
    from planner.domain import PipelineDefinition
    from aps_app.projects.code.physical_sources import board_program
    graph = PipelineDefinition(name='board', steps={
        'program': {'operation':'prepare','obj':'@world','attributes':{},'after':[]},
        'plan': {'operation':'schedule','obj':'@program','attributes':{},'after':['program']}}).to_dict()
    rendered = board_program(graph, {'world':'observatory'})
    assert rendered.entity == {**graph, 'provenance': {'python_return':'plan'}}
    assert set(rendered.files) == {'main.py'}
    assert declaration(rendered.text)[3] == rendered.manifest
    assert 'program = planner.prepare(world)' in rendered.text
    assert 'plan = planner.schedule(program)' in rendered.text
    assert parse(rendered.manifest, rendered.files).entity == rendered.entity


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
    from aps_app.projects.code.embedded import read_manifest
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
    assert read_manifest(changed.files, changed.files.__getitem__) == changed.manifest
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
    from aps_app.projects.inputs.examples import load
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
    from aps_app.projects.code.embedded import read_manifest
    from aps_app.projects.code.physical_sources import board_program, source_inputs
    from tests.fixtures.sunshade import two_screens
    from planner.domain import PipelineDefinition

    items = two_screens().to_dict()['items']
    graph = PipelineDefinition(name='shared', steps={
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
    assert read_manifest(projected.files, projected.files.__getitem__) == description
    assert replace(projected.text, description) == projected.text
    models, _ = source_inputs(projected)
    assert set(models) == {'screen-trial', 'screen-reference', 'telescope-trial', 'telescope-reference'}


def test_experiment_return_is_part_of_the_board():
    from pathlib import Path
    from aps_app.projects.code.embedded import read_manifest
    from aps_app.projects.code.project_source import patch_parsed
    from aps_app.projects.code.physical_sources import board_program
    from aps_app.projects.inputs.examples import load

    folder = Path('tutorials/scenarios/S02')
    files = {path: (folder / path).read_text() for path in ('main.py', 'world.py')}
    original = files['main.py'].replace('world = project', 'scene = project').replace('prepare(world)', 'prepare(scene)')
    def read(result):
        files['main.py'] = original.replace('return check, execute, measure, estimate', 'return ' + result + '  # выход')
        return parse(read_manifest(files, files.__getitem__), files)
    from aps_app.projects.code.storage import parse_submission

    def submit(previous=None):
        document = {'manifest': read_manifest(files, files.__getitem__), 'files': files.copy()}
        return parse_submission('spectral-line', files['main.py'], document,
                                bindings={'scene': 'radiometer-world'}, original=previous)

    files['main.py'] = original
    previous = submit()
    assert submit(previous).entity == previous.entity
    _, data, _ = load('S02')
    for result, outputs in [('estimate','estimate'), ('estimate,',['estimate']),
                            ('measure, check, scene', ['measure', 'check', 'scene']), ('None', None)]:
        parsed = read(result)
        assert submit(previous).entity == parsed.entity
        assert parsed.bindings == {'scene':'radiometer-world'}
        assert parsed.entity['provenance']['python_return'] == outputs
        generated = board_program(parsed.entity, parsed.bindings, read_input=data['project']['items'].__getitem__)
        assert generated.entity == parsed.entity
        assert 'graph_metadata=' not in generated.text and 'make_project' not in generated.text
        changed = deepcopy(parsed.entity)
        changed['provenance']['python_return'] = ['execute', 'estimate']
        revised = patch_parsed(parsed, changed)
        assert revised.text == original.replace('return check, execute, measure, estimate', 'return execute, estimate  # выход')
    for bad in ['unknown', 'estimate.value', 'estimate, missing', 'work(estimate)']:
        with pytest.raises(PlannerError):
            read(bad)


PROGRAM = """
from planner import experiment

@experiment('test')
def run_experiment(planner, project):
    world = project.get_item('radiometer-world')
    program = planner.prepare(world)
    return program
"""


def test_static_worlds_bindings_and_external_files():
    text = PROGRAM.replace("@experiment('test')", """@experiment('survey', graph_metadata={'provenance': {'seed': 17}},
    worlds={'world':'world', 'reference':'reference_world'}, dependencies=['camera.py'])""").replace(
        "    program =", """    reference = project.get_item('old')
    corpus = project.get_item('measurements')
    program =""") + "\nraise AssertionError('Do not execute the module')\n"
    manifest = declaration(text)[3]
    assert manifest['dependencies'] == ['camera.py']
    assert manifest['physical_worlds'] == {'world':'world', 'reference':'reference_world'}
    assert manifest['sections']['program']['graph_metadata']['provenance'] == {'seed': 17}
    assert {k:v['entity'] for k,v in manifest['sections']['program']['inputs'].items()} == {'world': 'radiometer-world', 'reference': 'old', 'corpus': 'measurements'}


@pytest.mark.parametrize('modified', [
    PROGRAM.replace("get_item('radiometer-world')", 'get_item(get_name())'),
    PROGRAM.replace("'test'", 'dynamic_name()'),
    PROGRAM.replace("'test'", "'test', dependencies=['../external.py']"),
    PROGRAM.replace("'test'", "'test', worlds={'world':'../external'}"),
    PROGRAM.replace('return program', "world = project.get_item('other')\n    return program"),
    PROGRAM + PROGRAM,
])
def test_dynamic_or_conflicting_declarations_are_rejected(modified):
    with pytest.raises(PlannerError, match='1270_SOURCE_GRAMMAR|0944_PROJECT_MANIFEST_CONFLICT'):
        declaration(modified)


def test_no_implicit_variant_dependencies():
    assert declaration("value = run_path('fixture.py')") is None
    assert declaration(PROGRAM + '\nPROJECT_CODE = {}') is None
    assert 'dependencies' not in declaration(PROGRAM)[3]


def test_experiment_refuses_profile_outside_model_configuration():
    from planner.program_source import experiment
    with pytest.raises(TypeError):
        experiment("work", profile="unused")
