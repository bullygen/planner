"""Immutable source sidecars. Access and publication belong to ProjectService."""

import json

from aps_app.projects.code import board_workflow, project_source
from aps_app.projects.code.managed import generate, parse, source_hash
from aps_app.projects.access import contains, encode, require
from planner.domain import ArtifactRef
from planner.errors import PlannerError
from planner.domain.content import digest


def source_identity(source):
    return {key: source.get(key) for key in ('format_id', 'source_hash', 'bundle_hash', 'entity_hash')}


def pinned_bindings(connection, project_id, row, name, ref, document):
    """Recover early v1 source bindings only from the exact accepted workspace request."""
    if 'bindings' in document:
        return document['bindings']
    workspace = document.get('workspace') or {}
    if connection is None or not workspace.get('workspace_id') or not workspace.get('code_commit'):
        return {}
    from sqlalchemy import select
    from aps_app.db.schema import revisions, workspace_requests
    candidates = {}
    query = select(workspace_requests.c.payload, workspace_requests.c.response).where(
        workspace_requests.c.workspace_id == workspace['workspace_id'], workspace_requests.c.status == 'accepted')
    for payload, reply in connection.execute(query):
        record = json.loads(payload)
        client, context = record.get('client', {}), record.get('prepared', {}).get('context', {})
        result = json.loads(reply) if reply else {}
        if (client.get('kind') == 'apply' and client.get('graph_name') == name
                and context.get('code_commit') == workspace['code_commit'] and result.get('project_id') == project_id
                and result.get('status') == 'accepted'):
            candidates[result['revision']] = client.get('bindings') or {}
    current = row
    while candidates and current is not None and json.loads(current['source_refs']).get(name) == ref:
        if current['id'] in candidates:
            return candidates[current['id']]
        current = connection.execute(select(revisions.c.id, revisions.c.parent_id, revisions.c.source_refs).where(
            revisions.c.project_id == project_id, revisions.c.id == current['parent_id'])).mappings().first()
    return {}


def read_source(service, project_id, row, project, access, object_name, *, connection=None):
    return source_for_revision(service, project_id, row, project, access, object_name, connection=connection)[0]


def source_for_revision(service, project_id, row, project, access, object_name, *, connection):
    """Separate private bindings from the source visible to the editor."""
    require(access, 'read', path=encode(('items', object_name)))
    item = project.get_item(object_name)
    entity = item.to_dict() if item is not None else None
    if entity is None or not board_workflow(entity):
        raise PlannerError('PROJECT_OBJECT_NOT_FOUND', 'Граф не найден или недоступен')
    reference = json.loads(row['source_refs']).get(object_name)
    if reference is None:
        return generate(entity).document() | {'generated': True}, {}, None
    document = json.loads(service.store.read_artifact(project_id, ArtifactRef.from_dict(reference)))
    program = document.get('format_id') == 'aps-project-source-2.0'
    if program:
        # Opaque builders may contain input data from other parts of the project;
        # partial graph access cannot safely reveal their complete Python text.
        require(access, 'read', path='')
    if (document.get('source_hash') != source_hash(document['source_text'])
            or document.get('entity_hash') != digest(entity)):
        raise PlannerError('SOURCE_INTEGRITY', 'Исходник не соответствует сохранённому графу')
    if program:
        parsed = project_source.parse(document['manifest'], document['files'])
        if parsed.text != document['source_text'] or parsed.bundle_hash != document.get('bundle_hash') or parsed.bindings != document.get('bindings'):
            raise PlannerError('SOURCE_INTEGRITY', 'Повреждён исходный проект')
    elif document.get('format_id') == 'aps-workflow-source-1.0':
        parsed = parse(document['source_text'])
    else:
        raise PlannerError('SOURCE_INTEGRITY', 'Неизвестный формат исходника')
    if parsed.entity != entity or parsed.source_map != document['source_map']:
        raise PlannerError('SOURCE_INTEGRITY', 'Повреждена проекция исходника')
    bindings = pinned_bindings(connection, project_id, row, object_name, reference, document)
    visible, hidden = {}, {}
    for key, target in bindings.items():
        group = visible if contains(access['read_paths'], encode(('items', target))) else hidden
        group[key] = target
    return document | {'generated': False, 'bindings': visible}, hidden, parsed if program else None


def inherit_source(document, parent, hidden, revision, name, bindings):
    """Carry the parent identity and preserve old bindings outside the editor's access."""
    if document.get('format_id') == 'aps-workflow-source-1.0' and not parent['generated']:
        if bindings is not None and hidden.keys() & bindings.keys():
            raise PlannerError('PROJECT_FORBIDDEN', 'Привязка относится к недоступной части конфигурации')
        document['bindings'] = hidden | (parent['bindings'] if bindings is None else bindings)
    document['source_parent'] = {'revision': revision, 'object_name': name, 'identity': source_identity(parent)}


def parse_submission(name, source_text, source_project, bindings, *, original=None):
    """Check that the submitted program describes the selected workflow and inputs."""
    if source_project is None:
        parsed = parse(source_text)
    else:
        files = source_project['files']
        # Only the unchanged projection from this request can cross the publication boundary.
        # A retry or a correction of a binding reads the actual submitted files.
        parsed = original if original and files == original.files else project_source.read_project(files, files.__getitem__)
        if not parsed or parsed.manifest != source_project['manifest']:
            raise PlannerError('PROJECT_MANIFEST_CONFLICT', 'Сверьте функции построения проекта и run_experiment')
        if parsed.text != source_text or bindings != parsed.bindings:
            raise PlannerError('SOURCE_BINDINGS_MISMATCH', 'Исходник и inputs должны совпадать с manifest')
    if parsed.entity['name'] != name:
        raise PlannerError('SOURCE_NAME_MISMATCH', 'Имя декларации должно совпадать с выбранным именем графа')
    if any(not isinstance(step, dict) or 'obj' not in step for step in parsed.entity['steps'].values()):
        raise PlannerError('SOURCE_EXPLICIT_REFERENCE', 'У каждого шага нужен явный obj: ссылка либо None')
    return parsed
