"""Run the downloaded project as ordinary Python and check the queued measurements."""

import hashlib
from importlib.util import find_spec
import json
import math
from pathlib import Path
import runpy
import sys
import time

import planner
from planner import MissionPlanner


def read(path):
    return json.loads(path.read_text())


def same(local, remote):
    if isinstance(local, float):
        assert math.isclose(local, remote, rel_tol=1e-12, abs_tol=1e-12), (local, remote)
    elif isinstance(local, dict):
        assert local.keys() == remote.keys()
        for key in local:
            same(local[key], remote[key])
    elif isinstance(local, list):
        assert len(local) == len(remote)
        for left, right in zip(local, remote, strict=True):
            same(left, right)
    else:
        assert local == remote, (local, remote)


def main(output):
    assert Path(planner.__file__).resolve().is_relative_to(Path(sys.prefix))
    assert find_spec('aps_app') is None
    submitted = read(output / 'sdk-pipeline.json')
    job = submitted['job']
    source = output / 'sdk-source/main.py'
    assert hashlib.sha256(source.read_bytes()).hexdigest() == submitted['source_hash']
    module = runpy.run_path(str(source))
    project = module['build_project']()
    started = time.monotonic()
    with MissionPlanner(project, journal_path=output / 'sdk-local-journal.json') as engine:
        execution, products = module['run_experiment'](engine, project)
        analysis = module['analyze_results'](execution, products)
        assert analysis['mechanical_success'] and analysis['executed_actions'] == 1
        assert analysis['synthetic'] and not analysis['hardware_certified']
        elapsed = time.monotonic() - started
    run = output / 'data/projects' / job['project_id'] / 'runs' / job['job_id']
    items = read(run / 'output-project.json')['items']
    result = read(output / 'sdk-result.json')
    steps = result['result']['data']['steps']
    assert all(step['status'] == 'COMPLETE' for step in steps.values()) and len(steps) == 9
    objects = {name: items[steps[name]['output']['name']] for name in ['plan', 'execute', 'measure_a', 'infer_a', 'measure_b', 'infer_b']}
    output_execution = execution.to_dict()
    same(output_execution['executed_actions'], objects['execute']['executed_actions'])
    same(output_execution['final_state'], objects['execute']['final_state'])
    assert objects['plan']['actions'][0]['duration_s'] == output_execution['executed_actions'][0]['duration_s'] == 25
    assert [p['instrument_id'] for p in products] == ['receiver_a', 'receiver_b']
    scalars = {(row['step'], row['path']): row['value'] for row in read(output / 'sdk-values.json')}
    for local, suffix, seed in zip(products, ('a', 'b'), (17, 23), strict=True):
        measure, infer = 'measure_' + suffix, 'infer_' + suffix
        dataset, science = objects[measure], objects[infer]
        same(local['records'], dataset['records'])
        same(local['metrics'], science['metrics'])
        same(local['units'], science['metric_units'])
        assert local['measurement_origin']['seed'] == dataset['provenance']['instrument_measurement']['seed'] == seed
        for field, value in local['records'][0].items():
            same(value, scalars[measure, '/records/0/' + field])
        for field in ('flux', 'flux_sigma'):
            same(local['metrics'][field], scalars[infer, '/metrics/' + field])
            assert local['units'][field] == scalars[infer, '/metric_units/' + field] == 'Jy'
    assert items['user-program']['data']['observations'][0]['duration_s'] == 20
    assert items['sdk-world']['data']['observations'][0]['duration_s'] == 25
    files = {}
    for name in ('input-project.json', 'output-project.json', 'journal.json', 'manifest.json', 'request.json'):
        files[name] = hashlib.sha256((run / name).read_bytes()).hexdigest()
    assert files['journal.json'] == result['manifest']['journal_sha256']
    receipt = {'status': 'PASS', 'planner': planner.__file__, 'app_installed': False, 'job': job,
               'source_sha256': submitted['source_hash'], 'elapsed_local_computation_s': elapsed,
               'source_map_nodes': list(submitted['source_map']), 'analysis': analysis,
               'remote_files_sha256': files, 'compared_scalars': len(scalars),
               'relative_and_absolute_float_tolerance': 1e-12, 'scientific_acceptance': False, 'target_server': False}
    (output / 'sdk-parity.json').write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + '\n')
    print(json.dumps({'status': 'PASS', 'job': job['job_id'], 'scalars': len(scalars), 'elapsed_s': elapsed}))


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve())
