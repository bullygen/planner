"""A25: счётчики на крошечных двойниках контракта, без научной кампании."""
import json
from types import SimpleNamespace as NS

from planner import MissionPlanner
from planner.runtime.registry import EngineRegistry, engine_spec

from planner.runtime.runs.evaluation_measurements import FILENAME

from planner.domain import DynamicConstraintFeedback, ExperimentIntent, MissionProject, SyntheticDataset, TwinRunResult
from planner.domain.plans import schedule_hash

from planner.ports.execution.measurements import measured_engine_method
from tests.fixtures.saved_evaluations import antenna_evaluation as fixture


class Scheduler:
    SCENARIOS = ('antennaarray',)

    def __init__(self):
        self.spec = engine_spec(type(self), 'scheduler', 'gds')

    def plan(self, intent):
        from planner.plugins.scheduler.optimization.statistics import count_gds
        count_gds(transition_provider_calls=5)
        plan = fixture().schedule
        plan.scenario = intent.scenario.clone()
        plan.checked_hash = schedule_hash(plan)
        return plan

    def repair(self, plan, feedback):
        from planner.plugins.scheduler.optimization.statistics import count_gds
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


def test_worker_publishes_measurement_for_authenticated_export(tmp_path, monkeypatch):
    """Реальный controller/очередь/store/HTTP, вычислительные плагины — doubles."""
    from fastapi.testclient import TestClient
    from aps_app.adapters.web.api import create_app
    from aps_app.jobs.execution import invocation
    from aps_app.jobs import run_controller
    from aps_app.jobs.job_manager import JobManager
    from planner.storage import ProjectStore
    store = ProjectStore(tmp_path); project = store.create('measured')
    _, intent = setup(); project.add_item(intent); store.save('measured', project)
    custom = registry()
    from planner.domain import EngineSpec
    custom.engines['twin', 'soap'] = NS(spec=EngineSpec(name='soap', kind='twin', plugin_id='soap',
        plugin_version='fixture', implementation_digest='b'*64, scenarios=['spacecraft']), cancelled=None)
    monkeypatch.setattr(invocation, 'MissionPlanner', lambda project, **options: MissionPlanner(project, registry=custom, **options))
    versions = lambda **kw: {'source_sha256': 'a'*64}
    # Admission and execution describe the same deliberately synthetic providers.
    monkeypatch.setattr(run_controller, 'software_manifest', versions)
    monkeypatch.setattr('planner.runtime.provenance.software_manifest', versions)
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
    app.state.auth.create_user('reader', 'short-counter-password', 'viewer')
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
