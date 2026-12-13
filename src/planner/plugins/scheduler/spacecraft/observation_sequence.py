"""Check explicit preparation/calibration links without prescribing an experiment."""

from planner.domain import Violation

KINDS = {"science_scan", "calibration_scan", "service_scan"}
LINK_FIELDS = ("service_goal_id", "services_goal_id", "receiver_mode", "calibration_goal_id",
               "calibrates_goal_ids", "calibration_request")


def sequence_actions(schedule):
    """Select actions that declare observation dependencies, regardless of experiment ID."""
    return [action for action in schedule.actions if action.kind in KINDS and (
        schedule.scenario.scenario == "svlbi" or any(key in action.parameters for key in LINK_FIELDS))]


def sequence_violations(schedule, *, allow_pending=False, geometry_only=False):
    """Validate declared relationships; cadence, count, duration and order belong to the user.

    A preparation must finish before its dependent action. An upper gap or a
    particular calibration order is an explicit scheduling constraint. Calibration
    can serve any declared set of observations, including a single observation.
    """
    from planner.plugins.twin.spacecraft.radio.receiver_modes import mode_violations
    from planner.plugins.scheduler.spacecraft.calibrations.interferometry import calibration_violations

    actions = sequence_actions(schedule)
    by_goal = {action.goal_id: action for action in schedule.actions}
    goals = {goal.name: goal for goal in schedule.goals.get_items()}
    errors = mode_violations(schedule)

    def fail(code, message, action):
        errors.append(Violation(name=f"observation-link-{len(errors)}", code=code, message=message,
            activity_ids=[action.name], time_range=[action.start_s, action.get_end_s()]))

    for action in actions:
        params = action.parameters
        goal = goals.get(action.goal_id)
        if goal and any(params.get(key) != goal.parameters.get(key) for key in LINK_FIELDS):
            fail("0007_ACTION_LINK_CHANGED", "Связи действия отличаются от исходной цели", action)
        for field, expected_kind, reverse in (("service_goal_id", "service_scan", "services_goal_id"),
                                               ("calibration_goal_id", "calibration_scan", "calibrates_goal_ids")):
            if field not in params:
                continue
            reference = params[field]
            if not isinstance(reference, str) or not reference or reference == action.goal_id:
                fail("0008_ACTION_LINK_INVALID", "Ссылка должна указывать на другую цель", action)
                continue
            dependency = by_goal.get(reference)
            if dependency is None:
                # A simulator prefix contains only the goals already placed by
                # L2. The complete plan is checked again without allow_pending.
                if not (allow_pending and field == "calibration_goal_id"):
                    fail("0002_ACTION_DEPENDENCY_MISSING", "Не выполнена явно заданная зависимость", action)
                continue
            if dependency.kind != expected_kind:
                fail("0008_ACTION_LINK_INVALID", "Тип зависимого действия не соответствует ссылке", action)
                continue
            back = dependency.parameters.get(reverse)
            if back is not None and (back != action.goal_id if field == "service_goal_id" else
                                     not isinstance(back, list) or action.goal_id not in back):
                fail("0008_ACTION_LINK_INVALID", "Обратная ссылка не включает исходную цель", action)
            if field == "service_goal_id":
                if dependency.get_end_s() > action.start_s + 1e-8:
                    fail("0004_ACTION_DEPENDENCY_ORDER", "Подготовка должна закончиться до действия", action)
                if dependency.parameters.get("requires_pointing") and any(
                        dependency.parameters.get(key) != params.get(key)
                        for key in ("target_quaternion_wxyz", "pointing_tolerance_rad")):
                    fail("0011_ACTION_POINTING_MISMATCH", "Наведение подготовки отличается от наведения наблюдения", action)
            elif not set(params.get("bands", [])) <= set(dependency.parameters.get("bands", [])):
                fail("0176_CALIBRATION_BAND_MISMATCH", "Калибровка не покрывает заявленные полосы наблюдения", action)
        if "calibrates_goal_ids" in params:
            identifiers = params["calibrates_goal_ids"]
            if (not isinstance(identifiers, list) or not identifiers
                    or any(not isinstance(key, str) or not key or not allow_pending and key not in goals
                           for key in identifiers)
                    or len(set(identifiers)) != len(identifiers)):
                fail("0008_ACTION_LINK_INVALID", "Нужно явно перечислить различные калибруемые цели", action)
    if not errors:
        errors.extend(calibration_violations(schedule, geometry_only=geometry_only, allow_pending=allow_pending))
    return errors


def execution_dependencies(schedule, executed_actions, *, allow_pending=False):
    """Exclude an observation only when its explicitly declared dependency did not execute."""
    requested = sequence_actions(schedule)
    present = {action.goal_id for action in schedule.actions}
    usable = {action.goal_id for action in executed_actions}
    errors = []
    changed = True
    while changed:
        changed = False
        for action in requested:
            if action.goal_id not in usable:
                continue
            for field in ("service_goal_id", "calibration_goal_id"):
                reference = action.parameters.get(field)
                pending = field == "calibration_goal_id" and allow_pending and reference not in present
                if reference is not None and reference not in usable and not pending:
                    usable.remove(action.goal_id)
                    changed = True
                    errors.append(Violation(name=f"observation-dependency-{len(errors)}",
                        code="0003_ACTION_DEPENDENCY_NOT_EXECUTED", message="Явная зависимость не подтверждена L3",
                        activity_ids=[action.name], time_range=[action.start_s, action.get_end_s()]))
                    break
    return [action for action in executed_actions if action.goal_id in usable], errors
