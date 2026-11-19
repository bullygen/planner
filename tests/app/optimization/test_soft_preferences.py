"""Точные таблицы на 1–2 действиях; без SOAP, науки, каталогов и нагрузки."""

import gds

from planner.domain import Action, ScheduleCandidate, TimeWindow
from tests.app.fixtures.antenna import demo_intent


def intent(count=1):
    value = demo_intent(scan_count=count)
    value.decisions = {}
    value.scenario.horizon_s = 10.
    value.scenario.time_quantum_s = 1.
    value.scenario.config['scan_duration_range_s'] = [1., 10.]
    value.scenario.config['gds'] = {'iterations': 10, 'restarts': 3, 'repair_steps': 5}
    for goal in value.goals.get_items():
        goal.duration_s = 2.
        goal.windows = [TimeWindow(name='tiny', start_s=0., end_s=10.)]
    return value


def plan(value, starts):
    actions = [Action(name=goal.name, goal_id=goal.name, kind=goal.kind, target_id=goal.target_id,
                      resources=goal.resources, duration_s=goal.duration_s, start_s=start, parameters=goal.parameters)
               for goal, start in zip(value.goals.get_items(), starts)]
    return ScheduleCandidate(name='tiny-plan', scenario=value.scenario, goals=value.goals, blocks=value.blocks, actions=actions)

__test__ = False
