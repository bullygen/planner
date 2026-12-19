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
    from aps_app.projects.code.project_manifest import declared_paths, manifest
    graph = PipelineDefinition(name='board', profile=EngineProfile(name='selected'), steps={
        'program': {'operation':'prepare','obj':'@world','attributes':{},'after':[]},
        'plan': {'operation':'schedule','obj':'@program','attributes':{},'after':['program']}}).to_dict()
    rendered = board_program(graph, {'world':'observatory'})
    assert rendered.entity == graph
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
    from aps_app.projects.code.project_manifest import declared_paths, manifest
    from aps_app.projects.inputs.scenarios import SCENARIOS
    from planner.domain import MissionProject

    root = Path(__file__).resolve().parents[3]
    for scenario, (_, filename) in SCENARIOS.items():
        folder = (root / 'tutorials/scenarios' / filename).parent
        description = manifest((folder / 'aps-project.json').read_text())
        source = parse(description, {name:(folder/name).read_text() for name in declared_paths(description)})
        with gzip.open(root / 'src/app/backend/projects/scenario_inputs' / (scenario + '.json.gz')) as stream:
            snapshot = json.load(stream)['project']
        with patch.object(project_source, 'manifest', wraps=project_source.manifest) as validations:
            rendered = board_program(source.entity, source.bindings, read_input=snapshot['items'].__getitem__)
        assert validations.call_count == 1, scenario
        if scenario in ('S04', 'S05', 'S09'):
            code = rendered.files['world.py']
            assert "spacecraft='body'" in code and "roles=['carrier', 'receiver']" in code
        assert parse(rendered.manifest, rendered.files).entity == source.entity, scenario
        # The generated files must also run as ordinary Python in a copied directory.
        directory = tmp_path / scenario
        directory.mkdir()
        for name, content in rendered.files.items():
            (directory / name).write_text(content)
        reopened = runpy.run_path(str(directory / 'main.py'))['make_project']()
        assert isinstance(reopened, MissionProject)
        for name in source.bindings.values():
            assert reopened.get_item(name).to_dict() == snapshot['items'][name], (scenario, name)
