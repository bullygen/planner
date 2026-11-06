"""A saved generic receiver dataset runs in the real bounded worker process."""

import json

from data_transport.test_receiver_collection import delivery
from data_transport.test_receiver_collection import merge

from mission_planner.app.job_manager import JobManager
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.app.worker import supervise_job
from mission_planner.storage.local_project_store import ProjectStore


def test_receiver_inference_worker_needs_no_spacecraft_engine_or_native_calls(tmp_path, monkeypatch):
    monkeypatch.delenv('MISSION_PLANNER_JOB_LIMITS', raising=False)
    monkeypatch.setenv('CUDA_VISIBLE_DEVICES', '')
    monkeypatch.setenv('MISSION_PLANNER_RESOURCE_CAPS', json.dumps({kind: {'rss_bytes': 1024**3, 'cpu_count': 1}
                                                                 for kind in ('worker', 'trainer')}))
    store = ProjectStore(tmp_path)
    project = store.create('receiver-worker')
    data = merge(delivery('a'), delivery('b', product='q', generated=6., received=8., size=30.))
    project.add_item(data); store.save(project.name, project)
    jobs = JobManager(store)
    job = jobs.enqueue(project.name, 'infer', data.name, {'compute_budget': {
        'wall_time_s': 20., 'cpu_time_s': 20., 'cpu_count': 1, 'rss_bytes': 512 * 1024**2,
        'simulator_calls': 0, 'cancel_grace_s': 1.}},
        'local-contract', project.fingerprint())
    supervise_job(store, jobs, jobs.claim(kind='worker', job_id=job['id']))
    final = jobs.get(job['id'])
    assert final['status'] == 'COMPLETE', final['error']
    mp = MissionPlanner(store.open(project.name), artifact_store=store)
    result = mp.materialize(mp.project.get_item(final['result_name']))
    assert result.metrics['unique_delivered_bytes'] == 50.
    assert result.metrics['worst_stream_mean_age_s'] == 3.8
    assert result.inference['status'] == 'VALID' and not result.provenance['hardware_certified']
    receipt = json.loads((store.project_path(project.name) / 'runs' / job['id'] / 'execution-receipt.json').read_text())
    assert receipt['process_finished'] and receipt['exit_code'] == 0
    assert receipt['resource_usage']['simulator_calls'] == 0
    assert receipt['environment']['cuda_visible_devices'] == ''
    assert receipt['resource_usage']['peak_gpu_vram_bytes'] == 0  # CUDA was explicitly disabled for this control.
    assert len(receipt['environment']['cpu_affinity']) == 1
