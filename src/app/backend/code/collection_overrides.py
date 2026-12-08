"""Source-owned record overrides, with their generated bases retained in CAS."""

import json

import libcst as cst

from aps_app.code.managed import expression, literal, patch_literal
from planner.domain import ArtifactRef
from planner.errors import PlannerError
from planner.storage.local_project_store import json_bytes


def capture(store, project, entries, bases):
    expected = {key for key, row in entries.items() if 'overrides' in row}
    if set(bases) != expected:
        raise PlannerError('SOURCE_COLLECTION_BASE_REQUIRED', 'Нужны исходные коллекции объявленных переопределений',
            missing=sorted(expected - set(bases)), unexpected=sorted(set(bases) - expected))
    return {key: store.put_artifact(project, json_bytes(value), role='prepared-collection-base').to_dict()
            for key, value in bases.items()}


def load_bases(store, project, origin):
    result = {}
    for key, raw in origin.get('collections', {}).items():
        ref = ArtifactRef.from_dict(raw)
        if ref.role != 'prepared-collection-base' or ref.size_bytes > 4 * 1024**2:
            raise PlannerError('SOURCE_COLLECTION_INVALID', 'Некорректная ссылка исходной коллекции')
        result[key] = json.loads(store.read_artifact(project, ref))
    return result


def row_state(entries, bases, identity, row_id):
    from planner.domain.collection_overrides import apply_record_overrides, record_fingerprint, record_index
    if identity not in entries or 'overrides' not in entries[identity] or not isinstance(row_id, str) or not row_id:
        raise PlannerError('SOURCE_COLLECTION_INVALID', 'Нужны объявленное переопределение коллекции и ID строки')
    row = entries[identity]; spec = row['overrides']
    if identity not in bases:
        raise PlannerError('SOURCE_COLLECTION_BASE_REQUIRED', 'Нет исходной коллекции генератора')
    before = record_index(bases[identity], id_field=spec['id_field']).get(row_id)
    updated = apply_record_overrides(bases[identity], row['value'], id_field=spec['id_field'])
    after = record_index(updated, id_field=spec['id_field']).get(row_id)
    return {'parameter_id': identity, 'row_id': row_id, 'base_row': before,
            'base_hash': record_fingerprint(before) if before is not None else None, 'value': after, 'id_field': spec['id_field']}


def validate_values(entries, bases, values):
    if not any('overrides' in entries[key] for key in values): return
    from planner.domain.collection_overrides import apply_record_overrides
    for key, value in values.items():
        if 'overrides' not in entries[key]: continue
        if key not in bases:
            raise PlannerError('SOURCE_COLLECTION_BASE_REQUIRED', 'Нет исходной коллекции генератора')
        apply_record_overrides(bases[key], value, id_field=entries[key]['overrides']['id_field'])


def patch_literal_by_id(node, value):
    """Keep surviving entries and their comments associated with their stable ID."""
    if not isinstance(node, cst.List) or not isinstance(value, list):
        return patch_literal(node, value)
    previous = {}
    for element in node.elements:
        row = literal(element.value)
        if not isinstance(row, dict) or not isinstance(row.get('id'), str): return patch_literal(node, value)
        previous[row['id']] = element
    if any(not isinstance(row, dict) or not isinstance(row.get('id'), str) for row in value):
        return patch_literal(node, value)
    elements = []
    for row in value:
        old = previous.get(row['id'])
        elements.append(old.with_changes(value=patch_literal(old.value, row)) if old else cst.Element(expression(row)))
    elements = [item.with_changes(comma=cst.Comma()) if isinstance(item.comma, cst.MaybeSentinel)
                and index < len(elements) - 1 else item for index, item in enumerate(elements)]
    return node.with_changes(elements=elements)
