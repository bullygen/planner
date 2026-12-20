"""Run an explicit user study through the installed APS job/protocol API.

Run prepare, then each run --index separately, then collect. Inputs, operations
and budgets come from the supplied protocol. Keep local_check.py limits on the
development machine. A fresh data root is required.
"""

import argparse
import json
from pathlib import Path

from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.worker import run_worker

from planner import MissionPlanner
from planner.storage.local_project_store import ProjectStore, atomic_json

PROJECT = 'tiny-antenna-study'


def protocol_definition(path):
    """The complete open user protocol is supplied explicitly, not chosen by this runner."""
    if path is None:
        raise ValueError('2547_STUDY_PROTOCOL_REQUIRED: prepare requires --protocol with a complete user-authored protocol JSON')
    return json.loads(path.read_text())


def prepare(root, protocol):
    if root.exists() and any(root.iterdir()):
        raise ValueError('2548_STUDY_ROOT_OCCUPIED: prepare requires an empty data root; existing projects are never overwritten')
    store = ProjectStore(root)
    planner = MissionPlanner(store.create(PROJECT), artifact_store=store)
    frozen = planner.run_task(planner.project, task='freeze_experiment_protocol', protocol=protocol_definition(protocol))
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
        raise ValueError('2546_STUDY_JOB_INDEX: index is outside the saved matrix')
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
    parser.add_argument('--protocol', type=Path, help='Explicit complete protocol; required for prepare')
    args = parser.parse_args()
    root = args.data_root.resolve()
    result = prepare(root, args.protocol) if args.command == 'prepare' else execute(root, args.index) if args.command == 'run' else collect(root)
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    if args.command == 'run' and result['status'] != 'COMPLETE':
        raise SystemExit(1)


if __name__ == '__main__':
    main()
