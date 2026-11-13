"""Настоящий внешний MuJoCo: данные, причинность и связь с общей операцией L2."""
import importlib.util
import math
import sys
from pathlib import Path

import pytest

mujoco = pytest.importorskip('mujoco', reason='Требуется отдельный mujoco-core для проверки внешнего L3')

from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import Goals, MissionProject, ScheduleCandidate
from mission_planner.domain.plans import require_checked
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.checker import check_schedule
from mission_planner.scenarios.builtin import application_plugin


@pytest.fixture
def module():
    name = 'mujoco_adapter_contract_test'
    spec = importlib.util.spec_from_file_location(name, Path('tutorials/mechanics/01_mujoco_example.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        del sys.modules[name]


def planner_for(module, intent):
    project = MissionProject(name='native-mechanism-check')
    project.add_item(intent)
    return MissionPlanner(project, plugins=(application_plugin(), module.application_plugin()))


def test_real_mujoco_is_used_in_planning_check_and_execution(module, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('Новый симулятор не должен обращаться к прежней физике антенны или SOAP')
    monkeypatch.setattr('mission_planner.plugins.twin.antenna.antennaarray.antenna_trace', forbidden)
    monkeypatch.setattr('mission_planner.plugins.twin.spacecraft.soap_twin.SoapTwin.simulate_nominal', forbidden)
    intent = module.example_intent()
    before = intent.to_dict()
    planner = planner_for(module, intent)
    selected = planner.registry.get('twin', 'example-mujoco')
    result = planner.evaluate(intent)
    assert result.feasible and result.twin.success and result.science is None
    assert result.objectives == {'command_time': 0.4}
    probes = result.schedule.diagnostics['external_dynamics']['native_prefix_evaluations']
    assert probes >= 2
    assert selected.native_runs == probes + 2  # Проверка полного плана и итоговое исполнение.
    assert result.schedule.diagnostics['dynamic_twin']['plugin_id'] == selected.spec.plugin_id
    assert result.twin.provenance['library_version'] == mujoco.__version__
    assert len(result.twin.executed_actions) == 2
    assert intent.to_dict() == before


def test_small_angle_native_motion_matches_independent_linear_limit(module):
    intent = module.example_intent()
    parameters = intent.scenario.config['mechanism']
    parameters['initial_angle_rad'] = 1e-4
    plan = ScheduleCandidate(name='free-motion', scenario=intent.scenario, goals=Goals(name='none'), actions=[])
    plan = check_schedule(plan)
    require_checked(plan)
    result = module.MujocoTwin().simulate_nominal(plan)
    assert result.success
    inertia = parameters['inertia_com_kg_m2'] + parameters['mass_kg'] * parameters['length_m']**2
    frequency = math.sqrt(parameters['mass_kg'] * parameters['gravity_m_s2'] * parameters['length_m'] / inertia)
    for row in result.telemetry:
        expected = parameters['initial_angle_rad'] * math.cos(frequency * row['time_s'])
        assert abs(row['angle_rad'] - expected) < 2e-10
    assert len({row['angle_rad'] for row in result.telemetry}) > 50
    assert result.telemetry[0]['angle_rad'] == 1e-4
    assert result.final_state['time_s'] == pytest.approx(1)


def test_dynamic_limit_cannot_receive_a_feasible_certificate(module):
    intent = module.example_intent()
    first = intent.goals.get_items()[0]
    first.parameters['torque_nm'] = 20.0
    first.windows[0].end_s = first.duration_s
    intent.scenario.config['mechanism']['max_prefix_evaluations'] = 5
    planner = planner_for(module, intent)
    result = planner.schedule(intent)
    assert result.status != 'FEASIBLE' and result.checked_hash is None
    assert 'MECHANISM_LIMIT' in result.diagnostics['external_dynamics']['violation_codes']
    assert planner.registry.get('twin', 'example-mujoco').native_runs > 0


def test_forecast_is_not_a_checked_execution_and_preserves_input(module):
    intent = module.example_intent()
    plan = ScheduleCandidate(name='prefix-only', scenario=intent.scenario, goals=intent.goals, actions=[])
    before = plan.to_dict()
    twin = module.MujocoTwin()
    result = twin.forecast_prefix(plan)
    assert result.success and result.fidelity == 'native_prefix'
    assert result.schedule.status == 'DRAFT' and result.schedule.checked_hash is None
    assert plan.to_dict() == before
    with pytest.raises(PlannerError):
        twin.simulate_nominal(plan)


def test_local_repair_preserves_locked_command_and_replays_original_initial_state(module):
    intent = module.example_intent()
    planner = planner_for(module, intent)
    original = planner.schedule(intent)
    assert original.status == 'FEASIBLE'
    first, second = sorted(original.actions, key=lambda action: action.start_s)
    first.locked = True
    plan = planner.check(original)
    before = plan.actions[0].to_dict()
    repaired = planner.repair(plan, window_s=[0.5, 1.0], goal_ids=[second.goal_id])
    assert repaired.status == 'FEASIBLE'
    assert next(action for action in repaired.actions if action.goal_id == first.goal_id).to_dict() == before
    result = planner.simulate(repaired)
    assert result.success
    assert result.telemetry[0]['time_s'] == 0
    assert result.telemetry[0]['angle_rad'] == 0.1
    assert result.final_state['time_s'] == pytest.approx(1)


def test_new_kinematics_cannot_silently_use_antenna_callbacks(module):
    from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    from mission_planner.scenarios.antenna.antennaarray import demo_intent
    intent = demo_intent(scan_count=1)
    with pytest.raises(PlannerError, match='SCHEDULER_TWIN_INCOMPATIBLE'):
        GdsScheduler().with_twin(module.MujocoTwin()).plan(intent)


def test_zero_worker_budget_stops_before_native_model_creation(module, monkeypatch, tmp_path):
    from mission_planner.app.compute_budget import RuntimeBudget
    from mission_planner.ports.runtime_budget import budget_scope
    intent = module.example_intent()
    plan = check_schedule(ScheduleCandidate(name='budget-check', scenario=intent.scenario,
                                           goals=Goals(name='none'), actions=[]))
    class ForbiddenModel:
        @staticmethod
        def from_xml_string(_):
            pytest.fail('При нулевом бюджете native-модель не создаётся')
    monkeypatch.setattr(mujoco, 'MjModel', ForbiddenModel)
    twin = module.MujocoTwin()
    budget = RuntimeBudget(tmp_path, {'simulator_calls': 0, 'wall_time_s': 10})
    with budget_scope(budget), pytest.raises(PlannerError, match='COMPUTE_BUDGET_EXHAUSTED'):
        twin.simulate_nominal(plan)
    assert twin.native_runs == budget.calls == 0


def test_shared_budget_counts_prefixes_and_final_execution(module, tmp_path):
    from mission_planner.app.compute_budget import RuntimeBudget
    from mission_planner.ports.runtime_budget import budget_scope
    intent = module.example_intent()
    planner = planner_for(module, intent)
    budget = RuntimeBudget(tmp_path, {'simulator_calls': 10, 'wall_time_s': 20})
    with budget_scope(budget):
        result = planner.evaluate(intent)
    assert result.feasible
    prefixes = result.schedule.diagnostics['external_dynamics']['native_prefix_evaluations']
    assert budget.calls == planner.registry.get('twin', 'example-mujoco').native_runs == prefixes + 2


def test_single_bridge_keeps_nonzero_control_transitions_in_the_final_plan(module):
    from mission_planner.domain import Action
    from mission_planner.integration import GdsOracleAdapter
    from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
    def bridge(query, context):
        if query.phase == 'transition':
            command = Action(name='coast-' + query.goal.name, goal_id='coast-' + query.goal.name,
                kind='apply_torque', target_id='hinge', start_s=query.start_s, duration_s=.05,
                resources=['drive'], parameters={'torque_nm': 0.})
            return context.decision(.05, action=command)
        execution = context.simulate(query.schedule, forecast=True)
        return context.decision(query.duration_s, execution, unknown_codes=('MUJOCO_UNCONFIRMED',))
    intent = module.example_intent()
    planner = planner_for(module, intent)
    planner.registry.engines['scheduler', 'example-mujoco-gds'] = GdsScheduler(
        dynamics_adapter=GdsOracleAdapter(bridge, max_evaluations=30),
        scenarios=(module.SCENARIO,), plugin_id='example-mujoco-gds')
    result = planner.evaluate(intent)
    assert result.feasible and result.twin.success
    coasts = [action for action in result.schedule.actions if action.name.startswith('coast-')]
    assert len(coasts) == 2 and all(action.duration_s == pytest.approx(.05) for action in coasts)
    assert all(action.name in {item.name for item in result.twin.executed_actions} for action in coasts)


def test_oracle_cannot_confirm_an_operation_without_a_real_model_result(module):
    from types import SimpleNamespace
    from mission_planner.integration import GdsOracleAdapter
    intent = module.example_intent()
    adapter = GdsOracleAdapter(lambda query, context: context.decision(query.duration_s))
    context = adapter.prepare(intent.scenario, intent.goals.get_items(), twin=module.MujocoTwin(),
        origin_s=0., planning_quantum_s=.05, prefix=None, forecast_end_s=1.,
        constraint_goals=intent.goals.get_items())
    with pytest.raises(PlannerError, match='ORACLE_RESULT_UNCONFIRMED'):
        context.operation(SimpleNamespace(after=0, state=[1., 0.], start_seconds=0.))
    assert context.counters['native_prefix_evaluations'] == 0
