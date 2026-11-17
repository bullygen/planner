"""A25: счётчики на крошечных двойниках контракта, без научной кампании."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.app.registry import EngineRegistry, engine_spec
from mission_planner.app.evaluation_measurements import FILENAME, publish_measurements, read_measurement
from mission_planner.domain import (DynamicConstraintFeedback, ExperimentIntent, MissionProject,
                                    RunManifest, SyntheticDataset, TwinRunResult)
from mission_planner.domain.plans import schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.ports.execution_measurements import measure_engine_calls, measured_engine_method
from fixtures.saved_evaluations import antenna_evaluation as fixture


class Scheduler:
    SCENARIOS = ('antennaarray',)

    def __init__(self):
        self.spec = engine_spec(type(self), 'scheduler', 'gds')

    def plan(self, intent):
        from mission_planner.plugins.scheduler.optimization.statistics import count_gds
        count_gds(transition_provider_calls=5)
        plan = fixture().schedule
        plan.scenario = intent.scenario.clone()
        plan.checked_hash = schedule_hash(plan)
        return plan

    def repair(self, plan, feedback):
        from mission_planner.plugins.scheduler.optimization.statistics import count_gds
        count_gds(transition_provider_calls=2)
        return plan.clone()

    def check(self, plan, *, twin, revalidate_block_configuration=False):
        raise NotImplementedError('Этот измерительный fixture не вызывает check')


class Twin:
    SCENARIOS = ('antennaarray',)

    def __init__(self, failures=0):
        self.spec = engine_spec(type(self), 'twin', 'antenna')
        self.failures, self.calls = failures, 0

    @measured_engine_method('l3_simulator_calls')
    def simulate_nominal(self, schedule, seed=42):
        self.calls += 1
        return TwinRunResult(name='twin-fixture', schedule=schedule.clone(),
            success=self.calls > self.failures, executed_actions=[a.clone() for a in schedule.actions],
            feedback=DynamicConstraintFeedback(name='feedback'), provenance={'seed': seed})


class Observation:
    SCENARIOS = ('antennaarray',)

    def __init__(self):
        self.spec = engine_spec(type(self), 'observation', 'eop')

    @measured_engine_method('l4_synthetic_runs')
    def generate(self, execution, seed=42):
        return SyntheticDataset(name='data-fixture', scenario=execution.schedule.scenario.clone(),
                                schedule_hash=schedule_hash(execution.schedule))

    def exposure_actions(self, schedule):
        return [a.name for a in schedule.actions]


class Science:
    SCENARIOS = ('antennaarray',)

    def __init__(self):
        self.spec = engine_spec(type(self), 'science', 'fisher')

    def infer(self, data):
        return fixture().science


def registry(*, failures=0):
    result = EngineRegistry()
    for engine in (Scheduler(), Twin(failures), Observation(), Science()):
        result.register(engine)
    return result


def setup(*, directory=None, failures=0):
    evaluation = fixture()
    intent = ExperimentIntent(name='intent', scenario=evaluation.schedule.scenario.clone(),
                              goals=evaluation.schedule.goals.clone(), seed=123)
    project = MissionProject(name='measured'); project.add_item(intent)
    planner = MissionPlanner(project, registry=registry(failures=failures), run_directory=directory)
    return planner, intent


def test_repair_attempts_are_counted_separately_from_cheap_transitions(tmp_path):
    planner, intent = setup(directory=tmp_path, failures=1)
    evaluation = planner.evaluate(intent)
    measured = planner.measurements.latest
    assert evaluation.feasible
    assert measured['l3_simulator_calls'] == 2 and measured['l4_synthetic_runs'] == 1
    assert measured['plugin_measurements']['aps.builtin']['gds']['transition_provider_calls'] == 7
    assert measured['stage_details']['l3_simulator_calls'] == {
        'attempts': 2, 'returned': 2, 'exceptions': 0, 'unsuccessful_forecasts': 1}
    assert measured['planning_wall_time_s'] >= 0 and measured['random_seed'] == 123
    assert measured['schedule_hash'] == schedule_hash(evaluation.schedule)
    assert json.loads((tmp_path/FILENAME).read_text()) == measured
    report = planner.run_task(evaluation, task='evaluation_measurements')
    assert report['measurement']['l3_simulator_calls'] == 2
    assert report['measurement']['random_seed'] == 123  # Не default snapshot seed=7.
    assert report['source']['selection'] == 'latest_in_process_evaluation'


def test_measurements_do_not_change_science_identity_or_grow_project(tmp_path):
    planner, intent = setup(directory=tmp_path)
    first = planner.evaluate(intent); first_measurement = planner.measurements.latest
    fingerprint, count = planner.project.fingerprint(), len(planner.project.get_items())
    second = planner.evaluate(intent); second_measurement = planner.measurements.latest
    assert first.to_dict() == second.to_dict()
    assert planner.project.fingerprint() == fingerprint and len(planner.project.get_items()) == count
    assert first_measurement['id'] != second_measurement['id']
    assert len((tmp_path/FILENAME).read_text().splitlines()) == 2
    assert planner.measurements.latest is second_measurement  # Только один receipt хранится в памяти.


def test_uninstrumented_override_is_unknown_not_zero():
    planner, intent = setup()
    twin = planner.registry.get('twin', 'antenna')
    original = twin.simulate_nominal
    twin.simulate_nominal = lambda *args, **kw: original(*args, **kw)
    result = planner.evaluate(intent)
    measured = planner.measurements.latest
    assert measured['l3_simulator_calls'] is None
    assert measured['stage_details']['l3_simulator_calls']['attempts'] == 1  # Наблюдаемая часть известна.
    assert measured['counter_support']['l3_simulator_calls'] is False
    assert planner.run_task(result, task='evaluation_measurements')['measurement']['l3_simulator_calls'] is None


def test_failed_method_is_counted_and_context_does_not_leak(tmp_path):
    planner, intent = setup(directory=tmp_path)
    observer = planner.registry.get('observation', 'eop')
    @measured_engine_method('l4_synthetic_runs')
    def fail(self, *args, **kwargs):
        raise PlannerError('FIXTURE_FAILURE', 'Искусственная ошибка')
    from types import MethodType
    observer.generate = MethodType(fail, observer)
    response = planner.evaluate(intent, raise_on_error=False)
    assert not response.ok
    measured = planner.measurements.latest
    assert measured['l3_simulator_calls'] == 1 and measured['l4_synthetic_runs'] == 1
    assert measured['stage_details']['l4_synthetic_runs']['exceptions'] == 1
    assert not measured['request_completed'] and measured['evaluation_ref'] is None
    assert measured['error_type']
    with measure_engine_calls() as fresh:
        assert fresh['l3_simulator_calls']['attempts'] == 0


def test_nested_scope_override_super_and_independent_threads():
    class Parent:
        @measured_engine_method('l3_simulator_calls')
        def simulate_nominal(self):
            return NS(success=True)
    class Child(Parent):
        @measured_engine_method('l3_simulator_calls')
        def simulate_nominal(self):
            return super().simulate_nominal()
    engine = Child()
    with measure_engine_calls() as outer:
        engine.simulate_nominal()
        with measure_engine_calls() as inner:
            engine.simulate_nominal()
    assert outer['l3_simulator_calls']['attempts'] == 2
    assert inner['l3_simulator_calls']['attempts'] == 1
    def independent(count):
        with measure_engine_calls() as scope:
            for _ in range(count):
                engine.simulate_nominal()
        return scope['l3_simulator_calls']['attempts']
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(independent, [1, 3])) == [1, 3]
    from contextvars import copy_context
    with measure_engine_calls() as parent, ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(copy_context().run, engine.simulate_nominal) for _ in range(2)]
        for job in jobs:
            job.result()
    assert parent['l3_simulator_calls']['attempts'] == 2


def test_nested_assessment_and_its_cache_count_actual_entries(monkeypatch):
    planner, intent = setup()
    # Используется настоящий cache протокол ансамбля; физика/данные — маленькие
    # doubles. Варианты тождественны исходному плану, scientific arrays отсутствуют.
    from mission_planner.plugins.twin import uncertainty
    monkeypatch.setattr(uncertainty, 'fault_variant', lambda schedule, *args, **kw: schedule.clone())
    monkeypatch.setattr('mission_planner.physics.antenna.antenna_network.attach_network_availability', lambda result, scenario: result)
    monkeypatch.setattr('mission_planner.physics.antenna.antenna_network.network_availability', lambda *a, **k: {})
    monkeypatch.setattr('mission_planner.physics.antenna.antenna_network.summarize_network_samples', lambda rows: {})
    # Без MC-системы параметров: здесь проверяется лишь реально выполненный путь.
    planner.registry.get('science', 'fisher').infer = lambda data: fixture().science
    plan = planner.schedule(intent)
    cache = {}
    with measure_engine_calls() as counts:
        first = uncertainty.assess_ensemble(plan, planner.registry, {'seed': 4, 'samples_per_stratum': 1}, _sample_cache=cache)
        second = uncertainty.assess_ensemble(plan, planner.registry, {'seed': 4, 'samples_per_stratum': 2}, _sample_cache=cache)
    assert first['new_runs'] == second['new_runs'] == 1
    assert counts['l3_simulator_calls']['attempts'] == 2
    assert counts['l4_synthetic_runs']['attempts'] == 2
    intent.scenario.config['robustness'] = {'configuration': {'seed': 4, 'samples_per_stratum': 2}}
    result = planner.evaluate(intent)
    assert result.feasible
    assert planner.measurements.latest['l3_simulator_calls'] == 3  # Nominal + вложенный ensemble.
    assert planner.measurements.latest['l4_synthetic_runs'] == 3


def test_proven_zero_calls_on_structurally_rejected_plan():
    planner, intent = setup()
    def rejected(value):
        plan = fixture().schedule; plan.status = 'INFEASIBLE'
        plan.checked_hash = None
        return plan
    planner.registry.get('scheduler', 'gds').plan = rejected
    result = planner.evaluate(intent)
    assert not result.feasible
    report = planner.run_task(result, task='evaluation_measurements')
    assert report['measurement']['l3_simulator_calls'] == report['measurement']['l4_synthetic_runs'] == 0


def test_published_receipts_reopen_stream_select_and_detect_corruption(tmp_path, monkeypatch):
    from mission_planner.storage import ProjectStore
    store = ProjectStore(tmp_path/'data'); project = store.create('measured')
    planner, intent = setup(directory=tmp_path/'run')
    evaluation = planner.evaluate(intent); first = planner.measurements.latest
    planner.evaluate(intent)
    manifest = RunManifest(name='run', state='COMPLETE', project_fingerprint='fixture', scenario_hash='fixture',
        started_at=first['started_at'], versions={'source_sha256': 'a'*64})
    publish_measurements(store, 'measured', tmp_path/'run', manifest, evaluation)
    project.add_item(evaluation); project.add_item(manifest); store.save('measured', project)
    reopened = MissionPlanner(store.open('measured'), artifact_store=store)
    monkeypatch.setattr(store, 'read_artifact', lambda *a, **kw: pytest.fail('JSONL нельзя читать целиком в RAM'))
    latest = reopened.run_task(reopened.project.get_item(evaluation.name), task='evaluation_measurements')
    assert latest['measurement']['l3_simulator_calls'] == 1
    assert latest['source']['matching_evaluations_in_run'] == 2
    assert latest['source']['source_sha256'] == 'a'*64
    selected = reopened.run_task(reopened.project.get_item(evaluation.name), run_name='run', measurement_id=first['id'], task='evaluation_measurements')
    assert selected['measurement']['id'] == first['id']
    assert selected['source']['selection'] == 'explicit_id'
    with pytest.raises(Exception, match='REPORT_MEASUREMENT_MISSING'):
        reopened.run_task(reopened.project.get_item(evaluation.name), run_name='run', measurement_id='missing', task='evaluation_measurements')
    ref = manifest.provenance['evaluation_measurements']
    path = store.project_path('measured')/ref['relative_path']
    content = path.read_bytes(); path.write_bytes(content.replace(b'"random_seed":123', b'"random_seed":124'))
    with pytest.raises(PlannerError, match='ARTIFACT_CORRUPTED'):
        read_measurement(store, 'measured', ref, evaluation)


def test_wrong_measurement_and_negative_counts_are_rejected():
    from mission_planner.plugins.experiment.measurement_task import validate_measurement
    planner, intent = setup(); evaluation = planner.evaluate(intent)
    measured = deepcopy(planner.measurements.latest)
    measured['l3_simulator_calls'] = -1
    with pytest.raises(PlannerError, match='REPORT_MEASUREMENT_INVALID'):
        validate_measurement(measured, evaluation)
    measured['schedule_hash'] = 'different'
    with pytest.raises(PlannerError, match='REPORT_SOURCE_MISMATCH'):
        validate_measurement(measured, evaluation)


def test_worker_publishes_measurement_for_authenticated_export(tmp_path, monkeypatch):
    """Реальный controller/очередь/store/HTTP, вычислительные плагины — doubles."""
    from fastapi.testclient import TestClient
    from mission_planner.adapters.web.api import create_app
    from mission_planner.app import run_controller
    from mission_planner.app.job_manager import JobManager
    from mission_planner.storage import ProjectStore
    store = ProjectStore(tmp_path); project = store.create('measured')
    _, intent = setup(); project.add_item(intent); store.save('measured', project)
    custom = registry()
    from mission_planner.domain import EngineSpec
    custom.engines['twin', 'soap'] = NS(spec=EngineSpec(name='soap', kind='twin', plugin_id='soap',
        plugin_version='fixture', implementation_digest='b'*64, scenarios=['spacecraft']), cancelled=None)
    monkeypatch.setattr(run_controller, 'MissionPlanner', lambda project, **options: MissionPlanner(project, registry=custom, **options))
    versions = lambda **kw: {'source_sha256': 'a'*64}
    # Admission and execution describe the same deliberately synthetic providers.
    monkeypatch.setattr(run_controller, 'software_manifest', versions)
    monkeypatch.setattr('mission_planner.app.provenance.software_manifest', versions)
    jobs = JobManager(store)
    job = jobs.enqueue('measured', 'evaluate', intent.name, {}, 'fixture', project.fingerprint())
    claim = jobs.claim(job_id=job['id'])
    run_controller.execute_job(tmp_path, job['id'], claim['token'])
    final = jobs.get(job['id'])
    assert final['status'] == 'COMPLETE', final
    reopened = store.open('measured')
    run = reopened.get_item(job['id'])
    assert run.provenance['evaluation_measurements'].role == 'evaluation-measurements'
    directory = store.project_path('measured')/'runs'/job['id']
    output = json.loads((directory/'output-project.json').read_text())
    assert job['id'] not in output['items']  # Недиетерминированный manifest вне replay graph.
    app = create_app(tmp_path, allow_insecure_lan=True, allowed_hosts=['testserver'])
    app.state.auth.create_user('reader', 'short-counter-password', 'viewer', bootstrap=True)
    with TestClient(app) as client:
        url = f"/api/projects/measured/objects/{final['result_name']}/tasks/evaluation_measurements"
        assert client.get(url).status_code == 401
        assert client.post('/api/session/login', json={'username': 'reader', 'password': 'short-counter-password'}).status_code == 200
        response = client.get(url)
        assert response.status_code == 200, response.text
        metadata = response.json()['measurement']
        assert metadata['l3_simulator_calls'] == metadata['l4_synthetic_runs'] == 1
        assert response.json()['source']['run_name'] == job['id']
        assert response.json()['source']['source_sha256'] == 'a'*64
        log = client.get(f"/api/jobs/{job['id']}/artifacts/{FILENAME}")
        assert log.status_code == 200
        assert json.loads(log.content)['evaluation_ref'] == final['result_name']
