"""Общие операции используют выбранный L3 и не изменяют экземпляры реестра."""
from copy import copy

import pytest

from application.test_external_twin_check import ContractTwin, schedule
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.app.registry import EngineRegistry, engine_spec
from mission_planner.app.scheduling import planning_engine
from mission_planner.domain import ExperimentIntent, MissionProject
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.checker import check_schedule


class BoundScheduler:
    SCENARIOS = ('external-device',)

    def __init__(self):
        self.twin = None
        self.calls = []
        self.spec = engine_spec(type(self), 'scheduler', 'binding-test', physical_checks=True, repair=True)

    def with_twin(self, twin):
        bound = copy(self)
        bound.twin = twin
        return bound

    def plan(self, intent):
        self.calls.append(('plan', self.twin))
        result = schedule()
        result.scenario = intent.scenario.clone()
        return check_schedule(result, dynamics=True, twin=self.twin)

    def check(self, plan, *, twin, **options):
        self.calls.append(('check', self.twin))
        assert self.twin is twin
        return check_schedule(plan, dynamics=True, twin=twin, **options)

    def repair(self, plan, feedback):
        self.calls.append(('repair', self.twin))
        return check_schedule(plan, dynamics=True, twin=self.twin)


def context():
    source = schedule()
    source.scenario.profile.scheduler = 'binding-test'
    intent = ExperimentIntent(name='binding-intent', scenario=source.scenario, goals=source.goals)
    twin, scheduler = ContractTwin(), BoundScheduler()
    registry = EngineRegistry(plugins=())
    registry.register(twin)
    registry.register(scheduler)
    project = MissionProject(name='binding-project')
    project.add_item(intent)
    planner = MissionPlanner(project, registry=registry)
    # The template registry is not the mutable state owned by this project/run.
    return (planner, intent, planner.registry.get('twin', twin.spec.plugin_id),
            planner.registry.get('scheduler', scheduler.spec.plugin_id))


def test_plan_check_and_repair_bind_the_same_selected_twin_without_mutating_registry():
    planner, intent, twin, scheduler = context()
    plan = planner.schedule(intent)
    checked = planner.check(plan)
    repaired = planner.repair(checked)
    assert repaired.status == 'FEASIBLE'
    assert scheduler.calls == [('plan', twin), ('check', twin), ('repair', twin)]
    assert scheduler.twin is None
    assert len(twin.calls) == 3


def test_physical_scheduler_without_binding_is_rejected_before_planning():
    planner, intent, _, scheduler = context()
    scheduler.with_twin = None
    with pytest.raises(PlannerError, match='SCHEDULER_BINDING_REQUIRED'):
        planning_engine(planner, intent.scenario)
    assert scheduler.calls == []


def test_binder_cannot_return_shared_registry_instance():
    planner, intent, _, scheduler = context()
    scheduler.with_twin = lambda _: scheduler
    with pytest.raises(PlannerError, match='SCHEDULER_BINDING_INVALID'):
        planning_engine(planner, intent.scenario)


def test_structural_scheduler_does_not_require_a_twin():
    planner, intent, _, scheduler = context()
    scheduler.spec.capabilities['physical_checks'] = False
    intent.scenario.profile.twin = ''
    assert planning_engine(planner, intent.scenario) is scheduler


def test_bad_bound_descriptor_is_reported_as_a_contract_error():
    from types import SimpleNamespace
    planner, intent, _, scheduler = context()
    scheduler.with_twin = lambda _: SimpleNamespace(spec=SimpleNamespace(kind='scheduler'))
    with pytest.raises(PlannerError, match='SCHEDULER_BINDING_INVALID'):
        planning_engine(planner, intent.scenario)
