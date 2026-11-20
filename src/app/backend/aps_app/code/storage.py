"""Immutable source sidecars. Access and publication belong to ProjectService."""

import json

from aps_app.code.managed import generate, parse, source_hash
from aps_app.projects.access import encode, require
from planner.domain import ArtifactRef
from planner.errors import PlannerError
from planner.storage.local_project_store import digest


def read_source(service, project_id, row, project, access, object_name):
    require(access, 'read', path=encode(('items', object_name)))
    entity = project.to_dict().get('items', {}).get(object_name)
    if entity is None or entity.get('type') != 'PipelineDefinition':
        raise PlannerError('PROJECT_OBJECT_NOT_FOUND', 'Граф не найден или недоступен')
    reference = json.loads(row['source_refs']).get(object_name)
    if reference is None:
        return generate(entity).document() | {'generated': True}
    document = json.loads(service.store.read_artifact(project_id, ArtifactRef.from_dict(reference)))
    if (document.get('source_hash') != source_hash(document['source_text'])
            or document.get('entity_hash') != digest(entity)):
        raise PlannerError('SOURCE_INTEGRITY', 'Исходник не соответствует сохранённому графу')
    parsed = parse(document['source_text'])
    if parsed.entity != entity or parsed.source_map != document['source_map']:
        raise PlannerError('SOURCE_INTEGRITY', 'Повреждена проекция исходника')
    return document | {'generated': False}
