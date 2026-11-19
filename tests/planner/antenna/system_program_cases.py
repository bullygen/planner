"""Общая программа отличается от прежней цели подготовленного входа сети."""
from copy import deepcopy

from tests.planner.experiment.binding_cases import prepared

from planner.plugins.experiment.experiment_system import system_product


def observing_system():
    planner, source, original = prepared()
    value = deepcopy(original.data)
    participants = [item['id'] for item in value['components'] if 'carrier' in item['roles']]
    for item in value['components']:
        if item['id'] in participants:
            item['roles'].append('instrument')
    value['observations'] = [
        {'id':'common-first','target_id':'source','instrument_ids':participants,
         'window_s':[60.,90.],'duration_s':20.},
        {'id':'common-second','target_id':'source','instrument_ids':participants,
         'window_s':[120.,155.],'duration_s':30.},
    ]
    system = system_product('common-program', value)
    planner.project.add_item(system)
    return planner, source, system

__test__ = False
