"""Подготовленные входы и состав для проверок привязки; физика не запускается."""
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject
from mission_planner.plugins.experiment.experiment_system import SYSTEM_FORMAT, system_product
from mission_planner.scenarios.antenna.antennaarray import demo_intent


def prepared():
    source = demo_intent(scan_count=1)
    source.name = 'network-input'
    project = MissionProject(name='binding-project')
    project.add_item(source)
    source = project.get_item(source.name)
    components = [{'id': f'antenna-{i}', 'title': f'Антенна {i}', 'kind': 'antenna', 'roles': ['carrier']}
                  for i in range(len(source.scenario.config['stations']))]
    bindings = [{'component_id': component['id'], 'input_ref': source.name, 'object_id': 'station:'+station['station_id']}
                for component,station in zip(components,source.scenario.config['stations'],strict=True)]
    components.append({'id':'source','title':'Источник','kind':'sky_source','roles':['target']})
    bindings.append({'component_id':'source','input_ref':source.name,
                     'object_id':'source:'+source.scenario.config['sources'][0]['source_id']})
    value = {'schema_version':SYSTEM_FORMAT, 'system_id':'network',
        'epoch_utc':source.scenario.epoch_utc, 'horizon_s':source.scenario.horizon_s,
        'components':components,'mounts':[],'connections':[],'observations':[],'transfers':[],
        'model_bindings':bindings}
    product = system_product('system', value)
    project.add_item(product)
    return MissionPlanner(project), source, product

