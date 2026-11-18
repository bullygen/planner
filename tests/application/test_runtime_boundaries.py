"""Новый условный прибор: общий check, управление и worker без встроенных моделей."""

import json
from typing import ClassVar

from mission_planner.app.extensions import ApplicationPlugin
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.app.registry import engine_spec
from mission_planner.domain import (
    DataProduct,
    EngineProfile,
    Goals,
    MissionProject,
    ScenarioSnapshot,
    ScheduleCandidate,
)
from mission_planner.domain.plans import schedule_hash
from mission_planner.ports.tasks import ScenarioTask


class LaboratoryTwin:
    SCENARIOS = ('laboratory',)

    def __init__(self):
        self.spec = engine_spec(type(self), 'twin', 'laboratory')
        self.control = None

    def bind_run_control(self, control):
        self.control = control


class LaboratoryScheduler:
    SCENARIOS = ('laboratory',)

    def __init__(self):
        self.spec = engine_spec(type(self), 'scheduler', 'laboratory')
        self.calls = []

    def plan(self, intent):
        raise NotImplementedError('Fixture только проверяет заданный план')

    def repair(self, plan, feedback):
        raise NotImplementedError('Fixture не выполняет поиск')

    def check(self, schedule, *, twin, revalidate_block_configuration=False, dynamics=True):
        self.calls.append((twin, revalidate_block_configuration))
        result = schedule.clone()
        result.status, result.checked_hash = 'FEASIBLE', schedule_hash(result)
        return result


def register(registry, **context):
    registry.register(LaboratoryTwin())
    registry.register(LaboratoryScheduler())


class ReadSensor(ScenarioTask):
    TASK = 'read_sensor_fixture'
    RESULT_TYPES = (DataProduct,)
    RESULT_FORMATS = ('laboratory-readings-1.0',)
    INPUT_FORMATS: ClassVar = {'dataproduct': ('laboratory-readings-1.0',)}

    def run_dataproduct(self, obj, attributes):
        twin = self.planner.registry.get('twin', 'laboratory')
        assert twin.control is not None
        twin.control.check()
        assert not twin.control.cancelled()
        twin.control.progress({'readings': 1})
        result = obj.clone()
        result.data = {'value': 1., 'fixture': True}
        return self.keep(result)


PLUGIN = ApplicationPlugin(name='laboratory-fixture', register_engines=register, tasks=(ReadSensor,))


def test_check_is_owned_by_selected_l2_and_uses_selected_twin():
    planner = MissionPlanner(MissionProject(name='new-instrument'), plugins=(PLUGIN,))
    scene = ScenarioSnapshot(name='laboratory', scenario='laboratory', epoch_utc='2026-01-01T00:00:00Z',
        horizon_s=1., time_quantum_s=1., profile=EngineProfile(name='laboratory', scheduler='laboratory', twin='laboratory'))
    plan = ScheduleCandidate(name='input', scenario=scene, goals=Goals(name='goals'))
    result = planner.check(plan, revalidate_block_configuration=True)
    assert result.status == 'FEASIBLE' and plan.status == 'DRAFT'
    assert planner.registry.get('scheduler', 'laboratory').calls == [(planner.registry.get('twin', 'laboratory'), True)]


def test_worker_completes_without_builtin_engines_or_simulator_installation(tmp_path, monkeypatch):
    from soap_adapter import provenance as soap_provenance

    from mission_planner.app import run_controller
    from mission_planner.app.job_manager import JobManager
    from mission_planner.plugins import runtime_provenance
    from mission_planner.storage.local_project_store import ProjectStore

    def forbidden(*args, **kwargs):
        raise AssertionError('Unrelated simulator installation must not be inspected')

    monkeypatch.setattr(soap_provenance, 'soap_manifest', forbidden)
    # Patch the imported alias too, restoring both names after the test. Otherwise
    # a first import during this test can retain forbidden in later worker tests.
    monkeypatch.setattr(runtime_provenance, 'soap_manifest', forbidden)
    monkeypatch.setattr(run_controller, 'MissionPlanner', lambda *args, **kwargs: MissionPlanner(*args, plugins=(PLUGIN,), **kwargs))
    store = ProjectStore(tmp_path)
    project = store.create('laboratory')
    product = DataProduct(name='input', format_id='laboratory-readings-1.0')
    project.add_item(product)
    store.save(project.name, project)
    jobs = JobManager(store, plugins=(PLUGIN,))
    job = jobs.enqueue(project.name, 'run_task', product.name, {'task': ReadSensor.TASK}, 'test', project.fingerprint())
    claim = jobs.claim(job_id=job['id'])
    run_controller.execute_job(store.root, job['id'], claim['token'])
    final = jobs.get(job['id'])
    assert final['status'] == 'COMPLETE', final
    assert store.open(project.name).get_item(final['result_name']).data == {'value': 1., 'fixture': True}
    manifest = json.loads((store.project_path(project.name) / 'runs' / job['id'] / 'manifest.json').read_text())
    assert manifest['versions']['plugin_inputs'] == {}
    assert {row['spec']['plugin_id'] for row in manifest['versions']['engines']} == {'laboratory'}


def test_failed_f1_uses_selected_checker_and_plugin_annotations():
    """F0/F1 нового прибора не требует встроенных правил сети или ресурсов КА."""
    from dataclasses import replace

    from mission_planner.app.fidelity import assess_fidelity
    from mission_planner.domain import DynamicConstraintFeedback, TwinRunResult
    plugin = replace(PLUGIN, assessment_annotations=(lambda result, scene: result | {"laboratory_limit": 7},))
    planner = MissionPlanner(MissionProject(name="new-instrument"), plugins=(plugin,))
    scene = ScenarioSnapshot(name="laboratory", scenario="laboratory", epoch_utc="2026-01-01T00:00:00Z",
        horizon_s=1., time_quantum_s=1., profile=EngineProfile(name="lab", scheduler="laboratory", twin="laboratory"))
    plan = planner.check(ScheduleCandidate(name="input", scenario=scene, goals=Goals(name="goals")))
    twin = planner.registry.get("twin", "laboratory")
    twin.simulate_nominal = lambda plan, seed: TwinRunResult(name="failed", schedule=plan, success=False,
        feedback=DynamicConstraintFeedback(name="feedback"))
    result = assess_fidelity(plan, planner.registry, {"seed": 7}, {"stages": [{"tier": "F2", "samples_per_stratum": 1}]})
    assert result["fidelity"] == "F1" and result["n_runs"] == 0 and result["laboratory_limit"] == 7
    assert "network_availability" not in result
    assert planner.registry.get("scheduler", "laboratory").calls[-1] == (None, False)


def test_window_schedulers_delegate_independent_check_without_running_a_mission():
    from types import SimpleNamespace

    from mission_planner.plugins.scheduler.antenna.antenna_windows import AntennaWindowScheduler
    from mission_planner.plugins.scheduler.windows import WindowScheduler
    for cls in (AntennaWindowScheduler, WindowScheduler):
        calls = []
        scheduler = object.__new__(cls)
        scheduler.local = SimpleNamespace(check=lambda schedule, calls=calls, **kwargs: calls.append((schedule, kwargs)) or schedule)
        for dynamics in (False, True):
            assert scheduler.check("saved", twin="selected", dynamics=dynamics, revalidate_block_configuration=True) == "saved"
            assert calls[-1] == ("saved", {"twin": "selected", "dynamics": dynamics, "revalidate_block_configuration": True})
