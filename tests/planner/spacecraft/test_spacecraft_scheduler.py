"""Контракт L2–L3: тестовый oracle проверяет причинность, не заменяя физику SOAP."""

import pytest

from planner.domain import (DynamicConstraintFeedback, EngineProfile, ExperimentIntent,
                                   Goals, ObservationGoal, ModelSnapshot, TimeWindow, TwinRunResult, Violation)
from planner.errors import PlannerError
from planner.plugins.scheduler.checker import check_schedule
from planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler


def intent():
    """Два разных наведения с известными окнами; mock принимает slew ≥2 s."""
    config = {"sources": [{"source_id": "s", "ra_rad": 0., "dec_rad": 0., "frame": "ICRF"}],
              "soap_payload": {"spacecraft": {"quaternion": [1., 0., 0., 0.], "angular_velocity": [0., 0., 0.]}},
              "transition": {"duration_grid_s": [1., 2.], "max_native_evaluations": 100,
                             "angular_rate_tolerance_rad_s": .001, "routine_parameters": {}},
              "gds": {"iterations": 20, "restarts": 1, "repair_steps": 20}, "constraints": []}
    snapshot = ModelSnapshot(frame="ICRF", name="fixture", domain="spacecraft", epoch_utc="2020-01-01T00:00:00Z",
                                horizon_s=20., time_quantum_s=1., config=config,
                                profile=EngineProfile(observation="eop", science="fisher", name="test", twin="soap"))
    goals = Goals(name="goals")
    for index, quaternion in enumerate(([0., 1., 0., 0.], [0., 0., 1., 0.])):
        goals.add(ObservationGoal(name=f"obs-{index}", kind="point", target_id="s", duration_s=2., resources=["spacecraft"],
                                  windows=[TimeWindow(name="window", start_s=5. + index * 8, end_s=7. + index * 8)],
                                  parameters={"target_quaternion_wxyz": quaternion, "pointing_tolerance_rad": .01,
                                              "produces_observations": True, "soap": {"kind": "none"}}))
    return ExperimentIntent(name="intent", snapshot=snapshot, goals=goals)


class ReplayFixture:
    """Детерминированная подстановка для проверки GDS API без запуска simulator."""

    def __init__(self, fail_second=False):
        self.calls, self.fail_second = [], fail_second

    def provenance_inputs(self):
        """Явно объявленные входы подставной модели для безопасного кэша L2."""
        return {"source_kind": "synthetic", "fail_second": self.fail_second, "slew_threshold_s": 2.}

    def simulate_nominal(self, schedule, seed):
        """Состояние возникает из полного prefix; второй scan может исчерпать ресурс."""
        self.calls.append(schedule.clone())
        quaternion, errors, observed = [1., 0., 0., 0.], [], 0
        for action in sorted(schedule.actions, key=lambda a: a.start_s):
            if action.kind == "slew" and action.duration_s >= 2:
                quaternion = action.parameters["target_quaternion_wxyz"]
            elif action.parameters.get("produces_observations"):
                observed += 1
                if quaternion != action.parameters["target_quaternion_wxyz"]:
                    errors.append(Violation(name="pointing", code="POINTING", message="fixture"))
        if self.fail_second and observed > 1:
            errors.append(Violation(name="resource", code="0118_BATTERY_RESERVE", message="fixture"))
        return TwinRunResult(name="fixture", schedule=schedule, success=not errors,
                             final_state={"quaternion_wxyz": quaternion, "angular_velocity_body_rad_s": [0., 0., 0.]},
                             feedback=DynamicConstraintFeedback(name="feedback", violations=errors))


def test_compile_does_not_invoke_native_and_plan_preserves_both_transitions():
    """Компиляция не запускает native для каждого слота; итог сохраняет slew и prefix."""
    model = ReplayFixture()
    scheduler = GdsScheduler(twin=model)
    source = intent()
    problem, _ = scheduler.compile(source)
    problem.compile()
    assert not model.calls
    result = scheduler.plan(source)
    assert result.status == "FEASIBLE", result.to_dict()
    counters = result.diagnostics["gds_counters"]
    assert counters["transition_provider_calls"] > 0 and counters["operation_provider_calls"] > 0
    assert counters["configured_restart_limits"] == {"1": 1} and counters["actual_restarts"] == 0
    slews = [a for a in result.actions if a.kind == "slew"]
    assert len(slews) == 2 and all(a.duration_s == 2 for a in slews)
    assert len(result.goals.get_items()) == 4
    assert [a.kind for a in model.calls[-1].actions] == ["slew", "point", "slew", "point"]
    assert any(len(s.actions) == 4 for s in model.calls)
    repaired = scheduler.repair(result, DynamicConstraintFeedback(name="none"))
    assert repaired.status == "FEASIBLE"
    assert len(repaired.actions) == 4  # автопереходы не размножаются при repair


def test_resource_failure_cannot_become_structural_feasibility():
    """При неудаче полного prefix формально непересекающиеся интервалы недостаточны."""
    good = GdsScheduler(twin=ReplayFixture()).plan(intent())
    checked = check_schedule(good, dynamics=True, twin=ReplayFixture(fail_second=True))
    assert checked.status == "INFEASIBLE" and checked.checked_hash is None
    assert checked.violations[0].code == "0118_BATTERY_RESERVE"


def test_native_budget_exhaustion_is_explicit():
    """Лимит вычислений не выдаётся за физическое доказательство infeasible."""
    source = intent()
    source.snapshot.config["transition"]["max_native_evaluations"] = 1
    with pytest.raises(PlannerError, match="COMPUTE_BUDGET"):
        GdsScheduler(twin=ReplayFixture()).plan(source)


def test_duration_skips_native_when_measured_transition_cannot_fit():
    """GDS спрашивает duration и после failed placement; известный срок достаточен для отказа."""
    import gds
    from planner.plugins.scheduler.spacecraft.dynamics.callbacks import SpacecraftCallbacks
    source, model = intent(), ReplayFixture()
    callback = SpacecraftCallbacks(source.snapshot, source.goals.get_items(), model)
    request = gds.DurationRequest()
    request.after, request.start_seconds, request.state = 0, 0., [1.]
    transition = callback.transition(request)
    assert transition.seconds == 2. and transition.status == gds.DurationStatus.FEASIBLE
    before = callback.native_evaluations
    request.start_seconds = 1.
    assert callback.operation(request).status == gds.DurationStatus.INFEASIBLE
    assert callback.native_evaluations == before
    request.start_seconds, request.state = 5., transition.end_state
    assert callback.operation(request).status == gds.DurationStatus.FEASIBLE
    assert callback.native_evaluations == before + 1


def test_frozen_spacecraft_prefix_preserves_distinct_action_and_goal_ids():
    """Block action names отличаются от goal IDs; prefix replay обязан сохранить запись."""
    from planner.domain import BlockContract
    from planner.domain.hierarchy import configuration_hash
    from planner.domain.plans import freeze_selection, insert_block
    model = ReplayFixture()
    scheduler = GdsScheduler(twin=model)
    source = scheduler.plan(intent())
    contract = BlockContract(name="contract", validated_config_hashes=[configuration_hash(source.snapshot)])
    block = freeze_selection(source, [a.name for a in source.actions], name="block", contract=contract)
    target = source.clone()
    target.set({"name": "target", "actions": [], "status": "DRAFT", "checked_hash": None})
    placed = insert_block(target, block, 0., {}, name="placed", placement_id="repeat",
                          goal_mapping={a.goal_id: a.goal_id for a in source.actions})
    model.calls.clear()
    result = scheduler.repair(placed, DynamicConstraintFeedback(name="unchanged"))
    assert result.status == "FEASIBLE", [v.to_dict() for v in result.violations]
    assert [a.to_dict() for a in result.actions] == [a.to_dict() for a in placed.actions]
    assert all(a.name.startswith("repeat:") for s in model.calls for a in s.actions)
    assert any(len(s.actions) == 4 for s in model.calls)


def test_spacecraft_local_window_replays_original_prefix_at_absolute_times():
    model = ReplayFixture()
    solver = GdsScheduler(twin=model)
    plan = solver.plan(intent())
    original_prefix = [a.to_dict() for a in plan.actions if a.get_end_s() <= 7.]
    plan.snapshot.config["max_gds_grid_cells"] = 15
    model.calls.clear()
    repaired = solver.repair(plan, DynamicConstraintFeedback(name="feedback"), window_s=[7., 20.], goal_ids=["obs-1"])
    assert repaired.status == "FEASIBLE", repaired.to_dict()
    assert repaired.diagnostics["gds_grid_cells"] == 13
    assert [a.to_dict() for a in repaired.actions if a.get_end_s() <= 7.] == original_prefix
    assert all([a.to_dict() for a in call.actions if a.get_end_s() <= 7.] == original_prefix for call in model.calls)
    assert any(a.start_s == 13. and a.goal_id == "obs-1" for call in model.calls for a in call.actions)
    assert all(a.start_s >= 7 for a in repaired.actions if a.goal_id == "slew-to-obs-1")
    # Ошибка downstream должна отвергнуть полный результат, даже если локальная сетка решена.
    rejected = GdsScheduler(twin=ReplayFixture(fail_second=True)).repair(
        plan, DynamicConstraintFeedback(name="feedback"), window_s=[7., 20.], goal_ids=["obs-1"])
    assert rejected.status != "FEASIBLE"


def test_explicit_idle_holds_are_replayed_saved_and_rebuilt_by_repair():
    """GDS callbacks и конечный L3 получают одни и те же команды в паузах."""
    source = intent()
    source.snapshot.config['transition']['idle_hold_parameters'] = {'additional_power_w': 17.}
    for goal in source.goals.get_items():
        goal.parameters['soap'] = {'kind': 'stop'}
    original = source.to_dict()
    model = ReplayFixture()
    solver = GdsScheduler(twin=model)
    result = solver.plan(source)
    assert result.status == 'FEASIBLE'
    holds = [a for a in result.actions if a.kind == 'attitude_hold']
    assert [(a.start_s, a.get_end_s()) for a in holds] == [(2., 5.), (9., 13.)]
    assert all(a.parameters['additional_power_w'] == 17. and not a.parameters['produces_observations'] for a in holds)
    assert all(result.goals.get(a.goal_id).parameters == a.parameters for a in holds)
    assert any(any(a.kind == 'attitude_hold' for a in call.actions) for call in model.calls[:-1])
    assert [a.to_dict() for a in model.calls[-1].actions] == [a.to_dict() for a in result.actions]
    repaired = solver.repair(result, DynamicConstraintFeedback(name='unchanged'))
    assert repaired.status == 'FEASIBLE'
    assert [a.to_dict() for a in repaired.actions] == [a.to_dict() for a in result.actions]
    assert source.to_dict() == original

    # При переносе наблюдения прежнее удержание заканчивается слишком рано.
    result.goals.get('obs-1').windows = [TimeWindow(name='later', start_s=15., end_s=17.)]
    original = result.to_dict()
    feedback = DynamicConstraintFeedback(name='local')
    for selected in (['obs-1'], None):
        local = solver.repair(result, feedback, window_s=[7., 20.], goal_ids=selected)
        assert local.status == 'FEASIBLE'
        assert local.diagnostics['gds_grid_cells'] == 13
        assert [(a.start_s, a.get_end_s()) for a in local.actions if a.kind == 'attitude_hold'] == [(2., 5.), (9., 15.)]
        assert [a.to_dict() for a in local.actions] == [a.to_dict() for a in model.calls[-1].actions]
    with pytest.raises(PlannerError, match='PLANNING_WINDOW_INVALID'):
        solver.repair(result, feedback, window_s=[7., 20.], goal_ids=[holds[1].goal_id])
    assert result.to_dict() == original


def test_idle_holds_require_explicit_power_and_do_not_rewrite_scan_gaps():
    """Незаданный режим сохраняет прежнее поведение; scan не получает stop на стыке."""
    from planner.domain import Action
    from planner.plugins.scheduler.spacecraft.dynamics.controls import idle_hold_actions
    source = intent()
    goal = source.goals.get_items()[0]
    action = Action(name=goal.name, goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
                    start_s=5., duration_s=goal.duration_s, resources=goal.resources, parameters=goal.parameters)
    action.parameters['soap'] = {'kind': 'stop'}
    assert not idle_hold_actions([action], source.snapshot.config)
    for invalid in ({}, {'additional_power_w': -1.}, {'additional_power_w': float('nan')},
                    {'additional_power_w': True}, {'additional_power_w': 10**400}):
        source.snapshot.config['transition']['idle_hold_parameters'] = invalid
        with pytest.raises(PlannerError, match='IDLE_HOLD_CONFIG_INVALID'):
            idle_hold_actions([action], source.snapshot.config)
    source.snapshot.config['transition']['idle_hold_parameters'] = {'additional_power_w': 20.}
    hold = idle_hold_actions([action], source.snapshot.config)[0]
    assert [hold.start_s, hold.get_end_s()] == [0., 5.]
    action.parameters['soap'] = {'kind': 'scan'}
    assert not idle_hold_actions([action], source.snapshot.config)


def test_native_prefix_cache_normalizes_gds_float_indices_without_truncation():
    """Одинаковый prefix из Python и GDS double-state не рассчитывается повторно."""
    from planner.plugins.scheduler.spacecraft.dynamics.callbacks import SpacecraftCallbacks
    source, model = intent(), ReplayFixture()
    callback = SpacecraftCallbacks(source.snapshot, source.goals.get_items(), model)
    first = callback.replay([(-1, 0, 2)], 2)
    second = callback.replay([(-1., 0., 2.)], 2.)
    assert first == second and model.calls and callback.native_evaluations == 1
    goal = source.goals.get_items()[0]
    assert callback.aligned(first['final_state'], goal)
    for bad in ([10**400, 0, 0, 0], [10**200, 0, 0, 0]):
        assert not callback.aligned({**first['final_state'], 'quaternion_wxyz': bad}, goal)
    assert not callback.aligned({**first['final_state'], 'angular_velocity_body_rad_s': [10**200, 0, 0]}, goal)
    with pytest.raises(PlannerError, match='GDS_STATE_INVALID'):
        callback.replay([(-1.1, 0., 2.)], 2.)
    # В размещениях есть только цели. Отрицательный индекс поворота допустим лишь в журнале.
    parallel = SpacecraftCallbacks(source.snapshot, source.goals.get_items(), model, parallel=True)
    for index in (0.5, -1., 2., float('nan')):
        with pytest.raises(PlannerError, match='0471_GDS_STATE_INVALID'):
            parallel.replay([], 2., context=(index, 0., 2.))
    assert parallel.native_evaluations == 0
    assert len(model.calls) == 1


@pytest.fixture
def bound_callbacks(monkeypatch):
    from planner.plugins.scheduler.spacecraft.dynamics import callbacks
    install = callbacks.install_callbacks
    providers = []
    def capture(*args, **kwargs):
        providers.append(install(*args, **kwargs))
        return providers[-1]
    monkeypatch.setattr(callbacks, "install_callbacks", capture)
    return providers


def test_native_turn_probe_leaves_time_for_the_requested_exposure(monkeypatch, bound_callbacks):
    import gds

    study = intent()
    del study.snapshot.config['transition']['duration_grid_s']
    goals = study.goals.get_items()
    goal = goals[0]
    seen = []
    class ProbeReached(Exception):
        pass

    def record(records, horizon_s, *args, **kwargs):
        seen.append((records, horizon_s))
        raise ProbeReached

    request = gds.DurationRequest()
    request.after, request.start_seconds, request.state = 0, 0., [1.]
    for windows, deadline in ((goal.windows, 5.), ([], 18.)):
        goal.windows = windows
        GdsScheduler(twin=ReplayFixture()).compile(study)
        callbacks = bound_callbacks[-1]
        monkeypatch.setattr(callbacks, 'replay', record)
        with pytest.raises(ProbeReached):
            callbacks.transition(request)
        assert seen[-1] == ([(-1, 0., deadline)], deadline)
    # GDS has already placed the exposure. Only the time before it is available for the turn.
    from types import SimpleNamespace
    placed = SimpleNamespace(after=request.after, start_seconds=request.start_seconds, state=request.state,
                             context=[0., 3., goal.duration_s], context_version="spacecraft-placement-v1")
    with pytest.raises(ProbeReached):
        callbacks.transition(placed)
    assert seen[-1] == ([(-1, 0., 3.)], 3.)


def test_native_search_retains_a_verified_placement_after_the_soap_budget(bound_callbacks):
    study = intent()
    second = study.goals.get('obs-1')
    second.windows[0].end_s += 1.
    problem, _ = GdsScheduler(twin=ReplayFixture()).compile(study)
    compiled = problem.compile()
    assert compiled.domain_sizes == [1, 2]
    assert compiled.evaluate_summary([0, 0]).feasible
    callbacks = bound_callbacks[-1]
    callbacks.budget = callbacks.native_evaluations
    assert not compiled.evaluate_summary([0, 1]).feasible
    assert compiled.evaluate_summary([0, 0]).feasible
    assert callbacks.native_evaluations == callbacks.budget
    assert 'TIMEOUT' in callbacks.unconfirmed_statuses
