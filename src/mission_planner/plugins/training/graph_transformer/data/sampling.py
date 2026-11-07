"""Training §§7/47: явные квоты источников до получения физических outcomes.

Это детерминированный отбор из сохранённого порядка, а не модель вероятности
или оценки научной ценности. Счётчики instances находятся в SQLite на диске.
"""

import sqlite3
import tempfile
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

from mission_planner.errors import PlannerError
from mission_planner.plugins.training.graph_transformer.environment.teachers import GENERATORS


def validate_mix(value):
    """На каждый instance/source: предел episodes и подмножества для L3."""
    if value is None:
        return None
    if not isinstance(value, dict) or not value:
        raise PlannerError('TRAINING_SAMPLING_INVALID', 'sampling_mix должен задавать квоты источников')
    for source, limits in value.items():
        if (source not in GENERATORS or not isinstance(limits, dict)
                or set(limits) != {'dataset', 'simulation'}
                or any(type(limit) is not int or limit < 0 for limit in limits.values())
                or limits['simulation'] > limits['dataset']):
            raise PlannerError('TRAINING_SAMPLING_INVALID', 'Нужен известный источник и целые квоты 0 ≤ simulation ≤ dataset', source=source)
    return deepcopy(value)


@contextmanager
def counters(directory):
    """Фиксированный page cache вместо Python-словаря всех planning instances."""
    with tempfile.TemporaryDirectory(prefix='sampling-', dir=directory) as folder:
        database = sqlite3.connect(Path(folder) / 'counts.sqlite')
        try:
            database.execute('PRAGMA cache_size=-512')
            database.execute('CREATE TABLE counts (instance TEXT, source TEXT, included INTEGER, simulated INTEGER, PRIMARY KEY(instance, source))')
            yield database
        finally:
            database.close()


def choose(database, instance, source, *, mix, per_instance, remaining):
    """Один проход в порядке индекса; отсутствующий в mix источник имеет квоту 0."""
    if not isinstance(source, str) or source not in GENERATORS:
        raise PlannerError('TRAINING_SAMPLING_INVALID', 'Неизвестный generator_id', source=source)
    included, simulated = database.execute('SELECT included,simulated FROM counts WHERE instance=? AND source=?',
                                           (instance, source)).fetchone() or (0, 0)
    limits = mix.get(source, {'dataset': 0, 'simulation': 0}) if mix is not None else None
    keep = limits is None or included < limits['dataset']
    quota = limits['simulation'] if limits is not None else per_instance
    simulate = keep and remaining > 0 and simulated < min(per_instance, quota)
    if keep:
        database.execute('INSERT OR REPLACE INTO counts VALUES (?,?,?,?)',
                         (instance, source, included + 1, simulated + int(simulate)))
    return keep, simulate
