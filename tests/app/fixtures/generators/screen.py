"""A parameterized generator using the current screen world and its native geometry."""
from planner.client.project_inputs import apply_input_versions
from planner.domain import MissionProject
from planner.presets.radiometer import configure_screen
from planner.program_source import object_name, project_program, surface_coordinate
from planner.world_source import load_world_project, rename_references


def screen_position():
    # aps:parameter right_y_m
    center_y_m = 4.0  # Координата центра правой секции в связанной системе корпуса.
    return center_y_m


def trial_names():
    # aps:parameter telescope_version
    telescope = "telescope-trial"
    # aps:parameter world_version
    world = "screen-trial"
    return telescope, world


def make_project(*, right_y_m=None, compact=False):
    project = MissionProject(name='screens')
    y = screen_position() if right_y_m is None else right_y_m
    for (model_name, world_name), offset in [(trial_names(), y), (('telescope-reference', 'screen-reference'), 2.)]:
        sample = load_world_project('tutorials/scenarios/S08/main.py')
        configure_screen(sample, right_y_m=offset, compact=compact)
        telescope = sample.get_item('telescope-trial').clone()
        world = sample.get_item('screen-trial').clone()
        rename_references(world.data, {telescope.name: model_name})
        telescope.name, world.name = model_name, world_name
        project.add_item(telescope)
        project.add_item(world)
    return apply_input_versions(project, INPUT_VERSIONS)


INPUT_VERSIONS = {}
PROJECT_CODE = project_program(
    'screens', inputs={'world':'screen-trial', 'reference':'screen-reference'}, generator='screen',
    parameters={
        'right_y_m': surface_coordinate('screen_position', model='telescope', polygon=1, axis='y', title='Координата Y'),
        'telescope_version': object_name('trial_names', 'telescope', title='Название аппарата'),
        'world_version': object_name('trial_names', 'world', title='Название мира'),
    },
)


def run_experiment(planner, project):
    world = project.get_item("screen-trial")
    reference = project.get_item("screen-reference")
    trial = planner.prepare(world)
    baseline = planner.prepare(reference)
    return trial, baseline


def main():
    return make_project()
