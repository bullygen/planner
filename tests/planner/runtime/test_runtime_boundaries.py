"""Новый условный прибор: общий check, управление и worker без встроенных моделей."""
from typing import ClassVar

from planner.runtime.extensions import ApplicationPlugin
from planner import MissionPlanner
from planner.runtime.registry import engine_spec
from planner.domain import (
    DataProduct,
    EngineProfile,
    Goals,
    MissionProject,
    ScenarioSnapshot,
    ScheduleCandidate,
)
from planner.domain.plans import schedule_hash
from planner.ports.tasks import ScenarioTask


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


def test_failed_f1_uses_selected_checker_and_plugin_annotations():
    """F0/F1 нового прибора не требует встроенных правил сети или ресурсов КА."""
    from dataclasses import replace

    from planner.runtime.fidelity import assess_fidelity
    from planner.domain import DynamicConstraintFeedback, TwinRunResult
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

    from planner.plugins.scheduler.antenna.antenna_windows import AntennaWindowScheduler
    from planner.plugins.scheduler.windows import WindowScheduler
    for cls in (AntennaWindowScheduler, WindowScheduler):
        calls = []
        scheduler = object.__new__(cls)
        scheduler.local = SimpleNamespace(check=lambda schedule, calls=calls, **kwargs: calls.append((schedule, kwargs)) or schedule)
        for dynamics in (False, True):
            assert scheduler.check("saved", twin="selected", dynamics=dynamics, revalidate_block_configuration=True) == "saved"
            assert calls[-1] == ("saved", {"twin": "selected", "dynamics": dynamics, "revalidate_block_configuration": True})
