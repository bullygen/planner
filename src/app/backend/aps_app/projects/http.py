"""Versioned transport for project revisions; MSB owns configuration semantics."""

from fastapi import Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from planner.errors import PlannerError


def install_routes(app, service, authorize, json_body, check_paths):
    @app.get('/api/v1/projects')
    def list_projects(request: Request, limit: int = 100, offset: int = 0):
        actor = authorize(request, capability='read')['user_id']
        return service.list(actor, limit=limit, offset=offset)

    @app.post('/api/v1/projects')
    async def create_project(request: Request):
        actor = authorize(request, 'planner', mutation=True)['user_id']
        body = await json_body(request)
        if set(body) - {'title'}:
            raise PlannerError('INPUT_INVALID', 'Для нового проекта задаётся только название')
        return await run_in_threadpool(service.create, actor, **body)

    @app.get('/api/v1/projects/{project_id}/branches/{branch_id}')
    def read_project(project_id: str, branch_id: str, request: Request, revision: str | None = None):
        principal = authorize(request, capability='read')
        result = service.read(project_id, branch_id, principal['user_id'], revision=revision)
        if 'scopes' in principal:
            access = result['access']
            access['capabilities'] = sorted(set(access['capabilities']) & set(principal['scopes']))
            if 'edit' not in access['capabilities']:
                access['write_paths'] = []
        return result

    @app.post('/api/v1/projects/{project_id}/branches')
    async def fork(project_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='fork')['user_id']
        body = await json_body(request)
        return await run_in_threadpool(service.fork, project_id, body['revision'], body['branch_id'], actor,
                                      request_key=request.headers.get('idempotency-key'))

    @app.put('/api/v1/projects/{project_id}/members/{user_id}')
    async def member(project_id: str, user_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='members')['user_id']
        body = await json_body(request)
        if set(body) - {'role', 'read_paths', 'write_paths', 'capabilities'}:
            raise PlannerError('INPUT_INVALID', 'Неизвестные поля политики доступа')
        await run_in_threadpool(service.require_owner, project_id, actor)
        member = await run_in_threadpool(app.state.auth.resolve_user, user_id)
        await run_in_threadpool(service.set_member, project_id, actor, member['user_id'], **body)
        return {'ok': True}

    @app.delete('/api/v1/projects/{project_id}/members/{user_id}')
    def remove_member(project_id: str, user_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='members')['user_id']
        service.require_owner(project_id, actor)
        member = app.state.auth.resolve_user(user_id, active_only=False)
        service.remove_member(project_id, actor, member['user_id'])
        return {'ok': True}

    @app.post('/api/v1/projects/{project_id}/branches/{branch_id}/configure')
    async def configure(project_id: str, branch_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='edit')['user_id']
        body = await json_body(request)
        if set(body) - {'base_revision', 'entity', 'source_text', 'source_origin'} or not {'base_revision', 'entity'} <= set(body):
            raise PlannerError('INPUT_INVALID', 'Нужны base_revision и entity')
        check_paths(body['entity'])
        result = await run_in_threadpool(service.configure, project_id, branch_id, actor,
                                        request_key=request.headers.get('idempotency-key'), **body)
        status = {'accepted': 200, 'conflict': 409, 'invalid': 400, 'rejected': 403}[result['status']]
        return JSONResponse(result, status_code=status)

    @app.get('/api/v1/projects/{project_id}/branches/{branch_id}/workflow')
    def read_workflow(project_id: str, branch_id: str, request: Request, object_name: str, revision: str | None = None):
        actor = authorize(request, capability='read')['user_id']
        return service.read_source(project_id, branch_id, actor, object_name=object_name, revision=revision)

    @app.post('/api/v1/projects/{project_id}/branches/{branch_id}/workflow')
    async def save_workflow(project_id: str, branch_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='edit')['user_id']
        body = await json_body(request)
        if set(body) != {'base_revision', 'object_name', 'source_text', 'bindings'}:
            raise PlannerError('INPUT_INVALID', 'Нужны base_revision, object_name, source_text и bindings')
        if not isinstance(body['bindings'], dict):
            raise PlannerError('INPUT_INVALID', 'bindings должен быть словарём входов')
        check_paths(body['bindings'])
        result = await run_in_threadpool(service.configure, project_id, branch_id, actor,
            base_revision=body['base_revision'], entity={'type': 'PipelineDefinition', 'name': body['object_name']},
            source_text=body['source_text'], code_edit=True, bindings=body['bindings'], source_guard=check_paths,
            request_key=request.headers.get('idempotency-key'))
        status = {'accepted': 200, 'conflict': 409, 'invalid': 400, 'rejected': 403}[result['status']]
        return JSONResponse(result, status_code=status)

    @app.get('/api/v1/projects/{project_id}/drafts/{draft_id}')
    def draft(project_id: str, draft_id: str, request: Request):
        return service.read_draft(project_id, draft_id, authorize(request, capability='read')['user_id'])

    @app.get('/api/v1/projects/{project_id}/events')
    def events(project_id: str, request: Request, after: int = 0, limit: int = 100):
        return service.events(project_id, authorize(request, capability='read')['user_id'], after=after, limit=limit)

    @app.get('/api/v1/projects/{project_id}/events/stream')
    async def stream(project_id: str, request: Request, after: int = 0):
        from aps_app.projects.stream import event_stream
        cursor = request.headers.get('last-event-id')
        if cursor is not None:
            if not cursor.isascii() or not cursor.isdecimal() or len(cursor) > 19:
                raise PlannerError('EVENT_CURSOR_INVALID', 'Last-Event-ID должен содержать cursor')
            after = int(cursor)
        def read_page(after):
            return service.events(project_id, authorize(request, capability='read')['user_id'], after=after)
        initial = await run_in_threadpool(read_page, after)
        return StreamingResponse(event_stream(request, read_page, after=after, initial=initial),
            media_type='text/event-stream', headers={'X-Accel-Buffering': 'no'})

    @app.post('/api/v1/projects/{project_id}/branches/{branch_id}/jobs')
    async def submit(project_id: str, branch_id: str, request: Request):
        principal = authorize(request, mutation=True, capability='run')
        actor = principal['user_id']
        body = await json_body(request)
        if not {'revision', 'operation', 'object_name', 'attributes'} <= set(body) or set(body) - {
                'revision', 'operation', 'object_name', 'attributes', 'environment'}:
            raise PlannerError('INPUT_INVALID', 'Нужны ревизия, операция, объект и параметры')
        check_paths(body['attributes'])
        return await run_in_threadpool(service.submit, project_id, branch_id, actor,
            request_key=request.headers.get('idempotency-key'),
            attribution={key: principal[key] for key in ('credential_id', 'agent_id') if key in principal}, **body)

    @app.get('/api/v1/projects/{project_id}/jobs/{job_id}')
    def job(project_id: str, job_id: str, request: Request):
        return service.read_job(project_id, job_id, authorize(request, capability='read')['user_id'])

    @app.get('/api/v1/projects/{project_id}/submissions')
    def submission_receipt(project_id: str, request: Request, request_key: str):
        return service.submission_receipt(project_id, authorize(request, capability='read')['user_id'], request_key)

    @app.get('/api/v1/projects/{project_id}/jobs/{job_id}/commands')
    def command_receipt(project_id: str, job_id: str, request: Request, request_key: str):
        return service.command_receipt(project_id, job_id, authorize(request, capability='read')['user_id'], request_key)

    @app.get('/api/v1/projects/{project_id}/jobs/{job_id}/result')
    def result(project_id: str, job_id: str, request: Request):
        return service.read_job(project_id, job_id, authorize(request, capability='read')['user_id'], result=True)

    @app.post('/api/v1/projects/{project_id}/jobs/{job_id}/control')
    async def control(project_id: str, job_id: str, request: Request):
        principal = authorize(request, mutation=True, capability='run')
        body = await json_body(request)
        if set(body) != {'action', 'expected_version'}:
            raise PlannerError('INPUT_INVALID', 'Нужны action и expected_version')
        return await run_in_threadpool(service.control_job, project_id, job_id, principal['user_id'],
                                      request_key=request.headers.get('idempotency-key'), **body)

    @app.get('/api/v1/projects/{project_id}/jobs/{job_id}/logs')
    def logs(project_id: str, job_id: str, request: Request, offset: int = 0, limit: int = 65536):
        return service.read_log(project_id, job_id, authorize(request, capability='read')['user_id'], offset=offset, limit=limit)

    @app.get('/api/v1/projects/{project_id}/environments')
    def environments(project_id: str, request: Request):
        from aps_app.catalogue.store import EnvironmentStore
        principal = authorize(request, capability='read')
        with service.database.transaction() as connection:
            service._access(connection, project_id, principal['user_id'])
        return {'environments': EnvironmentStore(service.database).list()}

    @app.get('/api/v1/projects/{project_id}/environments/{environment_id}/catalogue')
    def catalogue(project_id: str, environment_id: str, request: Request):
        from aps_app.catalogue.store import EnvironmentStore
        principal = authorize(request, capability='read')
        with service.database.transaction() as connection:
            service._access(connection, project_id, principal['user_id'])
        registry = EnvironmentStore(service.database)
        record = registry.get(environment_id)
        manifest = registry.manifest(record['manifest_digest'])
        return {'environment': record, 'catalog_digest': manifest['catalog_digest'],
                'engine_digest': manifest['engine_digest'], 'delivery': manifest['delivery'],
                'catalogue': manifest['catalogue'], 'scientific_readiness': manifest['scientific_readiness']}
