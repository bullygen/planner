"""One executable assignment is the input binding for the program and the board."""
from types import SimpleNamespace

import pytest

from planner import program_source as source
from planner.client.project_inputs import program_inputs, create_project, load_experiment
from planner.errors import PlannerError


PROGRAM = """
from planner import experiment

@experiment('test')
def run_experiment(planner, project):
    world = project.get_item('radiometer-world')
    program = planner.prepare(world)
    return program
"""


def test_ordinary_calls_and_optional_name(tmp_path):
    text = PROGRAM.replace("@experiment('test')", '')
    expected = source.experiment_program(text)
    assert expected['entrypoint'] == 'main.py:run_experiment'
    assert set(expected['sections']) == {'program'}
    assert expected['physical_worlds'] == {'world': 'world'}
    assert source.experiment_program('PROJECT_CODE = {}\n' + PROGRAM) is None
    path = tmp_path / 'main.py'
    path.write_text(PROGRAM)
    function = load_experiment(path)
    project = create_project(load_experiment('tutorials/scenarios/S02/main.py'))
    assert function(SimpleNamespace(prepare=lambda v: v), project) is project.get_item('radiometer-world')
    assert source.program_bindings(function) == source.program_bindings(expected) == {'world': 'radiometer-world'}
    assert program_inputs(project, function, name='test').to_dict() == program_inputs(project, expected, name='test').to_dict()


def test_static_worlds_bindings_and_external_files():
    text = PROGRAM.replace("@experiment('test')", """@experiment('survey', profile={'seed': 17},
    worlds={'world':'world', 'reference':'reference_world'}, dependencies=['camera.py'])""").replace(
        "    program =", """    reference = project.get_item('old')
    corpus = project.get_item('measurements')
    program =""") + "\nraise AssertionError('Do not execute the module')\n"
    manifest = source.experiment_program(text)
    assert manifest['dependencies'] == ['camera.py']
    assert manifest['physical_worlds'] == {'world':'world', 'reference':'reference_world'}
    assert manifest['sections']['program']['profile'] == {'seed': 17}
    assert source.program_bindings(manifest) == {'world': 'radiometer-world', 'reference': 'old', 'corpus': 'measurements'}


@pytest.mark.parametrize('modified', [
    PROGRAM.replace("get_item('radiometer-world')", 'get_item(get_name())'),
    PROGRAM.replace("'test'", 'dynamic_name()'),
    PROGRAM.replace("'test'", "'test', dependencies=['../external.py']"),
    PROGRAM.replace("'test'", "'test', worlds={'world':'../external'}"),
    PROGRAM.replace('return program', "world = project.get_item('other')\n    return program"),
    PROGRAM + PROGRAM,
])
def test_dynamic_or_conflicting_declarations_are_rejected(modified):
    with pytest.raises(PlannerError, match='PROJECT_MANIFEST_CONFLICT'):
        source.experiment_program(modified)


def test_no_implicit_variant_dependencies():
    assert source.experiment_program("value = run_path('fixture.py')") is None
    assert source.experiment_program(PROGRAM + '\nPROJECT_CODE = {}') is None
    assert 'dependencies' not in source.experiment_program(PROGRAM)


def test_named_run_reuses_only_the_same_inputs(tmp_path):
    from planner.client.project_inputs import run_local_experiment
    from planner.storage.local_project_store import ProjectStore

    def calculate(planner, project):
        return project.get_item('radiometer-world')

    def inputs():
        return create_project(load_experiment('tutorials/scenarios/S02/main.py'))

    project = inputs()
    options = dict(data_root=tmp_path, project_id='retry')
    item = run_local_experiment(project, calculate, **options)
    assert project.get_item(item.name) is item
    assert run_local_experiment(inputs(), calculate, **options).fingerprint() == item.fingerprint()
    changed = inputs()
    changed.get_item(item.name).data['description'] = 'another world'
    with pytest.raises(PlannerError, match='SOURCE_INPUT_CONFLICT'):
        run_local_experiment(changed, calculate, **options)
    assert ProjectStore(tmp_path).open('retry').get_item(item.name).fingerprint() == item.fingerprint()


def test_single_world_can_use_a_local_variable_name():
    text = PROGRAM.replace('world =', 'scene =').replace('prepare(world)', 'prepare(scene)')
    assert source.experiment_program(text)['physical_worlds'] == {'scene': 'world'}
