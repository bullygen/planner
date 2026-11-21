"""Explicit, conflict-checked edits of generated JSON records.

This is a data transformation, not a planner operation or a physical validator.
The caller publishes the result through the ordinary configuration API.
"""

from copy import deepcopy
import re

from planner.errors import PlannerError
from planner.storage.local_project_store import digest


def record_fingerprint(row):
    """Hash the complete JSON record, including unknown fields and numeric types."""
    if not isinstance(row, dict):
        raise PlannerError('COLLECTION_OVERRIDE_INVALID', 'Строка должна быть JSON-объектом')
    try:
        return digest(row)
    except (TypeError, ValueError, RecursionError) as error:
        raise PlannerError('COLLECTION_OVERRIDE_INVALID', 'Строка должна содержать конечные JSON-значения') from error


def record_index(records, *, id_field='id'):
    """Index a list by its ID field, or a mapping by its explicit keys."""
    if not isinstance(id_field, str) or not id_field or not isinstance(records, (list, dict)):
        raise PlannerError('COLLECTION_OVERRIDE_INVALID', 'Нужны коллекция строк и имя поля ID')
    result = {}
    for key, row in (records.items() if isinstance(records, dict) else ((None, row) for row in records)):
        if not isinstance(row, dict):
            raise PlannerError('COLLECTION_OVERRIDE_INVALID', 'Строка должна быть JSON-объектом')
        identity = row.get(id_field) if key is None else key
        if (not isinstance(identity, str) or not identity or identity in result
                or key is not None and id_field in row and row[id_field] != key):
            raise PlannerError('COLLECTION_ID_INVALID', 'Нужны уникальные устойчивые ID строк, совпадающие с ключами словаря')
        record_fingerprint(row)
        result[identity] = row
    return result


def apply_record_overrides(records, overrides, *, id_field='id'):
    """Return a new collection, or report every stale/missing record atomically.

    Each override is ``{id, base, value}``: base is record_fingerprint of the
    generated record, and value is its complete replacement. base=None adds a
    new ID; value=None removes an existing record. Input objects are never
    mutated. Reordering a generated list does not change identity.
    """
    indexed = record_index(records, id_field=id_field)
    if not isinstance(overrides, list):
        raise PlannerError('COLLECTION_OVERRIDE_INVALID', 'Переопределения задаются списком')
    changes, conflicts = {}, []
    for change in overrides:
        if not isinstance(change, dict) or set(change) != {'id', 'base', 'value'}:
            raise PlannerError('COLLECTION_OVERRIDE_INVALID', 'Переопределение задаёт id, base и value')
        identity, expected, value = change['id'], change['base'], change['value']
        if (not isinstance(identity, str) or not identity or identity in changes
                or expected is not None and (not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{64}', expected))
                or expected is None and value is None):
            raise PlannerError('COLLECTION_OVERRIDE_INVALID', 'Некорректные или повторные ID/base переопределения')
        if value is not None:
            record_fingerprint(value)
            if ((not isinstance(records, dict) or id_field in value) and value.get(id_field) != identity):
                raise PlannerError('COLLECTION_ID_INVALID', 'Переопределение не переименовывает ID строки')
        previous = indexed.get(identity)
        actual = record_fingerprint(previous) if previous is not None else None
        if actual != expected:
            conflicts.append({'id': identity, 'expected': expected, 'actual': actual,
                'reason': 'missing' if actual is None else 'exists' if expected is None else 'changed'})
        changes[identity] = value
    if conflicts:
        names = ', '.join(item['id'] for item in conflicts[:10])
        raise PlannerError('COLLECTION_OVERRIDE_CONFLICT', 'Исходные строки изменились: ' + names + '; согласуйте переопределения', conflicts=conflicts)
    result = {identity: deepcopy(changes.get(identity, row)) for identity, row in indexed.items()
              if identity not in changes or changes[identity] is not None}
    result.update({identity: deepcopy(value) for identity, value in changes.items() if identity not in indexed})
    return result if isinstance(records, dict) else list(result.values())
