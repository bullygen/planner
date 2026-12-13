"""State-field plumbing only: this is not a sunshield generator or physics gate."""

from copy import deepcopy

from planner.plugins.experiment.design.variables import normalize_variables, variant_definition
from planner.storage.local_project_store import digest


def test_design_variable_can_change_physical_input_while_program_stays_fixed():
    system = {'observations': [{'id': 'fixed-scan', 'duration_s': 20., 'window_s': [0., 100.]}]}
    inputs = {'craft': {'scenario': {'config': {'geometry': {'shape_parameters': {'width_m': 1.}}}}}}
    original = deepcopy(inputs)
    variables = normalize_variables(system, inputs, [{'name': 'width', 'bounds': [1., 2.], 'step': .25,
        'targets': [{'input_ref': 'craft', 'path': ['scenario', 'config', 'geometry', 'shape_parameters', 'width_m']}]}])
    definition, snapshots, values = variant_definition(system, inputs, variables, {'width': 1.5})
    assert definition == system
    assert values == {'width': 1.5}
    assert snapshots['craft']['scenario']['config']['geometry']['shape_parameters']['width_m'] == 1.5
    assert digest(snapshots) != digest(inputs)
    assert inputs == original
