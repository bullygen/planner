"""Eliminate starts fixed by exact adjacency on one exclusive GDS resource."""
from itertools import groupby

import gds


def _chains(indices, edges):
    successors, predecessors = {}, {}
    for edge in edges:
        if edge.get('max_gap_s') != 0. or edge['before'] not in indices or edge['after'] not in indices:
            continue
        left, right = indices[edge['before']], indices[edge['after']]
        if left in successors and successors[left] != right or right in predecessors and predecessors[right] != left:
            return None
        successors[left], predecessors[right] = right, left
    if not successors:
        return None
    groups = []
    for first in range(len(indices)):
        if first not in predecessors:
            members = [first]
            while members[-1] in successors:
                members.append(successors[members[-1]])
            groups.append(members)
    if sum(map(len, groups)) != len(indices):
        return None  # Cycle of required positive-duration placements.
    return groups


def contiguous_problem(original, compiled, goals, rules):
    """Return the equivalent grouped GDS problem and its map to the original domains."""
    quantum = original.slot_seconds
    indices = {goal.name:index for index,goal in enumerate(goals)}
    lengths = [gds.duration_slots(g.duration_s, quantum) for g in goals]
    if (len(original.resources) != 1 or not original.resources[0].sequence or original.resources[0].capacity != 1.
            or any(len(a.modes) != 1 or a.modes[0].resource != 0 or a.suitability for a in original.actions)
            or any(rule.get('kind') == 'soft' for rule in rules)
            or any(g.optional or g.duration_s != n * quantum for g,n in zip(goals, lengths))):
        return None
    edges = [rule['expression'] for rule in rules if rule.get('kind') != 'soft'
             and rule.get('expression', {}).get('kind') == 'precedence']
    groups = _chains(indices, edges)
    if groups is None:
        return None
    positions = []
    for i, length in enumerate(lengths):
        data = compiled.domain_columns(i)
        starts = memoryview(data['start'])
        if any(memoryview(data['omitted'])) or len(set(starts)) != len(starts):
            return None
        if any(end - start != length for start,end in zip(starts,memoryview(data['end']))):
            return None
        positions.append({start:index for index,start in enumerate(starts)})
    group_for = {}
    offsets = {}
    spans = []
    reduced = gds.Problem(original.horizon, quantum)
    resource = gds.Resource()
    resource.name = original.resources[0].name
    resource.capacity = 1.
    resource.sequence = True
    reduced.add_resource(resource)
    for group_index, group in enumerate(groups):
        starts = set(positions[group[0]])
        offset = 0
        for i in group:
            offsets[i], group_for[i] = offset, group_index
            starts.intersection_update(start-offset for start in positions[i])
            offset += lengths[i]
        if not starts:
            return None
        spans.append(offset)
        mode = gds.Mode()
        mode.resource = 0
        mode.duration = offset * quantum
        action = gds.Action()
        action.name = ' + '.join(goals[i].name for i in group)
        action.modes = [mode]
        windows = []
        for _, run in groupby(enumerate(sorted(starts)), key=lambda entry:entry[1]-entry[0]):
            consecutive = [start for _,start in run]
            windows.append(gds.Window(consecutive[0], consecutive[-1] + offset))
        action.windows = windows
        reduced.add_action(action)
    separations = []
    for edge in edges:
        if edge['before'] not in indices or edge['after'] not in indices:
            continue
        a, b = indices[edge['before']], indices[edge['after']]
        left, right = group_for[a], group_for[b]
        if left == right:
            continue
        offset = offsets[a] + lengths[a] - offsets[b] - spans[left]
        # Fractional bounds remain in the original problem's exact SI comparison.
        minimum = edge.get('min_gap_s', 0.) / quantum
        maximum = edge['max_gap_s'] / quantum if 'max_gap_s' in edge else None
        low = max(0, offset + int(minimum)) if float(minimum).is_integer() else 0
        high = -1
        if maximum is not None and float(maximum).is_integer():
            high = offset + int(maximum)
            if high < low:
                return None
        reduced.add_precedence(gds.Precedence(left, right, low, high))
        separations.append((left,right,low,high))

    def expand(chosen):
        starts = {p.action:p.start for p in chosen}
        return [positions[i][starts[group_for[i]] + offsets[i]] if group_for[i] in starts else -1
                for i in range(len(goals))]

    def validate(chosen):
        if len(chosen) != len(groups):
            return []  # Native GDS has already reported an unassigned mandatory group.
        ordered = sorted(chosen, key=lambda p:p.start)
        if any(a.end > b.start for a,b in zip(ordered, ordered[1:])):
            return []  # Overlap on the single exclusive resource.
        placed = {p.action:p for p in chosen}
        for left,right,low,high in separations:
            gap = placed[right].start - placed[left].end
            if gap < low or high >= 0 and gap > high:
                return []  # Constraint is installed on the native problem above.
        result = compiled.evaluate_summary(expand(chosen))
        errors = []
        for original_error in result.violations:
            error = gds.Violation()
            error.kind, error.message = original_error.kind, original_error.message
            error.magnitude = original_error.magnitude
            error.begin, error.end = original_error.begin, original_error.end
            error.actions = sorted({group_for[i] for i in original_error.actions})
            errors.append(error)
        return errors

    reduced.set_schedule_validator(validate, 'physical-members-v1')
    return reduced, expand
