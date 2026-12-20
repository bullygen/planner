"""КРСДБ. Пары калибровочных сканов и обслуживания в локальном окне."""


def calibration_targets(intent, window=None):
    """Переназначать свободные калибровки и явно связанное с ними обслуживание."""
    if intent.snapshot.domain != "svlbi":
        return []
    fixed = {a["goal_id"] for a in intent.snapshot.config.get("locked_actions", [])}
    targets = []
    for goal in intent.goals.get_all().values():
        if goal.kind != "calibration_scan" or not (goal.parameters.get("calibration_request")
                or intent.snapshot.config.get("svlbi_calibration") or not intent.snapshot.sandbox):
            continue
        pair = {goal.name}
        if goal.parameters.get("service_goal_id") is not None:
            pair.add(goal.parameters["service_goal_id"])
        if pair & fixed or window and not pair <= window.selected:
            continue
        targets.append(goal)
    return targets


def bind_pair(goals, option):
    """Поменять цель и её обслуживание без изменения ID и пользовательских связей."""
    for key in ("goal", "service"):
        replacement = option[key]
        if replacement is not None:
            current = goals.get(replacement.name)
            current.target_id, current.duration_s = replacement.target_id, replacement.duration_s
            current.parameters, current.windows = replacement.parameters, replacement.windows
