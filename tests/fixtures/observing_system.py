"""Подготовленные входы и состав для проверок привязки; физика не запускается."""
from copy import deepcopy

from planner import MissionPlanner
from planner.domain import MissionProject
from planner.plugins.experiment.experiment_system import SYSTEM_FORMAT, system_product
from tests.fixtures.antenna import demo_intent


def prepared():
    source = demo_intent(scan_count=1)
    source.name = 'network-input'
    project = MissionProject(name='binding-project')
    project.add_item(source)
    source = project.get_item(source.name)
    components = [{'id': f'antenna-{i}', 'title': f'Антенна {i}', 'kind': 'antenna', 'roles': ['carrier']}
                  for i in range(len(source.snapshot.config['stations']))]
    bindings = [{'component_id': component['id'], 'input_ref': source.name, 'object_id': 'station:'+station['station_id']}
                for component,station in zip(components,source.snapshot.config['stations'],strict=True)]
    components.append({'id':'source','title':'Источник','kind':'sky_source','roles':['target']})
    bindings.append({'component_id':'source','input_ref':source.name,
                     'object_id':'source:'+source.snapshot.config['sources'][0]['source_id']})
    value = {'schema_version':SYSTEM_FORMAT, 'system_id':'network',
        'epoch_utc':source.snapshot.epoch_utc, 'horizon_s':source.snapshot.horizon_s,
        'components':components,'mounts':[],'connections':[],'observations':[],'transfers':[],
        'model_bindings':bindings}
    product = system_product('system', value)
    project.add_item(product)
    return MissionPlanner(project), source, product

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

def order(before, after, *, soft=False, **gap):
    expression = {"kind": "precedence", "before": before, "after": after, **gap}
    if soft:
        expression["unsatisfied_suitability"] = 0.25
    return {
        "name": "order",
        "kind": "soft" if soft else "hard",
        "expression": expression,
        "units": {"suitability": "1"} if soft else {},
    }


def preference(goal, source, *, suitability=False):
    expression = {"kind": "suitability" if suitability else "formula", "goal_ids": [goal], "source": source}
    if not suitability:
        expression["unsatisfied_suitability"] = 0.25
    return {"name": "preferred", "kind": "soft", "expression": expression, "units": {"suitability": "1"}}


def saved_definition(system):
    value = system.to_dict()
    value["name"] = "search-from-form"
    value["data"]["optimization"] = {
        "variables": [
            {
                "name": "Длительность",
                "bounds": [20.0, 25.0],
                "step": 5.0,
                "targets": [{"path": ["observations", 0, "duration_s"]}],
            }
        ],
        "parameters": {"generations": 1, "population": 4},
        "repair_limit": 0,
    }
    return value


def delivery_network(*, pair=False, rounds=1):
    """Настоящие входы одной линии связи или двух аппаратов с общим приёмником."""
    from pathlib import Path
    from runpy import run_path
    from planner.presets.tracking import delivery_order

    lessons = Path(__file__).resolve().parents[2] / 'tutorials'
    if pair:
        project = run_path(str(lessons / 'scenarios/S05/variants.py'))['make_variant'](rounds=rounds)
        return MissionPlanner(project), project.get_item('two-spacecraft')
    planner, world = run_path(str(lessons / 'workflows/09_multistation_delivery.py'))['make_downlink_system']()
    world.data['constraints'] = delivery_order(world.data)
    return planner, world
