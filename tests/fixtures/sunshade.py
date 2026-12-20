"""Generate two independent worlds to exercise sharing optional model declarations."""

from planner.world_source import load_world_project


def two_screens(y=4.):
    project = load_world_project('tutorials/scenarios/S08/main.py')
    project.get_item('telescope-trial').snapshot.config['soap_payload']['geometry']['polygons']['parameters'][1]['position'][1] = y
    telescope = project.get_item('telescope-trial').clone()
    telescope.name = 'telescope-reference'
    telescope.snapshot.config['soap_payload']['geometry']['polygons']['parameters'][1]['position'][1] = 2.
    reference = project.get_item('screen-trial').clone()
    reference.name = 'screen-reference'
    reference.data.pop('optimization')
    for row in reference.data['model_bindings']:
        row['input_ref'] = telescope.name
    project.add_item(telescope)
    project.add_item(reference)
    return project
