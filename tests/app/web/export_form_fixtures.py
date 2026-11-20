"""Synthetic complete inputs for comparing published schemas and the browser.

Only construct inputs from existing app test fixtures; no simulator is called.
Use an installed planner consumer under local_check, never src/planner.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from jsonschema import Draft202012Validator

from planner import MissionPlanner
from planner.domain import MissionProject
from tests.app.antenna.input_form_cases import custom_network
from tests.app.antenna.system_program_cases import observing_system
from tests.app.spacecraft.input_form_cases import physical_inputs


def main():
    with MissionPlanner(MissionProject(name='form-parity')) as planner:
        catalogue = planner.get_catalogue()
    body, ground, system, _ = physical_inputs()
    cases = [{'id': 'input:' + name, 'data': value} for name, value in (
        ('antennaarray', custom_network(catalogue)), ('spacecraft_model', body), ('antenna_model', ground))]
    for case in cases:
        Draft202012Validator(catalogue['input_forms'][case['id'][6:]]['schema']).validate(case['data'])
    system_planner, model_input, linked = observing_system()
    linked = linked.to_dict()
    linked['provenance'] = {'input_form': 'experiment_system'}
    linked['data']['state_conditions'] = [{'name': 'pointing', 'component_id': 'antenna-0',
        'goal_ids': ['common-first'], 'phase': 'precondition', 'state_source': 'antenna_station',
        'expression': {'kind': 'threshold', 'field': 'el_deg', 'operator': '>=', 'value': 5, 'unit': 'deg'}}]
    linked['data']['optimization'] = {'engine': 'nsga', 'mode': 'pareto', 'parameters': {},
        'variables': [{'name': 'duration', 'kind': 'parameter',
            'targets': [{'path': ['observations', 0, 'duration_s']}], 'bounds': [10, 25]}]}
    Draft202012Validator(catalogue['input_forms']['experiment_system']['schema']).validate(linked)
    target = Path(sys.argv[1])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({'cases': cases, 'system': system.to_dict(), 'linked_system': linked,
        'model_input': model_input.to_dict()}, ensure_ascii=False, indent=2) + '\n')
    system_planner.close()
    print(json.dumps({'cases': [case['id'] for case in cases], 'status': 'PASS', 'models_executed': False}))


if __name__ == '__main__':
    main()
