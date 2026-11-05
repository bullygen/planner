"""Small synthetic antenna study through the installed APS job/protocol API.

Run prepare, then each run --index separately, then collect. These commands do
not train a model or execute SOAP. Keep the repository's local_check.py limits
when running on the development machine. A fresh data root is required.
"""

import argparse
import json
from pathlib import Path

from mission_planner.app.job_manager import JobManager
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.app.worker import run_worker
from mission_planner.scenarios.antenna.antennaarray import demo_intent
from mission_planner.storage.local_project_store import ProjectStore, atomic_json

PROJECT = 'tiny-antenna-study'


def protocol_definition():
    """A reproduction control, not an independent research conclusion or benchmark."""
    intent = demo_intent(seed=42, scan_count=4)
    return {'schema_version': 'experiment-protocol-1.0', 'protocol_id': 'tiny-antenna-reproduction', 'revision': 1,
        'parent_protocol_hash': None,
        'hypothesis': 'Unused repair allowance leaves the schedule criteria of an already feasible program unchanged',
        'experiment_family': 'intent_evaluation', 'scenario_id': 'antennaarray',
        'scientific_goal': 'Reproduce scheduling-only execution and publication on explicit synthetic inputs without a scientific generator',
        'baseline_methods': ['reference'], 'methods': [
            {'method_id': name, 'configuration': {'scheduler': 'gds', 'repair_limit': repair}}
            for name, repair in (('reference', 0), ('candidate', 1))],
        'inputs': {'catalogue': None, 'orbit': None, 'ground_network': None,
            'cases': [{'case_id': 'four-scans', 'family_id': 'one-synthetic-network', 'split': 'test',
                       'snapshot': {'intent': intent.to_dict()}}]},
        'parameter_registry': {}, 'decision_variables': [], 'constraints': [],
        'uncertainty': {'seeds': [42], 'families': ['one-synthetic-network'], 'failure_strata': [],
            'parameter_intervals': [], 'pairing': 'seed_only',
            'independence_assumption': 'Only one synthetic family; no family-level confidence interval or population claim'},
        'metrics': [
            {'metric_id': 'objective:scheduled_time', 'label': 'Scheduled observation time',
             'definition': 'Sum of scheduled science-scan durations after L2/L3 validation; no inference or synthetic data',
             'unit': 's', 'direction': 'max', 'scope': 'model_feasible', 'kind': 'engineering',
             'required': True, 'requires_identifiable': False},
            {'metric_id': 'compute:wall_time_s', 'label': 'Complete worker wall time',
             'definition': 'Worker process lifetime including startup, not pure optimizer time',
             'unit': 's', 'direction': 'min', 'scope': 'structural', 'kind': 'compute',
             'required': True, 'requires_identifiable': False}],
        'fidelity_policy': {'levels': ['declared_antenna_model'],
            'required_checks': ['structural', 'dynamics', 'compute_budget'], 'promotion_rules': []},
        'partitions': {'train': [], 'validation': [], 'test': ['one-synthetic-network'], 'ood_test': [], 'hidden_benchmark': []},
        'compute_budget': {'wall_time_s': 30., 'cpu_time_s': 30., 'rss_bytes': 512 * 1024**2, 'cpu_count': 1,
            'simulator_calls': 0, 'gpu_count': 0, 'gpu_vram_bytes': 0, 'disk_bytes': 16 * 1024**2, 'blas_threads': 1},
        'resume_policy': 'restart_case', 'aggregation': {'confidence': .95, 'independent_unit': 'family',
            'baseline_pairings': [{'baseline': 'reference', 'candidate': 'candidate'}], 'ablations': [],
            'plots': ['objective:scheduled_time', 'compute:wall_time_s'], 'failure_policy': 'report_separately'},
        'artifact_policy': {'formats': ['csv', 'parquet', 'json', 'tex', 'svg', 'pdf', 'png'],
                            'retain_failure_cases': True, 'plotting_code': True}}


def prepare(root):
    if root.exists() and any(root.iterdir()):
        raise ValueError('prepare requires an empty data root; existing projects are never overwritten')
    store = ProjectStore(root)
    planner = MissionPlanner(store.create(PROJECT), artifact_store=store)
    frozen = planner.run_task(planner.project, task='freeze_experiment_protocol', protocol=protocol_definition())
    matrix = planner.run_task(frozen, task='experiment_matrix')
    store.save(PROJECT, planner.project)
    jobs = JobManager(store)
    submitted = [jobs.enqueue(PROJECT, row['operation'], row['object_name'], row['attributes'],
                              'local-reproduction', planner.project.fingerprint()) for row in matrix['requests']]
    index = {'protocol_name': frozen.name, 'protocol_hash': matrix['protocol_hash'],
             'jobs': [job['id'] for job in submitted], 'project_id': PROJECT}
    atomic_json(root / 'study-index.json', index)
    atomic_json(root / 'protocol.json', planner.materialize(frozen).data)
    return index


def execute(root, index):
    study = json.loads((root / 'study-index.json').read_text())
    if not 0 <= index < len(study['jobs']):
        raise ValueError('index is outside the saved matrix')
    jobs = JobManager(ProjectStore(root))
    job = jobs.get(study['jobs'][index])
    if job['status'] == 'QUEUED':
        run_worker(root, kind=job['execution_kind'], once=True, job_id=job['id'])
    result = jobs.get(job['id'])
    return {'job_id': job['id'], 'status': result['status'], 'error': result['error']}


def collect(root):
    study = json.loads((root / 'study-index.json').read_text())
    store = ProjectStore(root)
    planner = MissionPlanner(store.open(PROJECT), artifact_store=store)
    frozen = planner.project.get_item(study['protocol_name'])
    records = [planner.run_task(frozen, task='collect_experiment_run', job_id=job) for job in study['jobs']]
    analysis = planner.run_task(frozen, task='analyze_experiment', run_names=[record.name for record in records])
    publication = planner.run_task(analysis, task='export_experiment')
    store.save(PROJECT, planner.project)
    destination = root / 'publication'
    destination.mkdir(exist_ok=True)
    for name, reference in publication.artifacts.items():
        (destination / name).write_bytes(store.read_artifact(PROJECT, reference))
    report = planner.materialize(analysis).data
    summary = {'protocol_hash': report['protocol_hash'], 'matrix_complete': report['matrix_complete'],
        'run_status_counts': report['run_status_counts'], 'comparisons': report['comparisons'],
        'research_conclusion_supported': report['research_conclusion_supported'],
        'manuscript_ready': report['manuscript_ready'], 'publication': str(destination.resolve())}
    atomic_json(root / 'study-result.json', summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('prepare', 'run', 'collect'))
    parser.add_argument('--data-root', type=Path, required=True)
    parser.add_argument('--index', type=int, default=0)
    args = parser.parse_args()
    root = args.data_root.resolve()
    result = prepare(root) if args.command == 'prepare' else execute(root, args.index) if args.command == 'run' else collect(root)
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    if args.command == 'run' and result['status'] != 'COMPLETE':
        raise SystemExit(1)


if __name__ == '__main__':
    main()
