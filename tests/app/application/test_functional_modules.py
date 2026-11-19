"""Функции ячейки и установленного пакета используют одни MSB операции и реальный антенный L3."""

from planner.domain import Action


def action(intent, start):
    goal = intent.goals.get_items()[0]
    return Action(name=goal.name, goal_id=goal.name, target_id=goal.target_id, kind=goal.kind,
        start_s=start, duration_s=goal.duration_s, resources=goal.resources, parameters=goal.parameters)


def solve(intent, context):
    """Разместить один скан в явно заданное время."""
    return [action(intent, context.parameters['start_s'])]


PARAMETERS = {'type': 'object', 'properties': {'start_s': {'type': 'number', 'default': 60., 'minimum': 0}},
              'additionalProperties': False}

__test__ = False
