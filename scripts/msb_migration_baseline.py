"""Capture public operation metadata and numerical tutorial outputs before/after migration.

Run sequentially through local_check; --tutorial is required for the tutorial
cases. The semantic projection deliberately excludes code hashes, generated
result names and timing measurements, but retains actions, physical telemetry,
units, objectives, feasibility and scientific estimates. Full results are also
saved for inspection. No baseline is overwritten implicitly.
"""

import argparse
import hashlib
import json
import runpy
import traceback
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TUTORIALS = {
    'l1': 'optimization/07_external_optimizer.py',
    'l2': 'optimization/08_external_scheduler.py',
    'l3': 'mechanics/01_mujoco_example.py',
    'l4': 'antenna/16_external_spectrum.py',
    'training': 'antenna/15_external_ppo.py',
    'workflow': 'scenarios/12_science_workflow.py',
    'soap': 'spacecraft/soap/03_run_propagation.py',
    'ariadna': 'astrometry/02_eop_example.py',
}


def identity(value):
    """Canonical content hash, with nonfinite numbers rejected."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    allow_nan=False, separators=(',', ':')).encode()).hexdigest()


def evaluation_values(result):
    """Preserve observable calculation values independently of implementation identity."""
    raw = result if isinstance(result, dict) else result.to_dict()
    values = {key: raw[key] for key in ('feasible', 'objectives', 'objective_units', 'objective_uncertainty')}
    values['schedule'] = {key: raw['schedule'][key] for key in ('status', 'actions', 'violations')}
    for kind, fields in {
        'twin': ('success', 'executed_actions', 'telemetry', 'telemetry_units', 'final_state',
                 'feedback', 'metrics', 'metric_units', 'fidelity', 'applicability'),
        'science': ('metrics', 'metric_units', 'inference', 'fidelity', 'applicability'),
    }.items():
        source = raw.get(kind)
        values[kind] = None if source is None else {key: source[key] for key in fields if key in source}
    return values


def capture(case, directory):
    """Execute the same standalone public Python examples used by authors of providers."""
    if case == 'catalogue':
        from aps_app.jobs.job_manager import JobManager
        from planner import MissionPlanner
        from planner.domain import MissionProject
        planner = MissionPlanner(MissionProject(name='contract-baseline'))
        catalogue = planner.get_catalogue()
        if 'public_operations' in catalogue:
            rows = list(catalogue['public_operations'].values())
            return {'matrix': rows, 'catalogue': catalogue}, rows
        rows = []
        for name, operation in catalogue['operations'].items():
            rows.append({'id': name, 'route': name, 'metadata': operation,
                         'runtime': 'trainer' if name in JobManager.TRAINING_OPERATIONS else
                         'worker' if name in JobManager.HEAVY_OPERATIONS else 'interactive',
                         'interfaces': ['Python', 'CLI', 'HTTP', 'MSB pipeline'],
                         'declared_schema': None})
        for plugin in planner.registry.application_plugins():
            for task in plugin.tasks:
                rows.append({'id': task.TASK, 'route': 'run_task', 'provider': plugin.name,
                             'metadata': catalogue['tasks'][task.TASK],
                             'runtime': task.EXECUTION_KIND,
                             'interfaces': ['Python', 'CLI', 'HTTP', 'MSB pipeline'],
                             'declared_schema': None})
        return {'matrix': rows, 'catalogue': catalogue}, rows
    module = runpy.run_path(str(ROOT / 'tutorials' / TUTORIALS[case]))
    if case == 'soap':
        result = module['propagate_example']()
        assert result.ok, result.to_dict()
        full = result.to_dict()
        return full, {key: full[key] for key in ('ok', 'status', 'final_state', 'issues')}
    if case == 'ariadna':
        from planner import MissionPlanner
        from planner.domain import MissionProject
        intent = module['make_intent'](ROOT / 'data/system/science/ariadna/linux_p1550p2650.440t')
        project = MissionProject(name='ariadna-baseline')
        project.add_item(intent)
        result = MissionPlanner(project).evaluate(intent)
        assert result.feasible and result.science is not None
        return result.to_dict(), evaluation_values(result)
    if case in {'training', 'workflow'}:
        result = module['run_example'](directory / 'run')
        values = ([{key: value for key, value in row.items() if key != 'result'} for row in result]
                  if case == 'workflow' else result)
        return result, values
    if case == 'l1':
        result, _ = module['run_example'](directory / 'run')
        values = {'engine': result.results['engine'], 'evaluation_count': result.results['evaluation_count'],
                  'front': [{'objectives': point['objectives'], 'decisions': point.get('decisions')}
                            for point in result.results['front']],
                  'global_optimum_proven': result.results['global_optimum_proven']}
    else:
        if case == 'l3':
            result, _ = module['run_example']()
        else:
            planner, intent = module['example_planner'](**({'science': True} if case == 'l4' else {}))
            result = planner.evaluate(intent)
        assert result.feasible, result.to_dict()
        values = evaluation_values(result)
    return result.to_dict(), values


def main():
    """Write evidence to build; compare explicitly selected baseline content when requested."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case', choices=['catalogue', *TUTORIALS])
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--compare', type=Path)
    parser.add_argument('--from-receipt', type=Path,
                        help='Project an already captured full result; do not execute or overwrite it')
    arguments = parser.parse_args()
    directory = arguments.output
    directory.mkdir(parents=True, exist_ok=True)
    receipt = directory / (arguments.case + '.json')
    if receipt.exists():
        raise SystemExit(f'Refusing to overwrite {receipt}')
    previous_capture = None
    try:
        if arguments.from_receipt:
            previous_capture = json.loads(arguments.from_receipt.read_text())
            assert previous_capture['case'] == arguments.case
            full = previous_capture['full_result']
            values = (evaluation_values(full) if arguments.case in {'l2', 'l3', 'l4', 'ariadna'}
                      else previous_capture['semantic_values'])
        else:
            full, values = capture(arguments.case, directory)
    except Exception:
        (directory / (arguments.case + '.failure.txt')).write_text(traceback.format_exc())
        raise
    packages = {}
    for name in ('asc-mission-planner', 'msb_arch', 'asc-gds', 'asc-soap-adapter',
                 'numpy', 'scipy', 'mujoco-core', 'torch', 'stable-baselines3', 'gymnasium', 'ariadna'):
        try:
            packages[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            packages[name] = None
    import planner
    document = {'case': arguments.case, 'packages': previous_capture['packages'] if previous_capture else packages,
                'package_location': (previous_capture.get('package_location') if previous_capture
                                     else str(Path(planner.__file__).resolve())),
                'projection_version': 2,
                'projection_of': str(arguments.from_receipt) if arguments.from_receipt else None,
                'semantic_sha256': identity(values),
                'semantic_values': values, 'full_result': full}
    receipt.write_text(json.dumps(document, ensure_ascii=False, allow_nan=False, indent=2) + '\n')
    if arguments.compare:
        previous = json.loads(arguments.compare.read_text())
        expected = (evaluation_values(previous['full_result']) if arguments.case in {'l2', 'l3', 'l4', 'ariadna'}
                    else previous['semantic_values'])
        # Catalogue defaults can contain tuples in Python and lists in their
        # saved JSON. Compare the canonical portable representation, including
        # the same strict finite-number policy used for the baseline digest.
        assert identity(expected) == identity(values), 'Observable calculation changed; inspect both receipts'
    print(json.dumps({'case': arguments.case, 'semantic_sha256': document['semantic_sha256'],
                      'compared': str(arguments.compare) if arguments.compare else None}))


if __name__ == '__main__':
    main()
