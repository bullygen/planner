"""Immutable published versions owned by the project, using a versioned MSB DataProduct.

The index lives in project metadata, not in numerical results. Consequently
result names, payloads and physical content hashes do not change. Projects
without an index remain readable and can publish their next version normally.
"""

from copy import deepcopy
import re

from planner.domain.data import DataProduct
from planner.domain.models import ProjectMetadata
from planner.errors import PlannerError
from planner.domain.content import digest

FORMAT = 'publication-index-1.0'
KEY = 'published_versions'
SCHEMA = {'type': 'object', 'required': ['schema_version', 'entries'], 'additionalProperties': False,
          'properties': {'schema_version': {'const': FORMAT}, 'entries': {'type': 'object',
              'propertyNames': {'minLength': 1}, 'additionalProperties': {'type': 'string', 'pattern': '^[0-9a-f]{64}$'}}}}


def _items(project):
    """Use the same check on a live MSB project and its exact staged JSON document."""
    if isinstance(project, dict):
        items = project.get('items')
        if not isinstance(items, dict):
            raise PlannerError('PUBLICATION_OWNER_INVALID', 'Нужен сохраняемый проект MSB')
        return items
    return {item.name: item for item in project.get_items()}


def _stored_index(items):
    """Read the canonical index without running models or loading payload artifacts."""
    metadata = items.get('metadata')
    if metadata is None:
        return {}
    if isinstance(metadata, dict) and metadata.get('type') == 'ProjectMetadata':
        value = metadata.get('provenance', {}).get(KEY)
    elif isinstance(metadata, ProjectMetadata):
        value = metadata.provenance.get(KEY)
    else:
        raise PlannerError('PUBLICATION_OWNER_INVALID', 'metadata должна содержать ProjectMetadata')
    if value is None:
        return {}
    try:
        product = DataProduct.from_dict(value.to_dict() if isinstance(value, DataProduct) else value)
        if (product.format_id != FORMAT or product.data_schema != SCHEMA
                or product.provenance.get('content_hash') != digest(product.data)):
            raise ValueError('index identity')
        entries = product.data['entries']
        if 'metadata' in entries:
            raise ValueError('recursive metadata identity')
    except (TypeError, KeyError, ValueError) as error:
        raise PlannerError('PUBLICATION_INDEX_INVALID', 'Повреждён индекс опубликованных версий') from error
    return deepcopy(entries)


def publication_index(project):
    """Adopt verifiable content-addressed legacy versions without rewriting a project on read."""
    return _index(_items(project))


def _index(items):
    entries = _stored_index(items)
    for name, item in items.items():
        if name in entries or re.fullmatch(r'.+-[0-9a-f]{20}', name) is None:
            continue
        serialized = item if isinstance(item, dict) else item.to_dict()
        body = {key: value for key, value in serialized.items() if key != 'name'}
        if digest(body)[:20] == name[-20:]:
            entries[name] = digest(item)
    return entries


def _is_workflow(value):
    from planner.domain import PipelineDefinition
    return value.get('type') == 'PipelineDefinition' if isinstance(value, dict) else isinstance(value, PipelineDefinition)


def validate_publications(project, *, previous=None, expected=None, revised_workflow=None):
    """Reject mutation, removal or unsealing of a published version at a commit boundary."""
    items = _items(project)
    entries = _index(items)
    for name, fingerprint in (expected or {}).items():
        if entries.get(name) != fingerprint:
            raise PlannerError('PUBLISHED_RESULT_CHANGED', 'Нельзя менять опубликованную версию в памяти', name=name)
    if previous is not None:
        prior = _items(previous)
        for name, fingerprint in _index(prior).items():
            if entries.get(name) == fingerprint:
                continue
            if name == revised_workflow and name in entries and all(
                    _is_workflow(snapshot.get(name)) for snapshot in (prior, items)):
                continue
            raise PlannerError('PUBLISHED_RESULT_CHANGED', 'Нельзя заменить или удалить опубликованную версию', name=name)
    for name, fingerprint in entries.items():
        try:
            unchanged = name in items and digest(items[name]) == fingerprint
        except (TypeError, ValueError):
            unchanged = False
        if not unchanged:
            raise PlannerError('PUBLISHED_RESULT_CHANGED', 'Правка результата должна создавать новую версию', name=name)
    return entries


def record_publication(project, entity):
    """Record one checked version; the index itself is a new immutable value on each update."""
    entries = validate_publications(project)
    fingerprint = digest(entity)
    owned = _items(project).get(entity.name)
    # MSB containers may restore an equivalent entity during assignment. The
    # publication belongs to the project by its persisted value, not Python id.
    if entity.name == 'metadata' or owned is None or digest(owned) != fingerprint:
        raise PlannerError('PUBLICATION_OWNER_INVALID', 'Публикуемый объект должен принадлежать проекту')
    if entity.name in entries and entries[entity.name] != fingerprint:
        raise PlannerError('PUBLISHED_RESULT_CHANGED', 'Версия уже опубликована с другим содержимым', name=entity.name)
    entries[entity.name] = fingerprint
    _write_index(project, entries)
    return fingerprint


def revise_workflow(project, entity):
    """Publish the workflow for a new snapshot without changing the prior snapshot."""
    if not _is_workflow(entity) or not _is_workflow(project.get_item(entity.name)):
        raise PlannerError('CONFIG_TYPE_FORBIDDEN', 'Изменить под тем же именем можно только схему вычислений')
    entries = validate_publications(project)
    project.set_item(entity.name, entity)
    fingerprint = digest(project.get_item(entity.name))
    entries[entity.name] = fingerprint
    _write_index(project, entries)
    return fingerprint


def _write_index(project, entries):
    items = _items(project)
    if entries == _stored_index(items):
        return
    data = {'schema_version': FORMAT, 'entries': entries}
    identity = digest(data)
    product = DataProduct(name='publications-' + identity[:20], format_id=FORMAT, data=data,
                          data_schema=deepcopy(SCHEMA), provenance={'content_hash': identity})
    if 'metadata' not in items:
        project.create_item()
    metadata = project.get_item('metadata')
    metadata.provenance = {**metadata.provenance, KEY: product}


def merge_publications(target, source):
    """Merge worker publications without replacing user-edited project metadata."""
    merge_publication_index(target, validate_publications(source))


def merge_publication_index(target, incoming):
    """Check all worker versions before writing any entry to the target index."""
    if not incoming:
        return
    entries = validate_publications(target)
    items = _items(target)
    for name, fingerprint in incoming.items():
        if name == 'metadata' or name not in items or digest(items[name]) != fingerprint:
            raise PlannerError('PUBLISHED_RESULT_CHANGED', 'Версия worker отличается от текущей публикации', name=name)
    _write_index(target, entries | incoming)
