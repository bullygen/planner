"""Only the actual function body may define the computation, never incidental scripts."""

import pytest

from aps_app.projects.code.embedded import read_manifest
from aps_app.projects.code.project_source import parse
from planner.errors import PlannerError


@pytest.mark.parametrize('statement', [
    'if override: steps = planner.prepare(world)',
    'world = load_variant()',
    'steps = make_variant(world)',
    'steps = planner.prepare(make_variant(world))',
    'def change(): pass',
    'steps = planner.prepare(world) if override else None',
    'return planner.prepare(world)',
])
def test_calculation_rejects_non_projected_logic(statement):
    files = {'main.py': f"""from planner import experiment

@experiment('standalone')
def run_experiment(planner, project):
    world = project.get_item('example')
    {statement}
""", 'world.py': '', 'variants.py': 'raise RuntimeError("unrelated analysis")'}
    with pytest.raises(PlannerError, match='0947_PROJECT_SOURCE_INVALID'):
        parse(read_manifest(files, files.__getitem__), files)
