"""Spacecraft §23 / svlbi: явные категории целей L1, без порога priority."""

from planner.errors import PlannerError


def observation_goals(goals):
    """L2–L4 отбирают только явно обозначенные научные цели."""
    return {g.name: g for g in goals if g.parameters.get('produces_observations')}


def exposure_actions(self, schedule):
    """Исполнение целей наблюдений. Пригодность измерений определяет только L4."""
    goals = observation_goals(schedule.goals.get_items())
    return [action.name for action in schedule.actions if action.goal_id in goals]


def labels(goal):
    """Числовой priority и признак важной программы имеют разный смысл."""
    result = {key: goal.parameters.get(key, False) for key in ('high_priority', 'critical')}
    if any(type(value) is not bool for value in result.values()):
        raise PlannerError('PROGRAM_CATEGORY_INVALID', 'high_priority и critical должны быть boolean', goal=goal.name)
    if result['high_priority'] and not goal.parameters.get('produces_observations'):
        raise PlannerError('PROGRAM_CATEGORY_INVALID', 'high_priority отмечает научную цель; для служебной используйте critical', goal=goal.name)
    return result


def validate(scenario, goals):
    """Вызывается до вычислений; другие приборы свободны в своих parameters."""
    if scenario.scenario in ('spacecraft', 'svlbi'):
        for goal in goals:
            labels(goal)
