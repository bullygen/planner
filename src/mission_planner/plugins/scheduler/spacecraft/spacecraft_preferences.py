"""L2 spacecraft/svlbi: условные физические пригодности текущего расписания → GDS.

У каждой альтернативы фиксируются однозначные размещения остальных действий.
Изменение раннего слота проходит через прежний causal replay и пересчитывает
последующие ресурсы. Хранятся только скаляры ограниченного LRU, не трассы L3.
"""

from collections import OrderedDict
import math

import gds

from mission_planner.errors import PlannerError


class SpacecraftPreferenceProvider:
    """Веса определены конфигурацией; новая предметная физика здесь не вводится."""

    def __init__(self, callbacks, *, quantum_s, window=None):
        self.callbacks, self.quantum_s = callbacks, quantum_s
        self.policy = callbacks.preference_policy
        self.suffix = tuple(a.clone() for a in window.preserved if a.start_s >= window.end_s) if window else ()
        self.blocks = tuple(b.clone() for b in window.source.blocks) if window else ()
        self.horizon_s = callbacks.scenario.horizon_s if window else callbacks.forecast_end_s
        self.cache = OrderedDict()
        self.evaluations = self.cache_hits = self.updates = self.unknown_rows = self.unavailable_alternatives = 0

    def evaluate(self, compiled, assignment):
        """Одна условная проба с общим native evaluator и тем же физическим контекстом."""
        key = tuple(assignment)
        if key in self.cache:
            self.cache_hits += 1
            self.cache.move_to_end(key)
            return self.cache[key]
        if self.evaluations >= self.policy['max_evaluations']:
            raise PlannerError('COMPUTE_BUDGET', 'Исчерпан бюджет условных оценок предпочтений L2', evaluations=self.evaluations)
        self.evaluations += 1
        candidate = compiled.evaluate_summary(list(key))
        result = None
        # Незаданные строки допустимы как условие, но не как финальный план.
        # Другие hard-нарушения никогда не превращаются в мягкий штраф.
        if not any(v.kind != 'unassigned' for v in candidate.violations):
            callbacks = self.callbacks
            from mission_planner.plugins.scheduler.spacecraft.spacecraft_parallel import auxiliary
            full = [(p.action, callbacks.origin_s + p.start * self.quantum_s, callbacks.goals[p.action].duration_s)
                    for p in candidate.placements if not p.omitted]
            records = [row for row in full if not callbacks.parallel or not auxiliary(callbacks.goals[row[0]])]
            records.extend((-segment.action - 1, callbacks.origin_s + segment.begin, segment.end - segment.begin)
                for segment in candidate.segments if segment.kind == 'transition' and segment.end > segment.begin)
            records.sort(key=lambda row: (row[1], row[0]))
            context = [float(v) for row in sorted(full) for v in row] if callbacks.parallel else ()
            replay = (callbacks.replay(records, self.horizon_s, context, suffix=self.suffix, blocks=self.blocks)
                      if self.suffix or self.blocks else callbacks.replay(records, self.horizon_s, context))
            if replay['success']:
                result = replay['preference_metrics']
        self.cache[key] = result
        if len(self.cache) > self.policy['cache_entries']:
            self.cache.popitem(last=False)
        return result

    def cost(self, report, *, complete):
        """Явная сумма физических величин / масштаб × вес, без смешения единиц."""
        if report is None:
            return None
        components = []
        for rule in self.policy['rules']:
            value = report['metrics'].get(rule['metric'])
            if value is None:
                if rule['metric'] == 'minimum_locked_slack_s' and not any(
                        a['start_s'] >= self.callbacks.origin_s for a in self.callbacks.scenario.config.get('locked_actions', [])):
                    continue  # Нет locked-сеансов: предпочтение неприменимо.
                if complete:
                    raise PlannerError('SOFT_METRIC_UNAVAILABLE', 'L3 не предоставил выбранную метрику предпочтения', metric=rule['metric'])
                return None
            if type(value) not in (int, float) or not math.isfinite(value):
                raise PlannerError('SOFT_METRIC_INVALID', 'Неконечное значение предпочтения', metric=rule['metric'])
            sign = 1. if rule['direction'] == 'minimize' else -1.
            components.append(sign * rule['weight'] * value / rule['scale'])
        try:
            cost = math.fsum(components)
        except OverflowError as error:
            raise PlannerError('SOFT_METRIC_INVALID', 'Переполнение взвешенной оценки предпочтений') from error
        if not math.isfinite(cost):
            raise PlannerError('SOFT_METRIC_INVALID', 'Переполнение взвешенной оценки предпочтений')
        return cost

    def __call__(self, compiled, state):
        """Обновить unary часть W по всему состоянию; без произвольного выбора из конфликтной строки."""
        self.updates += 1
        sizes = compiled.domain_sizes
        active = [[j for j, enabled in enumerate(row) if enabled] for row in state]
        assignment = [row[0] if len(row) == 1 else -1 for row in active]
        biases = []
        for index, size in enumerate(sizes):
            if any(len(row) > 1 for other, row in enumerate(active) if other != index):
                self.unknown_rows += 1
                biases.extend(0. for _ in range(size))
                continue
            costs = []
            for value in range(size):
                trial = list(assignment)
                trial[index] = value
                costs.append(self.cost(self.evaluate(compiled, trial), complete=all(i >= 0 for i in trial)))
            known = [value for value in costs if value is not None]
            self.unavailable_alternatives += len(costs) - len(known)
            minimum = min(known) if known else 0.
            # Общая для строки константа не меняет порядок пригодностей.
            # Неизвестные/невозможные оценки оставляют базовые связи; их
            # допустимость независимо проверяет GDS, затем финальный L3.
            biases.extend(0. if value is None else minimum - value for value in costs)
        result = gds.NetworkWeights()
        result.biases = biases
        return result

    def report(self):
        """Сохранять измерения расхода, а не растущий журнал кандидатных трасс."""
        return {'schema': 'spacecraft-network-preferences-1.0', 'rules': self.policy['rules'],
                'conditional_evaluations': self.evaluations, 'cache_hits': self.cache_hits,
                'cached_scalar_reports': len(self.cache), 'updates': self.updates,
                'ambiguous_rows_skipped': self.unknown_rows,
                'unavailable_alternatives': self.unavailable_alternatives,
                'forecast_end_s': self.horizon_s, 'preserved_future_actions': len(self.suffix),
                'global_optimum_proven': False}
