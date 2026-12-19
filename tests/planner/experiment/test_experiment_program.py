"""One executable assignment is the input binding for preparation and for the board."""

import json
from runpy import run_path
import sys

import pytest

from planner import program_source as source
from planner.client.project_inputs import program_inputs, run_program
from planner.errors import PlannerError
from planner.world_source import run_world_program


PROGRAM = '''
from planner.program_source import experiment

def make_project():
    return load_world_project(__file__, 'world.py')

def run_experiment(planner, project):
    world = project.get_item('radiometer-world')
    return planner.prepare(world)

def main():
    return 17
'''


def test_optional_decorator_and_ordinary_calls(tmp_path):
    expected = source.project_program('experiment', inputs='radiometer-world', worlds=True, region='calculation')
    assert source.experiment_program(PROGRAM) == expected
    assert source.experiment_program('PROJECT_CODE = {}\n' + PROGRAM) is None
    assert source.experiment_program(PROGRAM.replace('def main', 'def start')) is None
    path = tmp_path / 'main.py'
    path.write_text(PROGRAM.replace('def run_experiment', "@experiment('test')\ndef run_experiment"))
    module = run_path(str(path))
    project = run_path('tutorials/scenarios/S02/main.py')['make_project']()
    planner = type('Planner', (), {'prepare': lambda self, v: v})()
    function = module['run_experiment']
    assert function(planner, project) is project.get_item('radiometer-world')
    assert source.program_bindings(function) == source.program_bindings(expected) == {'world': 'radiometer-world'}
    assert program_inputs(project, function, name='test').to_dict() == program_inputs(project, expected, name='test').to_dict()
    assert run_world_program(module['main'], module['make_project'], function) == 17


def test_static_worlds_bindings_and_external_files():
    text = PROGRAM.replace("'world.py'", "'reference_world.py', 'world.py'").replace(
        'def run_experiment', """@experiment('survey', profile={'seed': 17}, graph_metadata={'isactive': True},
            dependencies=['camera.py'])
def run_experiment""").replace("    return planner.prepare(world)", """    reference = project.get_item('old')
    corpus = project.get_item('measurements')
    return planner.prepare(world)""") + """
variants = run_path(str(Path(__file__).with_name('variants.py')))
compare = run_path(str(Path(__file__).with_name('compare.py')))['compare']
raise AssertionError('Do not execute the module')

if __name__ == '__main__':
    run_world_program(main, make_project, run_experiment, generator='test-camera')
"""
    assert source.experiment_program(text) == source.project_program(
        'survey', inputs={'world': 'radiometer-world', 'reference': 'old', 'corpus': 'measurements'},
        profile={'seed': 17}, graph_metadata={'isactive': True}, region='calculation',
        worlds={'world': 'world', 'reference': 'reference_world'}, dependencies=['camera.py', 'variants.py'],
        analysis='compare.py:compare', generator='test-camera')


@pytest.mark.parametrize('modified', [
    PROGRAM.replace("get_item('radiometer-world')", 'get_item(get_name())'),
    PROGRAM.replace('def run_experiment', '@experiment(dynamic_name())\ndef run_experiment'),
    PROGRAM.replace('def run_experiment', "@experiment('test', dependencies=['../external.py'])\ndef run_experiment"),
    PROGRAM.replace('return planner.prepare', "world = project.get_item('other')\n    return planner.prepare"),
])
def test_dynamic_or_conflicting_declarations_are_rejected(modified):
    with pytest.raises(PlannerError, match='PROJECT_MANIFEST_CONFLICT'):
        source.experiment_program(modified)


@pytest.mark.parametrize('runner', [run_program, run_world_program])
def test_preparation_does_not_invoke_the_experiment(tmp_path, monkeypatch, runner):
    def run_experiment(planner, project):
        world = project.get_item('radiometer-world')
        raise AssertionError('only the bindings should be read')

    def main():
        raise AssertionError('should run the preparation path')

    make_project = run_path('tutorials/scenarios/S02/main.py')['make_project']
    path = tmp_path / 'bindings.json'
    context = tmp_path / 'context.json'
    context.write_text(json.dumps({'argv': ['--prepare-inputs'], 'outputs': {'project': str(path)}}))
    monkeypatch.setattr(sys, 'argv', ['main.py', '--prepare-inputs'])
    monkeypatch.setenv('APS_SCRIPT_CONTEXT', str(context))
    runner(main, make_project, run_experiment, **({'generator': 'example'} if runner is run_world_program else {}))
    assert json.loads(path.read_text())['bindings'] == {'world': 'radiometer-world'}


def test_ignore_unrelated_modules_declarations_and_generator_helpers():
    other = "value = run_path('fixture.py')\n"
    assert source.experiment_program(other) is None
    assert source.experiment_program(other + PROGRAM + '\nPROJECT_CODE = {}') is None
    helper = """
def extra():
    run_world_program(main, make_project, run_experiment, generator='other-program')
"""
    assert source.experiment_program(PROGRAM + helper) == source.experiment_program(PROGRAM)


def test_world_filename_collisions_and_inputs_without_world():
    named = PROGRAM.replace("'world.py'", "'world_world_world.py'")
    assert source.experiment_program(named)['physical_worlds'] == {'world': 'world_world_world'}
    simple = PROGRAM.replace("load_world_project(__file__, 'world.py')", 'MissionProject()')
    bare = source.experiment_program(simple)
    assert 'versions' not in bare['sections']['project'] and 'physical_worlds' not in bare
    declared = source.experiment_program('INPUT_VERSIONS = {}\n' + simple)
    assert declared['sections']['project']['versions'] == 'INPUT_VERSIONS'
