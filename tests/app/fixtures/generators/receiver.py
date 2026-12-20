"""A user generator that edits individual measurements of the current S02 world."""
from planner.client.project_inputs import apply_input_versions
from planner.domain import MissionProject
from planner.domain.collection_overrides import apply_record_overrides
from planner.program_source import instrument_title, object_name, observation_times, project_program, radiometer_sefd
from planner.world_source import load_world_project, rename_references

SOURCE = 'tutorials/scenarios/S02/main.py'


def receiver_setup():
    # aps:parameter receiver-title
    title = "Спектральный радиометр GP3"
    # aps:parameter receiver-sefd
    sefd_jy = 1000.0
    return title, sefd_jy


def model_names():
    # aps:parameter spacecraft-version
    physical = "spacecraft-demo"
    # aps:parameter world-version
    world = "radiometer-world"
    return physical, world


def make_observations():
    return load_world_project(SOURCE).get_item('radiometer-world').data['observations']


def observation_edits():
    # aps:parameter scan-edits
    edits = []
    return edits


def make_project():
    sample = load_world_project(SOURCE)
    model = sample.get_item('spacecraft-demo').clone()
    world = sample.get_item('radiometer-world').clone()
    title, sefd = receiver_setup()
    config = model.scenario.config
    config['system_instruments']['radiometer']['title'] = title
    rows = config['science']['radiometer']['parameter_registry']['parameters']
    next(row for row in rows if row['parameter_id']=='sefd')['value'] = sefd
    next(row for row in world.data['components'] if row['id']=='radiometer')['title'] = title
    world.data['observations'] = apply_record_overrides(world.data['observations'], observation_edits())
    model.name, world.name = model_names()
    rename_references(world.data, {'spacecraft-demo': model.name})
    project = MissionProject(name='experiment')
    project.add_item(model)
    project.add_item(world)
    return apply_input_versions(project, INPUT_VERSIONS)


INPUT_VERSIONS = {}
PROJECT_CODE = project_program(
    'spectral-line', inputs='radiometer-world', observations='radiometer-world', generator='radiometer',
    parameters={
        'spacecraft-version': object_name('model_names', 'physical', title='Название аппарата'),
        'world-version': object_name('model_names', 'world', title='Название программы'),
        'receiver-title': instrument_title('receiver_setup', 'radiometer'),
        'receiver-sefd': radiometer_sefd('receiver_setup'),
        'scan-edits': observation_times('observation_edits'),
    },
)


def run_experiment(planner, project):
    world = project.get_item('radiometer-world')
    session = planner.prepare(world)
    return session


def main():
    return make_project()
