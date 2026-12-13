"""Реальный SciPy L2 и антенная динамика, без подмены алгоритма или модели."""
import importlib.util
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from planner.domain import TimeWindow
from planner.domain.plans import require_checked, schedule_hash
from planner.errors import PlannerError


@pytest.fixture
def module():
    try:
        import scipy_scheduler_example
        return scipy_scheduler_example
    except ImportError:
        path = Path(__file__).resolve().parents[3] / 'tutorials/optimization/08_external_scheduler.py'
        spec = importlib.util.spec_from_file_location('external_scheduler_example', path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module


def test_external_algorithm_evaluates_real_antenna_schedule_without_gds(module, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('Этот адаптер должен вызывать SciPy, а не GDS')
    monkeypatch.setattr('planner.plugins.scheduler.optimization.gds_adapter.GdsScheduler.plan', forbidden)
    original = module.linear_sum_assignment
    matrices = []
    def observed(matrix):
        matrices.append(matrix.copy())
        return original(matrix)
    monkeypatch.setattr(module, 'linear_sum_assignment', observed)
    planner, intent = module.example_planner()
    before = intent.to_dict()
    result = planner.evaluate(intent)
    assert result.feasible and result.twin.success and result.science is None
    assert len(matrices) == 1 and matrices[0].shape == (2, 11)
    assert (matrices[0] == 0.).all()
    assert result.schedule.diagnostics['assignment']['cost_s'] == 0.
    assert [a.start_s for a in result.schedule.actions] == [30., 60.]
    assert len(result.twin.executed_actions) == 2
    assert result.schedule.diagnostics['check_level'] == 'dynamics'
    assert result.schedule.diagnostics['dynamic_twin']['plugin_id'] == 'antenna'
    assert intent.to_dict() == before


def test_assignment_resolves_competing_preferences(module):
    planner, intent = module.example_planner()
    intent.scenario.config['module_parameters'][module.WORKFLOW].update(
        preferred_start_s={'scan-0': 60., 'scan-1': 60.}, slots_s=[60., 180., 300.])
    plan = planner.schedule(intent)
    assert plan.status == 'FEASIBLE'
    assert [a.start_s for a in plan.actions] == [60., 180.]
    assert plan.diagnostics['assignment']['cost_s'] == 120.


def test_module_cannot_redefine_the_requested_problem_in_place(module):
    planner, intent = module.example_planner()
    engine = planner.registry.get('scheduler', module.WORKFLOW)
    original = planner.schedule(intent)
    for field, code in [('priority', 'SCHEDULER_GOALS_CHANGED'), ('horizon', 'SCHEDULER_CONTEXT_CHANGED')]:
        def rewrite(source, context):
            if field == 'priority':
                source.goals.get('scan-0').priority = 17.
            else:
                source.scenario.horizon_s = 365.
            return module.solve(source, context)
        engine.module = replace(engine.module, run=rewrite)
        for operation, source in [(planner.schedule, intent), (planner.repair, original)]:
            before = source.to_dict()
            response = operation(source, raise_on_error=False)
            assert not response.ok and code in response.error
            assert source.to_dict() == before


def test_incomplete_answers_and_separate_locks(module):
    planner, intent = module.example_planner()
    engine = planner.registry.get('scheduler', module.WORKFLOW)
    first, second = planner.schedule(intent).actions
    for status in ('PARTIAL', 'TIMEOUT', 'INFEASIBLE', None):
        def partial(source, context):
            if status is None:
                return [first]
            return context.schedule([first], status=status, checked_hash='stale')
        engine.module = replace(engine.module, run=partial)
        result = planner.schedule(intent)
        assert result.status == (status or 'INFEASIBLE') and result.checked_hash is None
    intent.scenario.config['locked_actions'] = [first.to_dict()]
    def finish(source, context):
        assert [a.to_dict() for a in context.fixed_actions] == [first.to_dict()]
        return [second]
    engine.module = replace(engine.module, run=finish)
    result = planner.schedule(intent)
    require_checked(result)
    assert {a.name:a.to_dict() for a in result.actions} == {a.name:a.to_dict() for a in (first, second)}


def test_no_complete_assignment_reports_restricted_infeasibility(module):
    planner, intent = module.example_planner()
    for goal in intent.goals.get_items():
        goal.windows = [TimeWindow(name='only-one-slot', start_s=30., end_s=60.)]
    plan = planner.schedule(intent)
    assert plan.status == 'INFEASIBLE' and plan.checked_hash is None
    assert plan.violations[0].code == '1799_ASSIGNMENT_INFEASIBLE'
    assert plan.diagnostics['assignment']['cost_s'] is None


def test_assignment_success_does_not_hide_physical_failure(module):
    planner, intent = module.example_planner()
    for station in intent.scenario.config['stations']:
        station['available'] = False
    plan = planner.schedule(intent)
    assert plan.diagnostics['assignment']['assignment_feasible']
    assert plan.status == 'INFEASIBLE' and plan.checked_hash is None and plan.violations


@pytest.mark.parametrize('protected', ['locked', 'past'])
def test_edit_check_repair_preserves_protected_action(module, protected):
    planner, intent = module.example_planner()
    plan = planner.schedule(intent).clone()
    first, second = plan.actions
    if protected == 'locked':
        first.locked = True
    else:
        plan.scenario.config['past_until_s'] = 45.
        plan.scenario.config['locked_actions'] = [first.to_dict()]
    plan = planner.check(plan)
    require_checked(plan)
    fixed = plan.actions[0].to_dict()
    edited = planner.edit(plan, changes=[{'action_id': second.name, 'patch': {'start_s': first.start_s}}]) if protected == 'locked' else plan.clone()
    # Редактор не разрешает перенос будущего в прошлое; проверяем ремонт испорченного импорта.
    if protected == 'past':
        edited.actions[1].start_s = 45.
        edited.checked_hash = None
        edited.status = 'DRAFT'
    checked = planner.check(edited)
    if protected == 'locked':
        assert checked.status == 'INFEASIBLE'
    before = checked.to_dict()
    repaired = planner.repair(checked)
    require_checked(repaired)
    assert repaired.actions[0].to_dict() == fixed
    assert [a.start_s for a in repaired.actions] == [30., 60.]
    assert checked.to_dict() == before
    assert repaired.scenario.epoch_utc == intent.scenario.epoch_utc


def test_cancel_before_scipy_and_physics(module, monkeypatch):
    planner, intent = module.example_planner()
    def cancelled():
        raise PlannerError('0196_CANCELLED', 'Проверка остановки')
    def forbidden(*args, **kwargs):
        pytest.fail('Вычисление не должно начинаться после остановки')
    monkeypatch.setattr(module, 'linear_sum_assignment', forbidden)
    planner.registry.get('scheduler', module.WORKFLOW).bind_run_control(SimpleNamespace(check=cancelled))
    response = planner.schedule(intent, raise_on_error=False)
    assert not response.ok and 'CANCELLED' in response.error


def test_unsupported_local_window_rejected_before_repair(module):
    planner, intent = module.example_planner()
    plan = planner.schedule(intent)
    before = schedule_hash(plan)
    response = planner.repair(plan, window_s=[60., 300.], raise_on_error=False)
    assert not response.ok and '0360_ENGINE_CAPABILITY_MISSING' in response.error
    assert schedule_hash(plan) == before


@pytest.mark.parametrize('slots', [[60., 65.], [float('nan')], [60.]*33])
def test_invalid_slots_rejected_before_solver(module, slots, monkeypatch):
    planner, intent = module.example_planner()
    intent.scenario.config['module_parameters'][module.WORKFLOW]['slots_s'] = slots
    def forbidden(*args, **kwargs):
        pytest.fail('Неверные интервалы не должны передаваться SciPy')
    monkeypatch.setattr(module, 'linear_sum_assignment', forbidden)
    response = planner.schedule(intent, raise_on_error=False)
    assert not response.ok
