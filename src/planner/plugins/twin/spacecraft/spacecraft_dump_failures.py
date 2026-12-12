"""An explicit changed recovery requirement; native propulsion is still measured by SOAP."""

import math

from planner.domain import DynamicConstraintFeedback
from planner.physics.spacecraft.propulsion import DUMP_FAILURE_KIND
from planner.physics.spacecraft.propulsion import compile_events as compile_events
from planner.physics.spacecraft.propulsion import stabilization_after_dump, stabilization_policies

KIND = DUMP_FAILURE_KIND


def repair_feedback(schedule):
    """Точное входное правило проекта уже известно до нового причинного прогона."""
    policies = stabilization_policies(schedule.scenario)
    durations = {}
    quantum = schedule.scenario.time_quantum_s
    # Тот же допуск сетки, что при переводе измерений в dump_feedback.
    for goal in schedule.goals.get_items():
        if goal.name in policies:
            required = stabilization_after_dump(0., policy=policies[goal.name])
            durations[goal.parameters['stabilization_goal_id']] = math.ceil((required - 1e-8) / quantum) * quantum
    return DynamicConstraintFeedback(name='dump-stabilization-requirement', realized_durations=durations)
