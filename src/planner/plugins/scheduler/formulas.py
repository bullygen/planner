"""Общие обязательные предикаты L2 → native GDS, отдельно от soft пригодности."""

from planner.domain.formula_constraints import formula_satisfied
from planner.domain.precedence import precedence_satisfied


def install_formula_constraints(problem, rules, goals, *, origin_s, quantum_s, trace=None):
    """False исключает конкретное размещение; omitted не является действием."""
    if not rules:
        return
    indices = {goal.name: index for index, goal in enumerate(goals)}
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


def install_precedence(problem, expression, goals, indices, *, origin_s, quantum_s):
    """Native присутствие/порядок + точная 0/1 функция физического разрыва.

    Округление ceil(duration/q)+ceil(gap/q) в общем случае неверно.
    Native Precedence(0,-1) запрещает after без before; pair уточняет gap.
    """
    import gds
    before, after = indices[expression['before']], indices[expression['after']]
    problem.add_precedence(gds.Precedence(before, after, 0, -1))
    duration = goals[before].duration_s
    def allowed(first, second):
        return float(precedence_satisfied(expression, origin_s + first.start * quantum_s,
                                          duration, origin_s + second.start * quantum_s))
    problem.add_pair_suitability(before, after, allowed)
