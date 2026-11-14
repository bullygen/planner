"""Existing queue, fixed budgets, real small antenna pipeline and bound evidence."""

import json
from copy import deepcopy

import pytest
from experiment.test_experiment_protocol import definition

from mission_planner.app.compute_budget import RuntimeBudget, resolve_limits
from mission_planner.app.job_manager import JobManager
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.app.worker import supervise_job
from mission_planner.errors import PlannerError
from mission_planner.plugins.experiment.experiment_results import read_run
from mission_planner.plugins.experiment.experiments import read_protocol
from mission_planner.scenarios.antenna.antennaarray import demo_intent
from mission_planner.storage.local_project_store import ProjectStore


def protocol_definition():
    value = definition()
    value.update(protocol_id='antenna-queue-contract', experiment_family='intent_evaluation', scenario_id='antennaarray',
        hypothesis='An already feasible small case is unaffected by an unused repair allowance',
        scientific_goal='Pipeline contract with declared synthetic antenna inputs, not mission validation')
    # Два последовательных наблюдения достаточны для проверки сохранённого
    # плана, физического исполнения и привязки receipt. Масштаб поиска
    # проверяется отдельно; бюджет этого контрактного теста остаётся 30 s.
    intent = demo_intent(scan_count=2)
    value['inputs']['cases'] = [{'case_id': 'small', 'family_id': 'synthetic-family', 'split': 'test',
                                'snapshot': {'intent': intent.to_dict()}}]
    value['uncertainty'].update(seeds=[17], families=['synthetic-family'])
    value['partitions']['test'] = ['synthetic-family']
    value['methods'] = [{'method_id': name, 'configuration': {'scheduler': 'gds', 'repair_limit': repairs,
                         'gds': {'iterations': 4, 'restarts': 1, 'repair_steps': 8}}}
                        for name, repairs in [('reference', 0), ('candidate', 1)]]
    value['metrics'] = [
        {'metric_id': 'objective:scheduled_time', 'label': 'Scheduled scan time', 'definition': 'Total scheduled science-scan duration after L2/L3 validation',
         'unit': 's', 'direction': 'max', 'scope': 'model_feasible', 'kind': 'engineering', 'required': True, 'requires_identifiable': False},
        {'metric_id': 'compute:wall_time_s', 'label': 'Worker wall time', 'definition': 'Complete worker process lifetime',
         'unit': 's', 'direction': 'min', 'scope': 'structural', 'kind': 'compute', 'required': True, 'requires_identifiable': False}]
    value['aggregation']['plots'] = ['objective:scheduled_time']
    value['fidelity_policy']['required_checks'] = ['structural', 'dynamics', 'compute_budget']
    value['compute_budget'].update(wall_time_s=30., cpu_time_s=30., rss_bytes=512 * 1024**2, disk_bytes=16 * 1024**2)
    value['artifact_policy']['formats'] = ['json', 'csv']
    return value


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.delenv('MISSION_PLANNER_JOB_LIMITS', raising=False)
    monkeypatch.setenv('MISSION_PLANNER_RESOURCE_CAPS', json.dumps({kind: {'rss_bytes': 1024**3, 'cpu_count': 1}
                                                                 for kind in ('worker', 'trainer')}))
    store = ProjectStore(tmp_path)
    planner = MissionPlanner(store.create('research'), artifact_store=store)
    frozen = planner.run_task(planner.project, task='freeze_experiment_protocol', protocol=protocol_definition())
    store.save('research', planner.project)
    return store, planner, frozen, JobManager(store)


def enqueue(setup, **changes):
    store, planner, frozen, jobs = setup
    attributes = {'task': 'run_experiment_case', 'case_id': 'small', 'method_id': 'reference', 'seed': 17} | changes
    return jobs.enqueue('research', 'run_task', frozen.name, attributes, 'tester', store.open('research').fingerprint())


def test_protocol_budget_bound_before_enqueue_and_matrix_view_has_no_side_effect(setup):
    store, planner, frozen, jobs = setup
    fingerprint = planner.project.fingerprint()
    matrix = planner.run_task(frozen, task='experiment_matrix')
    assert len(matrix['requests']) == 2 and planner.project.fingerprint() == fingerprint
    assert jobs.list() == []
    with pytest.raises(PlannerError, match='TASK_BUDGET_CONFLICT'):
        enqueue(setup, compute_budget={'wall_time_s': 31.})
    assert jobs.list() == [] and not list((store.project_path('research') / 'runs').iterdir())
    job = enqueue(setup)
    budget = job['attributes']['compute_budget']
    assert budget['wall_time_s'] == 30. and budget['simulator_calls'] == 0 and budget['rss_bytes'] == 512 * 1024**2
    request = json.loads((store.project_path('research') / 'runs' / job['id'] / 'request.json').read_text())
    assert request['execution_requirements'] == {'blas_threads': 1, 'gpu_count': 0, 'gpu_vram_bytes': 0, 'disk_bytes': 16 * 1024**2}
    pending = planner.run_task(frozen, task='collect_experiment_run', job_id=job['id'], raise_on_error=False)
    assert not pending.ok and 'EXPERIMENT_RUN_PENDING' in pending.error


def test_zero_native_budget_is_an_enforced_limit(tmp_path):
    budget = RuntimeBudget(tmp_path, resolve_limits({'simulator_calls': 0}))
    assert json.loads((tmp_path / 'simulator-calls.json').read_text())['count'] == 0
    with pytest.raises(PlannerError, match='COMPUTE_BUDGET_EXHAUSTED'):
        budget.consume_simulator_call()
    assert budget.calls == 0


def test_scoped_reproduction_budget_preserves_outer_counters_and_restores_context(tmp_path):
    from mission_planner.ports.runtime_budget import (
        budget_scope,
        consume_simulator_call,
        install_budget,
        memory_budget_bytes,
    )
    (tmp_path / 'outer').mkdir(); (tmp_path / 'inner').mkdir(); (tmp_path / 'different').mkdir()
    limits = resolve_limits({'simulator_calls': 1, 'rss_bytes': 1024**2})
    outer = RuntimeBudget(tmp_path / 'outer', limits)
    inner = RuntimeBudget(tmp_path / 'inner', limits)
    other = RuntimeBudget(tmp_path / 'different', limits | {'rss_bytes': 2 * 1024**2})
    install_budget(outer)
    try:
        with budget_scope(inner) as active:
            assert active is outer
            consume_simulator_call()
        assert outer.calls == 1 and inner.calls == 0
        with pytest.raises(PlannerError, match='COMPUTE_BUDGET_CONTEXT'), budget_scope(other):
            pytest.fail('Different nested budget must not replace the active limit')
        assert memory_budget_bytes() == 1024**2
    finally:
        install_budget(None)
    with budget_scope(inner):
        assert memory_budget_bytes() == 1024**2
    assert memory_budget_bytes() is None


def test_no_inline_execution_without_frozen_worker_context(setup):
    _, planner, frozen, _ = setup
    response = planner.run_task(frozen, task='run_experiment_case', case_id='small', method_id='reference', seed=17,
                                raise_on_error=False)
    assert not response.ok and 'RUN_CONTEXT_REQUIRED' in response.error


def test_gpu_requirement_is_rejected_before_queue_without_a_collector(setup):
    store, planner, _, jobs = setup
    value = protocol_definition(); value['protocol_id'] = 'requires-gpu'
    value['compute_budget'].update(gpu_count=1, gpu_vram_bytes=1024**2)
    frozen = planner.run_task(planner.project, task='freeze_experiment_protocol', protocol=value)
    store.save('research', planner.project)
    with pytest.raises(PlannerError, match='GPU_ADMISSION_UNAVAILABLE'):
        enqueue((store, planner, frozen, jobs))
    assert jobs.list() == []


def test_actual_worker_receipt_collects_schedule_and_rejects_changed_evidence(setup):
    store, _, frozen, jobs = setup
    job = enqueue(setup)
    claimed = jobs.claim(kind='worker', job_id=job['id'])
    supervise_job(store, jobs, claimed)
    final = jobs.get(job['id'])
    assert final['status'] == 'COMPLETE', final['error']
    directory = store.project_path('research') / 'runs' / job['id']
    receipt = json.loads((directory / 'execution-receipt.json').read_text())
    assert receipt['process_finished'] and receipt['exit_code'] == 0
    assert receipt['resource_usage']['simulator_calls'] == 0
    assert receipt['resource_usage']['peak_gpu_vram_bytes'] == 0
    assert len(receipt['environment']['cpu_affinity']) == 1
    assert set(receipt['environment']['blas_threads'].values()) == {'1'}
    assert receipt['resource_usage']['peak_rss_bytes'] > 0 and receipt['resource_usage']['cpu_time_s'] > 0
    assert receipt['resource_usage']['disk_bytes'] > 0
    planner = MissionPlanner(store.open('research'), artifact_store=store)
    product = planner.run_task(planner.project.get_item(frozen.name), task='collect_experiment_run', job_id=job['id'])
    record = read_run(read_protocol(planner.materialize(planner.project.get_item(frozen.name))), planner.materialize(product))
    assert record['status'] == 'VALID', record
    assert record['provenance']['job_id'] == job['id']
    assert record['metrics']['objective:scheduled_time']['value'] > 0
    assert record['metrics']['compute:wall_time_s']['value'] == receipt['resource_usage']['wall_time_s']
    assert record['input_hash'] == read_protocol(planner.materialize(planner.project.get_item(frozen.name))).to_dict()['inputs']['cases'][0]['input_hash']
    evaluated = planner.project.get_item(record['provenance']['evaluated_intent'])
    assert evaluated.seed == evaluated.scenario.seed == evaluated.scenario.config['gds']['seed'] == 17
    repeated = planner.run_task(planner.project.get_item(frozen.name), task='collect_experiment_run', job_id=job['id'])
    assert repeated.name == product.name
    changed = json.loads((directory / 'request.json').read_text()); changed['attributes']['seed'] = 1
    (directory / 'request.json').write_text(json.dumps(changed))
    response = planner.run_task(planner.project.get_item(frozen.name), task='collect_experiment_run', job_id=job['id'], raise_on_error=False)
    assert not response.ok and 'EXPERIMENT_RECEIPT_CHANGED' in response.error


def test_method_cannot_override_declared_pairing_seed():
    from mission_planner.plugins.experiment.experiments import ExperimentProtocol
    from mission_planner.plugins.experiment.intent_experiment import IntentEvaluationFamily
    value = deepcopy(protocol_definition()); value['methods'][0]['configuration']['gds']['seed'] = 99
    with pytest.raises(PlannerError, match='EXPERIMENT_METHOD_INVALID'):
        IntentEvaluationFamily().validate(ExperimentProtocol.from_dict(value))


def test_interrupted_job_is_retained_as_a_measured_budget_failure(setup):
    store, planner, _, jobs = setup
    value = protocol_definition(); value['protocol_id'] = 'bounded-negative-case'
    value['compute_budget']['wall_time_s'] = .2
    frozen = planner.run_task(planner.project, task='freeze_experiment_protocol', protocol=value)
    store.save('research', planner.project)
    job = enqueue((store, planner, frozen, jobs))
    supervise_job(store, jobs, jobs.claim(kind='worker', job_id=job['id']))
    assert jobs.get(job['id'])['status'] == 'FAILED'
    planner = MissionPlanner(store.open('research'), artifact_store=store)
    collected = planner.run_task(planner.project.get_item(frozen.name), task='collect_experiment_run', job_id=job['id'])
    record = planner.materialize(collected).data
    assert record['status'] == 'INVALID'
    assert record['checks']['compute_budget']['exceeded'] == ['wall_time_s']
    assert record['metrics']['objective:scheduled_time']['value'] is None
    assert record['provenance']['job_status'] == 'FAILED'
    assert 'COMPUTE_BUDGET_EXHAUSTED' in record['provenance']['execution_failure']
