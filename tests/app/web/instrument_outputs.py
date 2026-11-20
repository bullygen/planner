"""Inspect the browser fixture's actual persisted results without running L3/L4."""

import json
import math
import sys
from pathlib import Path

import planner as package
from planner import MissionPlanner
from planner.storage.local_project_store import ProjectStore

root = Path(sys.argv[1])
receipt = json.loads((root / 'result.json').read_text())
project_id = receipt['manifest']['provenance']['experiment_revision']['project_id']
store = ProjectStore(root / 'data')
project = store.open(project_id)
with MissionPlanner(project, artifact_store=store) as planner:
    steps = receipt['result']['data']['steps']
    execution = planner.materialize(project.get_item(steps['execute']['output']['name']))
    assert execution.success and len(execution.final_state) == 1 and len(execution.executed_actions) == 1
    products = []
    for suffix, seed in [('a', 19), ('b', 23)]:
        data = planner.materialize(project.get_item(steps['measure_' + suffix]['output']['name']))
        science = planner.materialize(project.get_item(steps['infer_' + suffix]['output']['name']))
        origin = data.provenance['instrument_measurement']
        assert origin['instrument_id'] == 'receiver_' + suffix and origin['seed'] == seed
        assert origin['source_execution_hash'] == execution.fingerprint() and origin['physical_reexecution'] is False
        assert len(data.records) == 1 and data.records[0]['instrument_id'] == 'receiver_' + suffix
        assert science.metric_units['flux'] == 'Jy'
        assert math.isclose(science.metrics['flux'], data.records[0]['flux_jy'], rel_tol=1e-13, abs_tol=1e-13)
        products.append({'dataset': data.to_dict(), 'science': science.to_dict()})
    assert products[1]['dataset']['records'][0]['sigma_jy'] == 2 * products[0]['dataset']['records'][0]['sigma_jy']
    assert 'simulate' not in planner.metrics.snapshot()
    result = {'status': 'PASS', 'planner': package.__file__, 'carrier_states': len(execution.final_state),
              'executed_actions': len(execution.executed_actions), 'products': products,
              'new_model_calls': 0, 'scientific_acceptance': False, 'target_acceptance': False}
    (root / 'persisted-products.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'status': 'PASS', 'carrier_states': 1, 'datasets': len(products), 'new_model_calls': 0}))
