"""Ограничения ёмкости и совместимости для GDS на уровне L2."""

from itertools import combinations

import gds

from planner.domain.plans.concurrent_resources import ConcurrentResources


def add_capacity(problem, name, capacity, *, initial_state=()):
    resource = gds.Resource()
    resource.name = name
    resource.capacity = capacity
    resource.sequence = False
    resource.initial_state = list(initial_state)
    return problem.add_resource(resource)


def goal_action(goal, demands, *, resource=0, duration_s=None):
    mode = gds.Mode()
    mode.resource = resource
    mode.duration = goal.duration_s if duration_s is None else duration_s
    mode.demands = demands
    action = gds.Action()
    action.name = goal.name
    action.priority = goal.priority
    action.optional = goal.optional
    action.modes = [mode]
    return action


def prepare_resources(problem, configuration, goals, primary_names, *, origin_s, quantum_s):
    """Связать потребности до создания действий, установить ограничения после."""
    policy = ConcurrentResources(configuration)
    indices = dict(primary_names)
    needs = [policy.demands(goal) for goal in goals]
    if policy.explicit:
        for name in sorted({name for row in needs for name in row} - indices.keys()):
            indices[name] = add_capacity(problem, name, policy.capacity(name))
    elif any(value > 1. for row in needs for value in row.values()):
        policy.invalid('Потребление выше единицы требует явной ёмкости в concurrent_actions')

    def demands(index, primary_name):
        if not policy.explicit:
            return []
        row = needs[index]
        if primary_name in row and row[primary_name] != 1.:
            policy.invalid('Последовательная линия требует единичное потребление')
        if primary_name and (policy.capacity(primary_name) != 1. or policy.limits.get(primary_name, {}).get('unit', '1') != '1'):
            policy.invalid('Последовательная линия требует единичную ёмкость')
        return [gds.Demand(indices[name], value) for name, value in row.items() if name != primary_name]

    def install():
        for i, (goal, demands) in enumerate(zip(goals, needs, strict=True)):
            policy.action_class(goal)
            if any(resource in policy.windows for resource in demands):
                def available(placement, goal=goal, demands=demands):
                    start = origin_s + placement.start * quantum_s
                    return float(all(policy.available(resource, start, start + goal.duration_s) for resource in demands))
                problem.add_placement_suitability(i, available)
        if not policy.explicit:
            return
        for i, j in combinations(range(len(goals)), 2):
            if policy.compatible(goals[i], goals[j]):
                continue
            def separated(first, second, a=goals[i], b=goals[j]):
                t1, t2 = first.start * quantum_s, second.start * quantum_s
                return float(t1 + a.duration_s <= t2 or t2 + b.duration_s <= t1)
            problem.add_pair_suitability(i, j, separated)

    return demands, install
