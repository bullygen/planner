"""Общие обязательные предикаты L2 для GDS, отдельно от soft пригодности."""

import math

from planner.domain.formula_constraints import formula_satisfied
from planner.domain.precedence import precedence_satisfied


def install_formula_constraints(problem, rules, goals, indices, *, origin_s, quantum_s, trace=None):
    """False исключает конкретное размещение; omitted не является действием."""
    for rule in rules:
        for key in rule.goal_ids:
            if key not in indices:
                continue  # Immutable соседи проверяются независимым полным checker.
            goal = goals[indices[key]]
            def allowed(placement, rule=rule, goal=goal):
                value = float(formula_satisfied(rule, start_s=origin_s + placement.start * quantum_s,
                                                duration_s=goal.duration_s, parameters=goal.parameters))
                if trace is not None:
                    trace.observe('hard_predicate', rule.reference, goal.name, placement.start, value)
                return value
            problem.add_placement_suitability(indices[key], allowed)


def last_start_slot(finish, duration, quantum, *, origin=0., latest=math.inf):
    """Проверить конец действия так же, как check_schedule, без допуска за границей окна."""
    start = finish - duration
    if latest < start:
        return math.floor((latest - origin) / quantum)
    # Вычитание может занизить старт, когда экспозиция заканчивается точно на границе.
    slot = math.ceil((start - origin) / quantum)
    if origin + slot * quantum + duration > finish:
        return slot - 1
    return slot


def grid_windows(goal, lower, upper, quantum, *, origin=0., latest=math.inf,
                 last_allowed=math.inf, horizon=None):
    """Пересечь окна со сроками, затем округлить последний старт и прибавить длину в слотах."""
    import gds
    length = gds.duration_slots(goal.duration_s, quantum)
    windows = []
    intervals = [(w.start_s, w.end_s) for w in goal.windows] or [(0., upper)]
    for begin, end in intervals:
        start, finish = max(lower, begin), min(upper, end)
        if horizon is None and start + goal.duration_s > finish:
            continue
        first = math.ceil((start - origin) / quantum)
        last = min(last_allowed, last_start_slot(finish, goal.duration_s, quantum, origin=origin, latest=latest))
        if first <= last:
            windows.append(gds.Window(first, last + length if horizon is None else min(horizon, last + length)))
    return windows


def precedence_bounds(goals, rules, horizon_s, *, earliest=None, deadlines=None):
    """Propagate only bounds implied by goal duration, deadlines and required predecessors."""
    from graphlib import CycleError, TopologicalSorter
    by_name = {g.name:g for g in goals}
    before = {name:[] for name in by_name}
    for rule in rules:
        relation = rule.get('expression', {})
        if rule.get('kind') == 'soft' or relation.get('kind') != 'precedence':
            continue
        a, b = relation['before'], relation['after']
        if a in by_name and b in by_name:
            before[b].append((a, by_name[a].duration_s + relation.get('min_gap_s', 0.)))
    try:
        order = tuple(TopologicalSorter({n:[a for a,_ in links] for n,links in before.items()}).static_order())
    except CycleError:
        return {}  # Presence and cyclic constraints remain in the native GDS problem.
    lower, upper = {}, {}
    for g in goals:
        lower[g.name] = max((earliest or {}).get(g.name, 0.), min((w.start_s for w in g.windows), default=0.))
        end = min((deadlines or {}).get(g.name, horizon_s), max((w.end_s for w in g.windows), default=horizon_s))
        upper[g.name] = end - g.duration_s
    required = {g.name for g in goals if not g.optional}
    for b in order:
        for a, distance in before[b]:
            lower[b] = max(lower[b], lower[a] + distance)
    for b in reversed(order):
        if b in required:
            for a, distance in before[b]:
                required.add(a)
                upper[a] = min(upper[a], upper[b] - distance)
    return {n:(lower[n], upper[n]) for n in by_name}


def install_precedence(problem, expression, goals, indices, *, origin_s, quantum_s):
    """Use native slot gaps when the physical durations are exact on this grid."""
    import gds
    before, after = indices[expression['before']], indices[expression['after']]
    duration = goals[before].duration_s
    minimum, maximum = expression.get('min_gap_s', 0.), expression.get('max_gap_s')
    if all(float(x).is_integer() for x in (origin_s, quantum_s, duration, minimum, *(() if maximum is None else (maximum,)))):
        low = -(-int(duration + minimum) // int(quantum_s)) - gds.duration_slots(duration, quantum_s)
        high = -1 if maximum is None else int(duration + maximum) // int(quantum_s) - gds.duration_slots(duration, quantum_s)
        if maximum is None or high >= low:
            problem.add_precedence(gds.Precedence(before, after, low, high))
            return
    # Fractional SI gaps use the same boundary comparison as the independent checker.
    problem.add_precedence(gds.Precedence(before, after, 0, -1))
    def allowed(first, second):
        return float(precedence_satisfied(expression, origin_s + first.start * quantum_s,
                                          duration, origin_s + second.start * quantum_s))
    problem.add_pair_suitability(before, after, allowed)
