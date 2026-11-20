"""Immutable source sidecars. Access and publication belong to ProjectService."""

import json

from aps_app.code.managed import generate, parse, source_hash
from aps_app.projects.access import encode, require
from planner.domain import ArtifactRef
from planner.errors import PlannerError
from planner.storage.local_project_store import digest


def source_identity(source):
    return {key: source.get(key) for key in ('format_id', 'source_hash', 'bundle_hash', 'entity_hash')}


def read_source(service, project_id, row, project, access, object_name):
    require(access, 'read', path=encode(('items', object_name)))
    entity = project.to_dict().get('items', {}).get(object_name)
    if entity is None or entity.get('type') != 'PipelineDefinition':
        raise PlannerError('PROJECT_OBJECT_NOT_FOUND', 'Граф не найден или недоступен')
    reference = json.loads(row['source_refs']).get(object_name)
    if reference is None:
        return generate(entity).document() | {'generated': True}
    document = json.loads(service.store.read_artifact(project_id, ArtifactRef.from_dict(reference)))
    if document.get('format_id') == 'aps-project-source-2.0':
        # Opaque builders may contain input data from other parts of the project;
        # partial graph access cannot safely reveal their complete Python text.
        require(access, 'read', path='')
    if (document.get('source_hash') != source_hash(document['source_text'])
            or document.get('entity_hash') != digest(entity)):
        raise PlannerError('SOURCE_INTEGRITY', 'Исходник не соответствует сохранённому графу')
    if document.get('format_id') == 'aps-project-source-2.0':
        from aps_app.code.project_source import parse as parse_project
        parsed = parse_project(document['manifest'], document['files'])
        if parsed.text != document['source_text'] or parsed.bundle_hash != document.get('bundle_hash') or parsed.bindings != document.get('bindings'):
            raise PlannerError('SOURCE_INTEGRITY', 'Повреждён исходный проект')
    elif document.get('format_id') == 'aps-workflow-source-1.0':
        parsed = parse(document['source_text'])
    else:
        raise PlannerError('SOURCE_INTEGRITY', 'Неизвестный формат исходника')
    if parsed.entity != entity or parsed.source_map != document['source_map']:
        raise PlannerError('SOURCE_INTEGRITY', 'Повреждена проекция исходника')
    return document | {'generated': False}
