"""L3/L4 всех приборов: компактная сводка заданных вариантов отказов для UI.

Используются существующие парные научные оценки. Никакие законы прибора,
вероятности отказов, научные веса или динамические модели здесь не задаются.
"""

from collections import Counter
import math


def group(name, probability, rows, specs, *, success_field='success', interval=None):
    """Равновесная выборка внутри страты; вес страты хранится отдельно.

При неполной паре средние всей выборки неизвестны. Сохраняется покрытие,
а не условная оценка, ошибочно объявленная полным результатом.
"""
    count = len(rows)
    states = {}
    for field in (success_field, 'execution_success', 'observation_success'):
        known = [row[field] for row in rows if type(row.get(field)) is bool]
        states[field] = {'successes': sum(known), 'known': len(known)}
    failures = Counter()
    for row in rows:
        codes = set(row.get('failure_modes', []))
        codes.update(v if isinstance(v, str) else v['code'] for v in row.get('violations', []))
        if row.get('error', {}).get('code'):
            codes.add(row['error']['code'])
        failures.update(codes)
    science = {}
    for spec in specs:
        pairs = [row.get('science_degradation', {}).get(spec['name'], {}) for row in rows]
        complete = [pair for pair in pairs if all(pair.get(key) is not None
                    for key in ('reference', 'realized', 'signed_loss'))]
        values = {key + '_mean': math.fsum(pair[key] / count for pair in complete)
                  if count and len(complete) == count else None
                  for key in ('reference', 'realized', 'signed_loss')}
        science[spec['name']] = {**values, 'paired_samples': len(complete), 'samples': count}
    return {'name': name, 'probability': probability, 'samples': count, 'status_counts': states,
            'conditional_success_interval': interval, 'failure_counts': dict(sorted(failures.items())),
            'science': science}


def report(schedule_hash, method, specs, groups):
    """В summary нет samples, телеметрии, изображений или произвольных payload."""
    return {'schema': 'failure-comparison-1.0', 'schedule_hash': schedule_hash, 'method': method,
            'metrics': [{key: spec[key] for key in ('name', 'metric', 'direction', 'unit')} for spec in specs],
            'groups': groups}
