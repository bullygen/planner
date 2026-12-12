"""Контракт динамической проверки; буквальные ответы здесь не являются физической моделью."""
from copy import deepcopy

import pytest

from planner.runtime.registry import engine_spec
from planner.domain import (
    Action,
    DynamicConstraintFeedback,
    EngineProfile,
    Goals,
    ObservationGoal,
    ScenarioSnapshot,
    ScheduleCandidate,
    TwinRunResult,
)
from planner.domain.plans import require_checked, schedule_hash
from planner.errors import PlannerError
from planner.plugins.scheduler.checker import check_schedule


def schedule():
    scene = ScenarioSnapshot(name='external-scene', scenario='external-device',
        epoch_utc='2026-01-01T00:00:00Z', horizon_s=2, time_quantum_s=1,
        profile=EngineProfile(name='external', twin='external-contract-test'))
    goal = ObservationGoal(name='command', target_id='device', kind='command', duration_s=1,
                           resources=['device'])
    goals = Goals(name='goals'); goals.add(goal)
    action = Action(name='command', goal_id=goal.name, target_id=goal.target_id, kind=goal.kind,
                    start_s=0, duration_s=1, resources=goal.resources)
    return ScheduleCandidate(name='external-plan', scenario=scene, goals=goals, actions=[action])


class ContractTwin:
    """Ответ только для проверки маршрутизации: ни одного расчёта физики."""
    SCENARIOS = ('external-device', 'antennaarray')

    def __init__(self, *, success=True):
        self.calls = []
        self.success = success
        self.spec = engine_spec(type(self), 'twin', 'external-contract-test')

    def simulate_nominal(self, plan, seed=42):
        require_checked(plan)
        self.calls.append((schedule_hash(plan), seed))
        return TwinRunResult(name='literal-answer', schedule=plan.clone(), success=self.success,
            telemetry=[{'table': 'literal', 'time_s': 1, 'value': 3}],
            telemetry_units={'time_s': 's', 'value': '1'}, final_state={'value': 3},
            executed_actions=[a.clone() for a in plan.actions] if self.success else [],
            feedback=DynamicConstraintFeedback(name='feedback'),
            provenance={'source_kind': 'literal_contract_test'})


def test_unknown_scenario_without_twin_never_gets_a_dynamic_certificate():
    result = check_schedule(schedule(), dynamics=True)
    assert result.status == 'INFEASIBLE'
    assert result.checked_hash is None
    assert '1599_TWIN_REQUIRED' in {v.code for v in result.violations}


def test_explicit_external_twin_performs_check_and_input_is_unchanged():
    plan, twin = schedule(), ContractTwin()
    before = deepcopy(plan.to_dict())
    result = check_schedule(plan, dynamics=True, twin=twin)
    assert result.status == 'FEASIBLE'
    require_checked(result)
    assert len(twin.calls) == 1
    assert result.state_trace == [{'table': 'literal', 'time_s': 1, 'value': 3}]
    assert result.diagnostics['dynamic_twin']['plugin_id'] == twin.spec.plugin_id
    assert plan.to_dict() == before


def test_unconfirmed_twin_is_not_success_without_reported_violations():
    result = check_schedule(schedule(), dynamics=True, twin=ContractTwin(success=False))
    assert result.status == 'INFEASIBLE' and result.checked_hash is None
    assert '1603_TWIN_UNCONFIRMED' in {v.code for v in result.violations}


def test_conflicting_twin_arguments_are_rejected():
    with pytest.raises(PlannerError, match='TWIN_BINDING_CONFLICT'):
        check_schedule(schedule(), dynamics=True, twin=ContractTwin(), spacecraft_twin=ContractTwin())


def test_selected_antenna_twin_is_not_replaced_by_builtin_physics(monkeypatch):
    from tests.fixtures.antenna import demo_intent
    intent = demo_intent(scan_count=1)
    goal = intent.goals.get_items()[0]
    action = Action(name='scan', goal_id=goal.name, target_id=goal.target_id, kind=goal.kind,
                    start_s=goal.windows[0].start_s, duration_s=goal.duration_s,
                    resources=goal.resources, parameters=goal.parameters)
    plan = ScheduleCandidate(name='explicit-antenna-model', scenario=intent.scenario,
                             goals=intent.goals, actions=[action])
    def forbidden(_):
        pytest.fail('Должен вызываться выбранный исполнитель, а не встроенная физика')
    monkeypatch.setattr('planner.plugins.twin.antenna.antennaarray.antenna_trace', forbidden)
    twin = ContractTwin()
    plan.scenario.profile.twin = twin.spec.plugin_id
    missing = check_schedule(plan, dynamics=True)
    assert missing.status == 'INFEASIBLE' and [v.code for v in missing.violations] == ['1599_TWIN_REQUIRED']
    result = check_schedule(plan, dynamics=True, twin=twin)
    assert result.status == 'FEASIBLE' and len(twin.calls) == 1
    assert 'antenna_trace_hash' not in result.diagnostics  # У буквального ответа другой формат.


def test_malformed_twin_result_is_an_interface_error():
    class WrongType(ContractTwin):
        def simulate_nominal(self, plan, seed=42):
            return {'success': True}
    with pytest.raises(PlannerError, match='TWIN_RESULT_INVALID'):
        check_schedule(schedule(), dynamics=True, twin=WrongType())


def test_twin_may_not_change_the_checked_input():
    class Mutating(ContractTwin):
        def simulate_nominal(self, plan, seed=42):
            result = super().simulate_nominal(plan, seed)
            plan.actions[0].duration_s = 2
            return result
    plan = schedule()
    before = plan.to_dict()
    with pytest.raises(PlannerError, match='TWIN_INPUT_CHANGED'):
        check_schedule(plan, dynamics=True, twin=Mutating())
    assert plan.to_dict() == before


def test_result_must_refer_to_the_same_schedule():
    class WrongSchedule(ContractTwin):
        def simulate_nominal(self, plan, seed=42):
            result = super().simulate_nominal(plan, seed)
            result.schedule.scenario.horizon_s = 3
            return result
    with pytest.raises(PlannerError, match='TWIN_RESULT_MISMATCH'):
        check_schedule(schedule(), dynamics=True, twin=WrongSchedule())


@pytest.mark.parametrize('damage,code', [('type', '1600_TWIN_RESULT_INVALID'),
    ('input', '1598_TWIN_INPUT_CHANGED'), ('schedule', '1601_TWIN_RESULT_MISMATCH')])
def test_public_simulate_rejects_bad_output_without_changing_project(damage, code):
    from planner import MissionPlanner
    from planner.runtime.registry import EngineRegistry
    from planner.domain import MissionProject

    class InvalidTwin(ContractTwin):
        def simulate_nominal(self, plan, seed=42):
            result = super().simulate_nominal(plan, seed)
            if damage == 'type':
                return {'success': True}
            if damage == 'input':
                plan.actions[0].duration_s = 2
            else:
                result.schedule.scenario.horizon_s = 3
            return result

    registry = EngineRegistry(plugins=())
    registry.register(InvalidTwin())
    plan = check_schedule(schedule())
    project = MissionProject(name='invalid-external-output')
    project.add_item(plan)
    before = project.to_dict()
    planner = MissionPlanner(project, registry=registry)
    response = planner.simulate(plan, raise_on_error=False)
    assert not response.ok and response.error_type == 'PlannerError'
    assert response.error.startswith(code + ':')
    assert project.to_dict() == before
