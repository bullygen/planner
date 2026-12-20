"""Project, reference book and authoring operations that need a projection for MCP."""

import base64

from aps_app.projects.access import require, require_run_permission
from aps_app.projects.inputs import uploads

from planner import MissionPlanner
from planner.domain import MissionProject
from planner.domain.content import digest, json_bytes
from planner.errors import PlannerError

from .references import file_page, invalid, ref, text_page


def projects(c, group, offset, limit):
    rows = c.projects.list(c.user, search=c.query, group=group, offset=offset, limit=limit + 1)
    return {'projects': [dict(project_id=r['id'], title=r['title'], is_owner=r['is_owner'], ref=ref(r['id'])) for r in rows[:limit]],
            'next_offset': offset + limit if len(rows) > limit else None, 'ref': 'aps://account', 'scopes': sorted(c.scopes)}


def context(c, branch_id, selection_id):
    state = c.projects.read(c.pid, branch_id, c.user)
    workspace = c.ws.existing_id(c.pid, branch_id, c.user) if '' in c.policy['read_paths'] else None
    data = {k: state[k] for k in ('project_id', 'branch_id', 'revision', 'protected', 'is_branch_owner', 'active_workflow')}
    if not c.raw.get('branch_id'):
        data['branches'] = [{'branch_id': r['id'], 'protected': bool(r['protected'])} for r in c.projects.list_branches(c.pid, c.user, limit=8)['branches']]
    data.update(access=c.policy, project_ref=ref(c.pid), branch_ref=ref(c.pid, 'branch', branch_id),
                workspace_id=workspace, workspace_ref=None)
    if workspace:
        from .editor import selection
        data['workspace_ref'] = ref(c.pid, 'workspace', workspace)
        saved = c.ws.read(c.pid, c.user, workspace)
        data['ide'] = {k: saved[k] for k in ('version', 'head_commit', 'applied_revision', 'base_revision', 'graph_name')}
        data['files'] = {path: ref(c.pid, 'workspace', workspace, 'file', path) for path in sorted(saved['files'])[:10]}
        if selection_id:
            data.update(selection(c, selection_id, workspace=workspace))
    elif selection_id:
        raise PlannerError('SELECTION_STALE', 'Запросите новое выделение у оператора')
    return data


def objects(c, revision, offset, limit):
    result = c.projects.read(*c.target, revision=revision)
    rows = [{'name': name, 'type': item.get('type'), 'ref': ref(c.pid, 'branch', c.key, 'object', result['revision'], name)}
          for name, item in result.pop('project').get('items', {}).items() if c.query.casefold() in name.casefold()]
    return result | dict(access=c.policy, objects=rows[offset:offset + limit], total=len(rows), offset=offset)


def open_editor(c, revision, graph_name, prepared_object):
    state = c.projects.read(*c.target)
    if revision != state['revision']:
        raise PlannerError('REVISION_CONFLICT', 'Перечитайте ветвь', current_revision=state['revision'])
    graph = graph_name or ('' if prepared_object else state['active_workflow'] or '')
    result = c.ws.create(*c.target, revision=revision, graph_name=graph, prepared_object=prepared_object)
    return result | {'workspace_ref': ref(c.pid, 'workspace', result['id'])}


def documents(c, source, offset, limit):
    if source == 'reference':
        book = 'tutorials' if c.scope == 'tutorials' else None
        index = c.state.reference_book
        data = index.index(query=c.query, offset=offset, limit=limit, book=book)
        for entry in data['entries']:
            entry['ref'] = ref(c.pid, 'document', source, data['snapshot'], entry['id'])
            text = index.content(entry['id'])
            start = max(0, text.casefold().find(c.query.casefold()) - 32)
            entry['snippet'] = text[start:start + 160]
        return data
    data = c.state.documentation.list(c.pid, c.user, query=c.query)
    pages = [dict(path=path, ref=ref(c.pid, 'document', source, data['head'], path)) for path in data['pages'][offset:offset + limit]]
    return data | dict(can_edit=data['can_edit'] and 'docs.edit' in c.scopes, pages=pages, total=len(data['pages']), offset=offset)


def document(c, identifier, source, revision):
    if source == 'reference':
        result = c.state.reference_book.read(identifier, snapshot=revision)
        content = result.pop('content')
    else:
        result = c.state.documentation.read(c.pid, c.user, identifier, revision=revision)
        content = result.pop('markdown')
    return result | text_page(content, c.offset, c.limit)


def article(c, draft_id, part, expected_current_commit):
    doc = c.state.documentation.draft(c.pid, c.user, draft_id)
    if part == 'current' and expected_current_commit and expected_current_commit != doc['current_commit']:
        raise PlannerError('DOC_REVISION_CHANGED', 'Перечитайте сравнение с новой версией статьи')
    content = doc[part]
    return {k: doc[k] for k in ('draft_id', 'path', 'status', 'base_commit', 'current_commit')} | {
        'part': part, 'sha256': digest(content.encode()), **text_page(content, c.offset, c.limit)}


def snapshot(c, revision):
    data = c.projects.public_snapshot(c.pid, c.user, revision=revision)
    return dict(revision=revision, sha256=digest(data), **text_page(json_bytes(data).decode(), c.offset, c.limit))


def entity(c, revision, object_name):
    result = c.projects.read(*c.target, revision=revision)
    item = result['project'].get('items', {}).get(object_name)
    if item is None:
        raise PlannerError('PROJECT_OBJECT_NOT_FOUND', 'Объект не найден или недоступен')
    return dict(revision=revision, object_name=object_name, sha256=digest(item),
                **text_page(json_bytes(item).decode(), c.offset, c.limit))


def source(c, revision, object_name, path, node_id):
    saved = c.projects.read_source(*c.target, revision=revision, object_name=object_name)
    primary = saved.get('source_path', 'workflow.py')
    files = saved.get('files', {primary: saved['source_text']})
    path = path or primary
    if path not in files:
        raise PlannerError('SOURCE_FILE_NOT_FOUND', 'Файл отсутствует в принятой версии')
    span = saved['source_map'].get(node_id)
    if node_id is not None and (not span or span.get('path', primary) != path):
        raise PlannerError('SOURCE_NODE_NOT_FOUND', 'Узел отсутствует в выбранном файле')
    return dict(revision=revision, object_name=object_name, format_id=saved['format_id'], scope=saved.get('scope', 'literal_pipeline'),
        region=saved.get('region'), files=sorted(files), path=path, node_id=node_id, source_range=span,
        sha256=digest(files[path].encode()), bundle_hash=saved.get('bundle_hash'), **text_page(files[path], c.offset, c.limit))


def configure(c, entity, base_revision, **fields):
    c.guard(entity)
    if entity.get('type') == 'ScheduleCandidate' and 'from_run' in entity:
        origin = entity['from_run']
        if not isinstance(origin, dict) or set(entity) != {'type', 'name', 'from_run', 'changes'} or any(v is not None for v in fields.values()):
            raise PlannerError('CALENDAR_EDIT_SOURCE', 'Нужны исходный выход, имя версии и правки расписания')
        return c.projects.calendar_version(*c.target, base_revision=base_revision, job=origin.get('job'), step=origin.get('step'),
            variant=origin.get('variant'), expected_source=origin, name=entity['name'], changes=entity['changes'],
            source_guard=c.guard, request_key=c.request_id)
    return c.projects.configure(*c.target, base_revision=base_revision, entity=entity, **fields, source_guard=c.guard, request_key=c.request_id)


def save_source(c, object_name, **fields):
    c.guard(fields['bindings'])
    return c.projects.configure(*c.target, entity={'type': 'PipelineDefinition', 'name': object_name},
                                code_edit=True, **fields, source_guard=c.guard, request_key=c.request_id)


def validate(c, revision, operation, object_name, attributes):
    c.guard(attributes)
    visible = c.projects.read(*c.target, revision=revision)
    require(visible['access'], 'read', path='')
    if len(json_bytes(visible['project'])) > 4 * 1024**2:
        raise PlannerError('VALIDATION_REQUIRES_JOB', 'Большой вход проверяется отдельным заданием')
    project = MissionProject.from_dict(visible['project'])
    with MissionPlanner(project, plugins=c.projects.plugins, artifact_store=c.projects.store,
                        operation_guard=require_run_permission) as planner:
        planner.validate_request(operation, project.get_item(object_name), attributes)
    return dict(revision=revision, operation=operation, status='VALID_CONTRACT', scientific_validation=False, resource_reservation=False)


def inputs(c, after, limit):
    result = uploads.input_catalogue(c.projects, c.pid, c.user, after=after, limit=limit)
    for row in result['inputs']:
        row['ref'] = ref(c.pid, 'input', row['reference']['sha256'])
    return result | {'can_upload': result['can_upload'] and 'edit' in c.scopes}


def download(c, sha256, offset, limit):
    path, name = uploads.download(c.projects, c.pid, c.user, sha256)
    return dict(filename=name, sha256=sha256, **file_page(path, offset, limit))


def upload(c, filename, content, encoding, media_type, replace_sha256):
    try:
        data = content.encode() if encoding == 'utf8' else base64.b64decode(content, validate=True)
    except ValueError:
        raise PlannerError('FILE_ENCODING_INVALID', 'Проверьте кодировку файла') from None
    upload = uploads.InputUpload(c.projects, c.pid, c.user, None, len(data), media_type, filename, replace_sha256=replace_sha256)
    try:
        upload.begin()
        upload.write(data)
        return {'filename': upload.filename, 'reference': upload.finish()}
    finally:
        upload.close()


def catalogue(c, offset, limit):
    data = c.state.runtime_catalogue()
    rows = [{'name': name, **entry, 'ref': ref(c.pid, 'operation', name)}
          for name, entry in data['catalogue']['operations'].items() if c.query.casefold() in name.casefold()]
    return dict(operations=rows[offset:offset + limit], total=len(rows), offset=offset,
                catalog_digest=data['catalog_digest'], scientific_readiness='not_validated')


def entry(c, section, name, environment_id):
    if environment_id is None:
        data = c.state.runtime_catalogue()
    else:
        from aps_app.projects.catalogue.store import EnvironmentStore
        store = EnvironmentStore(c.projects.database)
        data = store.manifest(store.get(environment_id)['manifest_digest'])
    values = data['catalogue'] if section in ('operations', 'types') else data
    group = values.get(section)
    if group is None or name is not None and (not isinstance(group, dict) or name not in group):
        raise PlannerError('CATALOGUE_ENTRY_INVALID', 'Проверьте раздел или имя в каталоге')
    return group if name is None else group[name]


def examples(c, components):
    from aps_app.projects.inputs.examples import catalogue
    return {'examples': [row for row in catalogue(components=components) if c.query.casefold() in str(row).casefold()]}


def profiles(c, collection):
    from aps_app.projects.inputs.authoring_library import profiles
    return {'profiles': profiles(collection)}


def description(c, parameters, adapter, **fields):
    if parameters:
        if adapter:
            invalid('adapter')
        return c.state.parameter_fields(*c.target, **fields)
    return c.state.input_description(*c.target, adapter=adapter, **fields)


def bindings(c, preparation, **fields):
    read = c.projects.read_preparation if preparation else c.projects.read_bindings
    return read(*c.target, **fields)
