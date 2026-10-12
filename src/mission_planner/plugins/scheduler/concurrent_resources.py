"""Общий L2 adapter ёмкостей/совместимости к GDS; без сценарной физики."""

from itertools import combinations

import gds

from mission_planner.domain.concurrent_resources import ConcurrentResources


class GdsConcurrentResources:
    def __init__(self, problem, configuration, goals, primary_names):
        self.policy = ConcurrentResources(configuration)
        self.indices = dict(primary_names)
        self.serial = not self.policy.explicit
        if self.serial:
            # Общая последовательная линия уже исключает любое наложение.
            # Не выделяем horizon-sized GDS traces для каждой станции/детектора.
            for goal in goals:
                if any(value > 1. for value in self.policy.demands(goal).values()):
                    self.policy.invalid('Потребление выше единицы требует явной ёмкости в concurrent_actions')
            return
        for name in sorted({r for goal in goals for r in self.policy.demands(goal)} - self.indices.keys()):
            resource = gds.Resource()
            resource.name, resource.capacity, resource.sequence = name, self.policy.capacity(name), False
            self.indices[name] = problem.add_resource(resource)

    def apply_mode(self, mode, goal, primary_name=None):
        demands = self.policy.demands(goal)
        if self.serial:
            mode.demands = []
            return
        mode.demands = [gds.Demand(self.indices[name], value) for name, value in demands.items() if name != primary_name]
        if primary_name in demands and demands[primary_name] != 1.:
            self.policy.invalid('Последовательная линия требует единичное потребление')
        if primary_name and (self.policy.capacity(primary_name) != 1. or self.policy.limits.get(primary_name, {}).get('unit', '1') != '1'):
            self.policy.invalid('Последовательная линия требует единичную ёмкость')

    def install(self, problem, goals, *, origin_s, quantum_s):
        for i, goal in enumerate(goals):
            demands = self.policy.demands(goal)
            self.policy.action_class(goal)
            if any(resource in self.policy.windows for resource in demands):
                def available(placement, goal=goal, demands=demands):
                    start = origin_s + placement.start * quantum_s
                    return float(all(self.policy.available(resource, start, start + goal.duration_s) for resource in demands))
                problem.add_placement_suitability(i, available)
        if not self.policy.explicit:
            return
        for i, j in combinations(range(len(goals)), 2):
            if self.policy.compatible(goals[i], goals[j]):
                continue
            def separated(first, second, a=goals[i], b=goals[j]):
                t1, t2 = first.start * quantum_s, second.start * quantum_s
                return float(t1 + a.duration_s <= t2 or t2 + b.duration_s <= t1)
            problem.add_pair_suitability(i, j, separated)
