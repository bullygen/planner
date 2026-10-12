"""Общие предпочтения L2 → native GDS; сценарная физика здесь не рассчитывается."""

from mission_planner.domain.preferences import action_suitability, pair_suitability
from mission_planner.errors import PlannerError


def install_preferences(problem, preferences, goals, *, origin_s, quantum_s, window=None):
    """Точные unary/pair функции; внешние immutable действия окна — константы."""
    if not preferences:
        return
    if not hasattr(problem, 'add_placement_suitability'):
        raise PlannerError('ENGINE_CAPABILITY_REQUIRED', 'Для soft constraints требуется GDS aps.3')
    indices = {goal.name: index for index, goal in enumerate(goals)}
    outside = {a.goal_id: a for a in window.preserved if a.goal_id not in indices} if window else {}
    for preference in preferences:
        if preference.expression['kind'] != 'precedence':
            for key in preference.goal_ids:
                if key in indices:
                    goal = goals[indices[key]]
                    def unary(placement, rule=preference, goal=goal):
                        return action_suitability(rule, start_s=origin_s + placement.start * quantum_s,
                                                  duration_s=goal.duration_s, parameters=goal.parameters)
                    problem.add_placement_suitability(indices[key], unary)
            continue
        before, after = preference.goal_ids
        if before in indices and after in indices:
            duration = goals[indices[before]].duration_s
            def pair(left, right, rule=preference, duration=duration):
                return pair_suitability(rule, before_start_s=origin_s + left.start * quantum_s,
                    before_duration_s=duration, after_start_s=origin_s + right.start * quantum_s)
            problem.add_pair_suitability(indices[before], indices[after], pair)
        elif before in outside and after in indices:
            fixed = outside[before]
            def after_fixed(placement, rule=preference, fixed=fixed):
                return pair_suitability(rule, before_start_s=fixed.start_s, before_duration_s=fixed.duration_s,
                                        after_start_s=origin_s + placement.start * quantum_s)
            problem.add_placement_suitability(indices[after], after_fixed)
        elif after in outside and before in indices:
            fixed, duration = outside[after], goals[indices[before]].duration_s
            def before_fixed(placement, rule=preference, fixed=fixed, duration=duration):
                return pair_suitability(rule, before_start_s=origin_s + placement.start * quantum_s,
                                        before_duration_s=duration, after_start_s=fixed.start_s)
            problem.add_placement_suitability(indices[before], before_fixed)
        # Обе цели вне окна либо одна optional отсутствует: оценка постоянна
        # или неприменима. Полный independent report всё равно учитывает её.
