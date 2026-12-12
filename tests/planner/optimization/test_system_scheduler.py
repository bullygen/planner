"""Общий GDS учитывает ресурсы, реальные отказы L3 и ограниченный поиск."""

from copy import deepcopy

import pytest
from tests.planner.experiment.coordinated_cases import coordinated_system

from planner.runtime.system_programs import compile_system_program
from planner.errors import PlannerError
from planner.plugins.experiment.experiment_system import system_product
from planner.plugins.experiment.system_bindings import bind_system


def scheduler_for(planner, system):
    intent = compile_system_program(planner, bind_system(planner, system))
    twin = planner.registry.resolve("twin", intent.scenario)
    return intent, planner.registry.resolve("scheduler", intent.scenario).with_twin(twin)


def test_real_model_feedback_moves_common_start_past_outage():
    planner, system = coordinated_system()
    planner.project.get_item("network-b").scenario.config["stations"][0]["observation_unavailable"] = [
        [0.0, 120.0]
    ]
    value = deepcopy(system.data)
    value["observations"][0]["window_s"] = [100.0, 150.0]
    value["planning"].update(max_checks=16, iterations=100, repair_steps=25)
    intent, scheduler = scheduler_for(planner, system_product("movable", value))
    result = scheduler.plan(intent)
    assert result.status == "FEASIBLE"
    first = next(action for action in result.actions if action.goal_id == "joint-first")
    assert 120.0 <= first.start_s <= 130.0
    assert result.diagnostics["gds_counters"]["compiled_problems"] == 1
    evidence = result.diagnostics["gds_search_view"]
    row = next(goal for goal in evidence["goals"] if goal["goal"] == first.goal_id)
    assert row["size"] > 1 and evidence["domain_source"] == "CompiledProblem.placement"
    if result.diagnostics["placement_source"] == "solver_assignment":
        selected = next(value for value in row["values"] if value["index"] == row["selected"])
        assert selected["start_s"] == first.start_s



def test_shared_resource_conflict_does_not_reach_physical_execution(monkeypatch):
    planner, system = coordinated_system()
    value = deepcopy(system.data)
    value["observations"][1]["window_s"] = [120.0, 140.0]
    intent, scheduler = scheduler_for(planner, system_product("conflict", value))

    def forbidden(*args, **kwargs):
        raise AssertionError("Overlapping exclusive antenna use must fail before L3")

    monkeypatch.setattr(scheduler.twin, "recheck_full_plan", forbidden)
    result = scheduler.plan(intent)
    assert result.status in ("INFEASIBLE", "TIMEOUT")
    assert result.violations


@pytest.mark.parametrize(
    "settings", [{"iterations": True}, {"restarts": 0}, {"repair_steps": 1.5}, {"typo": 1}]
)
def test_invalid_search_settings_are_not_silently_ignored(settings):
    planner, system = coordinated_system()
    intent, scheduler = scheduler_for(planner, system)
    intent.scenario.config["system_planning"] = settings
    with pytest.raises(PlannerError, match="SYSTEM_SEARCH_SETTINGS"):
        scheduler.plan(intent)


def test_grid_memory_limit_is_checked_before_native_search():
    planner, system = coordinated_system()
    intent, scheduler = scheduler_for(planner, system)
    intent.scenario.config["system_planning"]["max_grid_cells"] = 1
    with pytest.raises(PlannerError, match="COMPUTE_BUDGET_EXHAUSTED"):
        scheduler.plan(intent)


def test_changed_participants_cannot_reuse_old_model_projection():
    planner, system = coordinated_system()
    intent, scheduler = scheduler_for(planner, system)
    intent.goals.get_items()[0].resources.pop()
    with pytest.raises(PlannerError, match="SYSTEM_GOALS_CHANGED"):
        scheduler.plan(intent)


def test_physical_budget_stops_search_with_last_reason():
    planner, system = coordinated_system()
    planner.project.get_item("network-b").scenario.config["stations"][0]["available"] = False
    value = deepcopy(system.data)
    value["observations"][0]["window_s"] = [60.0, 140.0]
    value["planning"].update(max_checks=1)
    intent, scheduler = scheduler_for(planner, system_product("limited", value))
    result = scheduler.plan(intent)
    assert result.status == "TIMEOUT"
    assert result.diagnostics["physical_checks"] == 1
    assert result.diagnostics["stop_reason"] == "physical_check_budget"
    assert any(v["code"] == "1322_STATION_UNAVAILABLE" for v in result.diagnostics["last_candidate_violations"])


def test_known_physical_failure_with_uncomputed_dependents_still_allows_search(monkeypatch):
    from planner.domain import Violation
    planner, system = coordinated_system()
    planner.project.get_item('network-b').scenario.config['stations'][0]['observation_unavailable'] = [[0., 120.]]
    value = deepcopy(system.data)
    value['observations'][0]['window_s'] = [100., 150.]
    value['planning'].update(max_checks=16, iterations=100, repair_steps=25)
    intent, scheduler = scheduler_for(planner, system_product('movable', value))
    original = scheduler.twin.recheck_full_plan
    def with_dependent_unknown(*args, **kwargs):
        report = original(*args, **kwargs)
        if any(error.severity == 'hard' for error in report.feedback.violations):
            report.feedback.violations.append(Violation(name='dependent', code='DEPENDENT_NOT_RUN',
                message='Зависимый этап не рассчитывался после физического отказа', severity='unknown'))
        return report
    monkeypatch.setattr(scheduler.twin, 'recheck_full_plan', with_dependent_unknown)
    result = scheduler.plan(intent)
    assert result.status == 'FEASIBLE'
    assert next(a for a in result.actions if a.goal_id == 'joint-first').start_s >= 120.


def test_native_search_respects_two_measured_delays_and_keeps_unchecked_start_times(monkeypatch):
    from types import SimpleNamespace
    from planner.domain import Violation

    planner, system = coordinated_system()
    value = deepcopy(system.data)
    observed = value['observations'][0]
    observed['window_s'] = [0., 55.]
    intent, scheduler = scheduler_for(planner, system_product('new-session', value))
    goal = observed['id']
    measured = []

    def recheck(trial, seed):
        start = next(a.start_s for a in trial.actions if a.goal_id == goal)
        measured.append(start)
        errors = []
        for code, field, ready in [('1417_SYSTEM_POINTING_GAP', 'earliest_start_s', 20.),
                                   ('1213_SLEW_TOO_LONG', 'required_start_s', 30.)]:
            if start < ready:
                errors.append(Violation(name=field, code=code, message='slew', observed={field:ready}, activity_ids=[goal]))
        return SimpleNamespace(success=not errors, feedback=SimpleNamespace(violations=errors))

    # This independent provider supplies a result for the evaluated schedule only.
    scheduler = scheduler.with_twin(SimpleNamespace(recheck_full_plan=recheck))
    monkeypatch.setattr(scheduler, 'check', lambda trial: trial)
    result = scheduler.plan(intent)
    assert min(measured) == 0. and max(measured) >= 30.
    assert len(measured) <= value['planning']['max_checks']
    assert next(a.start_s for a in result.actions if a.goal_id == goal) >= 30.
    domain = next(r for r in result.diagnostics['gds_search_view']['goals'] if r['goal'] == goal)
    assert {v['start_s'] for v in domain['values']} == set(range(0, 40, 5))


def test_station_failure_depends_on_each_earlier_contact_and_every_spacecraft_observation():
    from types import SimpleNamespace
    from planner.plugins.scheduler.optimization.system_scheduler import StationFailure

    scope = StationFailure(frozenset({1, 2}), boundary_s=20., quantum_s=2.)
    def signature(scan=4, approach=8, terminal=10, omitted=False):
        rows = [SimpleNamespace(action=i, start=t, omitted=i == 2 and omitted)
                for i, t in enumerate((scan, approach, terminal))]
        return scope.signature(rows)
    observed = signature()
    assert observed == signature(terminal=12)
    assert observed != signature(approach=7)
    assert observed != signature(scan=10)
    assert observed != signature(terminal=9)
    assert observed != signature(omitted=True)
