"""Общие операции используют выбранный L3 и не изменяют экземпляры реестра."""
from copy import copy

import pytest

from tests.planner.runtime.test_external_twin_check import ContractTwin, schedule
from planner import MissionPlanner
from planner.runtime.registry import EngineRegistry, engine_spec
from planner.runtime.engines.scheduling import planning_engine
from planner.domain import ExperimentIntent, MissionProject
from planner.errors import PlannerError
from planner.plugins.scheduler.checker import check_schedule


def test_standalone_check_catches_the_same_recorder_overflow_as_execution(monkeypatch):
    from tests.planner.antenna.test_antenna_state import checked_plan

    plan = checked_plan(monkeypatch)
    action = plan.actions[0]
    feeds = {site: dict(title=site, carrier_id=site, measurement_model=None,
                        mount=dict(position_m=[0., 0., 0.], quaternion_wxyz=[1., 0., 0., 0.]),
                        observation_contract=dict(available=True, unavailable=[], exclusive_resources=[]))
             for site in action.resources}
    action.parameters['instrument_ids'] = plan.goals.get(action.goal_id).parameters['instrument_ids'] = list(feeds)
    plan.scenario.config['system_instruments'] = feeds
    feeds['A']['observation_contract']['recorder'] = {
        'site_id': 'A', 'band': 'X', 'capacity_bytes': 499, 'writer_bps': 3000.,
        'sample_rate_hz': 1000., 'bits_per_sample': 2, 'streams': 1, 'representation': 'real',
        'correlation_channel': {'frequency_hz': 10e9, 'bandwidth_hz': 400., 'sefd_jy': 50., 'polarization': 'R'},
    }
    structural = check_schedule(plan)
    assert structural.status == 'FEASIBLE' and 'dynamic_twin' not in structural.diagnostics
    with MissionPlanner(MissionProject(name='recorder')) as planner:
        execution = planner.simulate(structural)
        checked = planner.check(structural)
    assert not execution.success and not execution.executed_actions
    assert [v.code for v in execution.feedback.violations] == ['0483_GROUND_RECORDING_LIMIT']
    for result in (checked, check_schedule(structural, dynamics=True)):
        assert result.status == 'INFEASIBLE' and result.checked_hash is None
        assert [v.to_dict() for v in result.violations] == [v.to_dict() for v in execution.feedback.violations]
        assert result.diagnostics['dynamic_twin']['plugin_id'] == 'antenna'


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
    twin.success = False
    rejected = planner.check(plan)
    assert rejected.status == 'INFEASIBLE' and [v.code for v in rejected.violations] == ['1603_TWIN_UNCONFIRMED']
    assert not planner.simulate(plan).success and len(twin.calls) == 5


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
