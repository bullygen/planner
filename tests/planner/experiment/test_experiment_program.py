"""One executable assignment is the input binding for the program and the board."""
from types import SimpleNamespace

import pytest

from planner.client.project_inputs import create_project, load_experiment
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
    path = tmp_path / 'main.py'
    path.write_text(PROGRAM)
    function = load_experiment(path)
    project = create_project(load_experiment('tutorials/scenarios/S02/main.py'))
    assert function(SimpleNamespace(prepare=lambda v: v), project) is project.get_item('radiometer-world')
    assert function.__experiment__['name'] == 'test'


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
