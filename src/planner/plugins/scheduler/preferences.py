"""Общие предпочтения L2 → native GDS; сценарная физика здесь не рассчитывается."""

from planner.domain.preferences import action_suitability, pair_suitability


class SuitabilityTrace:
    """Keep actual unary callback values and supplied slot weights, bounded per solve."""

    def __init__(self, horizon, origin_s, quantum_s):
        self.horizon, self.origin_s, self.quantum_s = horizon, origin_s, quantum_s
        self.series = {}
        self.buckets = 0
        self.partial = False

    def observe(self, source, constraint, goal, slot, score):
        key = (source, constraint, goal)
        bin_id = min(159, int(slot * 160 / max(1,self.horizon)))
        bins = self.series.get(key)
        if bins is None or bin_id not in bins:
            if self.buckets >= 8192:
                self.partial = True
                return
            bins = self.series.setdefault(key, {})
            bins[bin_id] = [(slot, score)] * 4
            self.buckets += 1
            return
        values, point = bins[bin_id], (slot, score)
        if slot < values[0][0]:
            values[0] = point
        if score < values[1][1]:
            values[1] = point
        if score > values[2][1]:
            values[2] = point
        if slot > values[3][0]:
            values[3] = point

    def report(self):
        return {'unit':'1','partial':self.partial,'reduction':'first_min_max_last_per_time_bin',
                'series':[{'source':source, 'constraint':name, 'goal':goal,
                           'points':[[self.origin_s + slot*self.quantum_s, score] for slot,score in
                                     sorted({p for extrema in bins.values() for p in extrema})]}
                          for (source,name,goal),bins in self.series.items()]}


def install_preferences(problem, preferences, goals, *, origin_s, quantum_s, window=None, trace=None):
    """Точные unary/pair функции; внешние immutable действия окна — константы."""
    if not preferences:
        return
    indices = {goal.name: index for index, goal in enumerate(goals)}
    outside = {a.goal_id: a for a in window.preserved if a.goal_id not in indices} if window else {}
    for preference in preferences:
        if preference.expression['kind'] != 'precedence':
            for key in preference.goal_ids:
                if key in indices:
                    goal = goals[indices[key]]
                    def unary(placement, rule=preference, goal=goal):
                        value = action_suitability(rule, start_s=origin_s + placement.start * quantum_s,
                                                   duration_s=goal.duration_s, parameters=goal.parameters)
                        if trace is not None:
                            trace.observe('placement_callback', rule.name, goal.name, placement.start, value)
                        return value
                    problem.add_placement_suitability(indices[key], unary)
            continue
        before, after = preference.goal_ids
        if before in indices and after in indices:
            duration = goals[indices[before]].duration_s
            def pair(left, right, rule=preference, duration=duration):
                return pair_suitability(rule, before_start_s=origin_s + left.start * quantum_s,
                    before_duration_s=duration, after_start_s=origin_s + right.start * quantum_s)
            problem.add_pair_suitability(indices[before], indices[after], pair)
        elif before in outside and after in indices:
            fixed = outside[before]
            def after_fixed(placement, rule=preference, fixed=fixed):
                return pair_suitability(rule, before_start_s=fixed.start_s, before_duration_s=fixed.duration_s,
                                        after_start_s=origin_s + placement.start * quantum_s)
            problem.add_placement_suitability(indices[after], after_fixed)
        elif after in outside and before in indices:
            fixed, duration = outside[after], goals[indices[before]].duration_s
            def before_fixed(placement, rule=preference, fixed=fixed, duration=duration):
                return pair_suitability(rule, before_start_s=origin_s + placement.start * quantum_s,
                                        before_duration_s=duration, after_start_s=fixed.start_s)
            problem.add_placement_suitability(indices[before], before_fixed)
        # Обе цели вне окна либо одна optional отсутствует: оценка постоянна
        # или неприменима. Полный independent report всё равно учитывает её.
