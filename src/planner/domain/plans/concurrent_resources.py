"""Общий контракт параллельных действий: ёмкости, доступность, совместимость.

Нет типов приборов или физической модели. Значения demand/capacity выражены
в одной явно объявленной единице ресурса; неописанный ресурс эксклюзивен.
"""

import math

from planner.errors import PlannerError


def positive(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


class ConcurrentResources:
    """Отсутствие матрицы сохраняет прежнюю проверку эксклюзивных ресурсов."""

    def __init__(self, configuration):
        self.explicit = 'concurrent_actions' in configuration
        policy = configuration.get('concurrent_actions', {})
        if not isinstance(policy, dict) or set(policy) - {'resource_limits', 'compatible_pairs'}:
            self.invalid('Нужны resource_limits и compatible_pairs')
        self.limits = policy.get('resource_limits', {})
        pairs = policy.get('compatible_pairs', [])
        if not isinstance(self.limits, dict) or not isinstance(pairs, list):
            self.invalid('Некорректная таблица ресурсов или совместимости')
        self.pairs = set()
        for pair in pairs:
            if not isinstance(pair, list) or len(pair) != 2 or any(not isinstance(x, str) or not x for x in pair):
                self.invalid('Пара совместимости содержит два непустых класса действий')
            self.pairs.add(tuple(sorted(pair)))
        self.windows = {}
        for name, limit in self.limits.items():
            if (not isinstance(name, str) or not name or not isinstance(limit, dict)
                    or set(limit) - {'capacity', 'unit', 'availability_s'}
                    or not positive(limit.get('capacity')) or not isinstance(limit.get('unit'), str) or not limit['unit']):
                self.invalid('Ресурс требует положительную capacity и её unit')
            if 'availability_s' not in limit:
                continue
            windows = limit['availability_s']
            if not isinstance(windows, list):
                self.invalid('availability_s — список интервалов; [] означает недоступность')
            merged = []
            for window in windows:
                if (not isinstance(window, list) or len(window) != 2
                        or any(type(v) not in (int, float) or not math.isfinite(v) for v in window)
                        or not 0 <= window[0] < window[1]):
                    self.invalid('Окно ресурса требует 0 <= start < end')
            for start, end in sorted(windows):
                if merged and start <= merged[-1][1]:
                    merged[-1][1] = max(end, merged[-1][1])
                else:
                    merged.append([start, end])
            self.windows[name] = merged

    @staticmethod
    def invalid(message):
        raise PlannerError('CONCURRENT_RESOURCE_INVALID', message)

    def demands(self, activity):
        values = activity.parameters.get('resource_demands', {})
        if (not isinstance(values, dict) or set(values) - set(activity.resources)
                or len(activity.resources) != len(set(activity.resources))):
            self.invalid('resource_demands задаётся только для перечисленных resources без повторов')
        answer = {}
        for name in activity.resources:
            unit = self.limits.get(name, {}).get('unit', '1')
            if name not in values and unit != '1':
                self.invalid('Для размерного ресурса нужно явное потребление: ' + name)
            value = values.get(name, 1.)
            if not positive(value):
                self.invalid('Потребление ресурса должно быть конечным и положительным')
            answer[name] = value
        return answer

    def capacity(self, resource):
        return self.limits.get(resource, {}).get('capacity', 1.)

    @staticmethod
    def action_class(activity):
        value = activity.parameters.get('compatibility_class', activity.kind)
        if not isinstance(value, str) or not value:
            ConcurrentResources.invalid('compatibility_class должен быть непустой строкой')
        return value

    def compatible(self, first_class, second_class):
        return tuple(sorted((first_class, second_class))) in self.pairs

    def binding(self, activity):
        return self.demands(activity), self.action_class(activity)

    def available(self, resource, start, end):
        return resource not in self.windows or any(a <= start and end <= b for a, b in self.windows[resource])

    def violations(self, actions, *, _bindings=None):
        """Sweep по границам действий; интервалы полуоткрытые, без временной сетки."""
        from planner.domain import Violation
        errors, events = [], []
        bindings = [self.binding(a) for a in actions] if _bindings is None else _bindings
        for i, action in enumerate(actions):
            needs, _ = bindings[i]
            for resource in needs:
                if not self.available(resource, action.start_s, action.get_end_s()):
                    errors.append(Violation(name=f'availability-{i}-{resource}', code='1054_RESOURCE_UNAVAILABLE',
                        message='Ресурс недоступен на всём интервале: ' + resource, activity_ids=[action.name],
                        time_range=[action.start_s, action.get_end_s()]))
            events.extend([(action.start_s, 1, i), (action.get_end_s(), 0, i)])
        active, loads = set(), {}
        for at, opening, i in sorted(events):
            action = actions[i]
            demands, category = bindings[i]
            if not opening:
                active.discard(i)
                for name, demand in demands.items():
                    loads[name] -= demand
                continue
            for other in sorted(active) if self.explicit else ():
                if not self.compatible(bindings[other][1], category):
                    errors.append(Violation(name=f'compatibility-{other}-{i}', code='0006_ACTION_INCOMPATIBLE',
                        message='Совместное исполнение не разрешено матрицей',
                        activity_ids=[actions[other].name, action.name],
                        time_range=[at, min(action.get_end_s(), actions[other].get_end_s())]))
            active.add(i)
            for name, demand in demands.items():
                loads[name] = loads.get(name, 0.) + demand
                capacity = self.capacity(name)
                if loads[name] > capacity + 1e-12 * max(1., capacity):
                    participants = [actions[j] for j in sorted(active) if name in bindings[j][0]]
                    errors.append(Violation(name=f'capacity-{i}-{name}', code='1038_RESOURCE_OVERLAP' if name not in self.limits else '1025_RESOURCE_CAPACITY',
                        message='Превышена ёмкость ресурса: ' + name,
                        activity_ids=[a.name for a in participants], time_range=[at, min(a.get_end_s() for a in participants)],
                        observed={'load': loads[name], 'unit': self.limits.get(name, {}).get('unit', '1')}, limit=capacity))
        return errors
