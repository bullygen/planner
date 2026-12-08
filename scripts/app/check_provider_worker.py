"""Installed provider-to-worker checks; planner is an external wheel dependency."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.worker import run_worker

from planner.domain import JobEnvelope
from scripts.checks.provider_cases import main


def execute_worker(store, project, api, operation, subject, attributes, receipt, verify, args):
    store.save(project.name, project)
    jobs = JobManager(store)
    submitted = attributes | ({'compute_budget': {'wall_time_s': .01}} if args.budget_failure else {})
    job = jobs.enqueue(project.name, operation, subject.name, submitted, 'reference-contract', project.fingerprint())
    envelope = JobEnvelope.from_dict(jobs.read_request(job))
    receipt['idempotency_key'] = envelope.idempotency_key
    receipt['executor'] = envelope.provenance['executor']
    api.close()
    run_worker(store.root, kind=job['execution_kind'], once=True, job_id=job['id'])
    final = jobs.get(job['id'])
    receipt['worker_status'] = final['status']
    if args.budget_failure:
        assert final['status'] == 'FAILED' and '0212_COMPUTE_BUDGET_EXHAUSTED' in final['error'], final
        assert final['result_name'] is None
    else:
        assert final['status'] == 'COMPLETE', final
        verify(store.open(project.name).get_item(final['result_name']))
        directory = store.project_path(project.name) / 'runs' / job['id']
        receipt['execution'] = json.loads((directory / 'execution-receipt.json').read_text())
        assert Path(receipt['execution']['environment']['package_root']).is_relative_to(Path(sys.prefix))


if __name__ == "__main__":
    main(worker=execute_worker)
