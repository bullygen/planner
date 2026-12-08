"""A first chronological placement using the actual compiled domains.

GDS receives domain indices. The initial assignment never changes its domains or
constraints and is verified by the same solver and physical checks as any other.
"""
from graphlib import CycleError, TopologicalSorter
from heapq import heappop, heappush
import math
from types import SimpleNamespace

import gds


def measured_starts(violations):
    """Earliest starts reported by the selected pointing model for this proposal."""
    result = {}
    fields = {'SLEW_TOO_LONG': 'required_start_s', 'SYSTEM_POINTING_GAP': 'earliest_start_s'}
    for error in violations:
        key = fields.get(error['code'])
        if key and isinstance(error.get('observed'), dict):
            start = error['observed'].get(key)
            if type(start) in (float, int) and math.isfinite(start):
                for goal in error['activity_ids']:
                    result[goal] = max(start, result.get(goal, 0.))
    return result


def greedy_assignment(compiled, goals, precedences, quantum, *, providers=None, not_before=None, order_by_start=None):
    """Place the prerequisites first, then choose the earliest reachable slot."""
    if not goals or all(goal.windows for goal in goals):
        return []
    by_name = {goal.name: index for index, goal in enumerate(goals)}
    dependencies = {index: [] for index in by_name.values()}
    for rule in precedences:
        expr = rule['expression']
        before, after = by_name.get(expr['before']), by_name.get(expr['after'])
        if before is None or after is None:
            continue
        dependencies[after].append((before, expr))
    graph = {index: [before for before, _ in rules] for index, rules in dependencies.items()}
    order = TopologicalSorter(graph)
    try:
        order.prepare()
    except CycleError:
        return []
    initial, ends, free = [0] * len(goals), {}, {}
    state, transition, operation = providers or (None, None, None)
    ready = 0.
    bounds = dict(not_before or {})
    if bounds:
        for after in reversed(tuple(TopologicalSorter(graph).static_order())):
            if goals[after].name not in bounds:
                continue
            for before, expr in dependencies[after]:
                if 'max_gap_s' in expr:
                    required = bounds[goals[after].name] - expr['max_gap_s'] - goals[before].duration_s
                    bounds[goals[before].name] = max(bounds.get(goals[before].name, 0.), required)
    suggested_starts = order_by_start or {}
    available = []
    while order.is_active():
        for candidate in order.get_ready():
            deadline = min((ends[before] + expr['max_gap_s'] for before, expr in dependencies[candidate]
                            if 'max_gap_s' in expr), default=math.inf)
            heappush(available, (deadline, suggested_starts.get(goals[candidate].name, 0.), candidate))
        latest, _, index = heappop(available)
        goal = goals[index]
        earliest = max((free.get(name, 0.) for name in goal.resources), default=0.)
        earliest = max(earliest, bounds.get(goal.name, 0.))
        for before, expr in dependencies[index]:
            earliest = max(earliest, ends[before] + expr.get('min_gap_s', 0.))
        if transition:
            move = transition(SimpleNamespace(after=index, start_seconds=ready, state=state, context=()))
            if move.status != gds.DurationStatus.FEASIBLE:
                return []
            earliest = max(earliest, ready + move.seconds)
            state = move.end_state
        columns = compiled.domain_columns(index)
        choices = zip(memoryview(columns['start']), memoryview(columns['omitted']))
        chosen = next(((i, slot * quantum) for i, (slot, omit) in enumerate(choices)
                       if not omit and earliest <= slot * quantum <= latest), None)
        if chosen is None:
            return []
        choice, start = chosen
        initial[index] = choice
        ends[index] = start + goal.duration_s
        for resource in goal.resources:
            free[resource] = ends[index]
        if operation:
            execution = operation(SimpleNamespace(after=index, start_seconds=start, state=state, context=()))
            if execution.status != gds.DurationStatus.FEASIBLE:
                return []
            state, ready = execution.end_state, ends[index]
        order.done(index)
    return initial
