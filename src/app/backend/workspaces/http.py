"""Workspace endpoints reuse project identity, capabilities, revisions and jobs."""

from fastapi import Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from planner.errors import PlannerError


def install_routes(app, projects, authorize, json_body, check_paths):
    from aps_app.workspaces.service import Workspaces
    service = Workspaces(projects)
    app.state.workspaces = service
    prefix = '/api/v1/projects/{project_id}/workspaces'

    from aps_app.workspaces.editing.live_preview import LivePreviews, CONTEXT
    live = LivePreviews(service)

    def preview_actor(request, *, workspace_id=None, edit=False):
        principal = authorize(request, mutation=edit, capability='edit' if edit else 'read')
        if 'credential_id' in principal and principal.get('agent_id') != 'workspace:' + (workspace_id or ''):
            raise PlannerError('TOKEN_SCOPE', 'Откройте предпросмотр из своей рабочей области')
        return principal['user_id']

    def private_answer(value):
        headers = {'Cache-Control': 'private, no-store'}
        return Response(status_code=204, headers=headers) if value is None else JSONResponse(value, headers=headers)

    @app.get('/api/v1/projects/{project_id}/branches/{branch_id}/live-preview')
    def live_workspace(project_id: str, branch_id: str, request: Request, graph_name: str):
        actor = preview_actor(request)
        return private_answer(live.discover(project_id, branch_id, actor, graph_name))

    @app.get(prefix + '/{workspace_id}/live-preview')
    def read_live(project_id: str, workspace_id: str, request: Request, side: str, after: int,
                  graph_name: str, base_revision: str, head_commit: str, client_id: str | None = None):
        actor = preview_actor(request, workspace_id=workspace_id)
        context = dict(graph_name=graph_name, base_revision=base_revision, head_commit=head_commit)
        return private_answer(live.read(project_id, actor, workspace_id, context, side=side, after=after, client_id=client_id))

    @app.post(prefix + '/{workspace_id}/live-preview')
    async def send_live(project_id: str, workspace_id: str, request: Request):
        actor = preview_actor(request, workspace_id=workspace_id, edit=True)
        body = await json_body(request, *CONTEXT, 'side', 'client_id', 'seq', optional=('files', 'board', 'clear'))
        return private_answer(await run_in_threadpool(live.send, project_id, actor, workspace_id, body))

    @app.post(prefix + '/{workspace_id}/open')
    async def open_ide(project_id: str, workspace_id: str, request: Request):
        principal = authorize(request, mutation=True, capability='edit')
        body = await json_body(request)
        if not isinstance(body, dict) or set(body) - {'generation'} or ('generation' in body and
                (type(body['generation']) is not int or body['generation'] <= 0)):
            raise PlannerError('INPUT_INVALID', 'Параметры исполнителя задаёт сервер')
        await run_in_threadpool(service.read, project_id, principal['user_id'], workspace_id)
        gateway = app.state.workspace_gateway
        if gateway is None:
            raise PlannerError('WORKSPACE_LAUNCHER_NOT_CONFIGURED', 'Исполнитель IDE пока не настроен')
        from aps_app.workspaces.runtime import origin
        registry = gateway.registry
        if registry.shared_listener and not registry.docker_host and str(request.base_url).rstrip('/') != registry.parent_origin:
            raise PlannerError('WORKSPACE_ORIGIN_INVALID',
                               f'Подключите туннель SSH и откройте APS по адресу {registry.parent_origin} для работы с IDE.')
        if origin(str(request.base_url)) != registry.parent_origin:
            raise PlannerError('WORKSPACE_ORIGIN_INVALID', 'Откройте APS по настроенному адресу службы IDE')
        result = await gateway.open(project_id, workspace_id, principal, expected_generation=body.get('generation'))
        if 'generation' not in body:
            await run_in_threadpool(live.reset, workspace_id)
        return result

    @app.post(prefix + '/{workspace_id}/stop')
    async def stop_ide(project_id: str, workspace_id: str, request: Request):
        principal = authorize(request, mutation=True, capability='edit')
        if 'session_hash' not in principal:
            raise PlannerError('AUTH_REQUIRED', 'Остановка IDE требует входа пользователя')
        body = await json_body(request)
        if (not isinstance(body, dict) or set(body) != {'generation'} or type(body['generation']) is not int
                or body['generation'] <= 0):
            raise PlannerError('INPUT_INVALID', 'Укажите поколение открытой IDE')
        gateway = app.state.workspace_gateway
        if gateway is None or not gateway.registry.provisioner:
            raise PlannerError('WORKSPACE_LAUNCHER_NOT_CONFIGURED', 'Остановка недоступна для этого исполнителя IDE')
        actor = principal['user_id']
        result = await run_in_threadpool(gateway.registry.provisioner.stop, service, project_id, actor, workspace_id,
                                       body['generation'], revoke_tokens=app.state.auth.revoke_workspace_tokens)
        await run_in_threadpool(live.reset, workspace_id)
        return result

    @app.post(prefix)
    async def create(project_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='read')['user_id']
        body = await json_body(request, 'branch_id', 'revision', 'graph_name', optional=('prepared_object',))
        return await run_in_threadpool(service.create, project_id, body['branch_id'], actor,
                                      revision=body['revision'], graph_name=body['graph_name'], prepared_object=body.get('prepared_object'))

    @app.get(prefix + '/{workspace_id}')
    def read(project_id: str, workspace_id: str, request: Request):
        return service.read(project_id, authorize(request, capability='read')['user_id'], workspace_id)

    @app.post(prefix + '/{workspace_id}/sketch')
    async def save_sketch(project_id: str, workspace_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='edit')['user_id']
        body = await json_body(request,'version','revision','world','graph','bindings','positions','world_positions')
        result = await run_in_threadpool(service.save_sketch,project_id,actor,workspace_id,
                                         request_key=request.headers.get('idempotency-key'),**body)
        return JSONResponse(result,status_code={'saved':200,'conflict':409,'invalid':400}[result['status']])

    @app.get(prefix + '/{workspace_id}/sketch')
    def read_sketch(project_id: str, workspace_id: str, request: Request):
        return service.read_sketch(project_id,authorize(request,capability='read')['user_id'],workspace_id)

    @app.get(prefix + '/{workspace_id}/selection')
    def selection(project_id: str, workspace_id: str, request: Request):
        return service.selection(project_id, authorize(request, capability='read')['user_id'], workspace_id)

    @app.post(prefix + '/{workspace_id}/selection')
    async def share_selection(project_id: str, workspace_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='edit')['user_id']
        body = await json_body(request, 'version', 'base_revision', 'path', 'sha256', 'range',
            message='Нужны версия, ревизия, файл, SHA-256 и диапазон')
        result = await run_in_threadpool(service.share_selection, project_id, actor, workspace_id,
            version=body['version'], base_revision=body['base_revision'], path=body['path'], sha256=body['sha256'],
            selection_range=body['range'], request_key=request.headers.get('idempotency-key'))
        return JSONResponse(result, status_code={'shared': 200, 'invalid': 400, 'conflict': 409}[result['status']])

    @app.get(prefix + '/{workspace_id}/file')
    def read_file(project_id: str, workspace_id: str, request: Request, path: str, revision: str | None = None):
        return service.read_file(project_id, authorize(request, capability='read')['user_id'], workspace_id, path, revision=revision)

    @app.get(prefix + '/{workspace_id}/history')
    def history(project_id: str, workspace_id: str, request: Request, revision: str | None = None, limit: int = 25):
        return service.history(project_id, authorize(request, capability='read')['user_id'], workspace_id, revision=revision, limit=limit)

    @app.get(prefix + '/{workspace_id}/history/{commit}')
    def git_revision(project_id: str, workspace_id: str, commit: str, request: Request):
        return service.git_revision(project_id, authorize(request, capability='read')['user_id'], workspace_id, commit)

    @app.post(prefix + '/{workspace_id}/files')
    async def save(project_id: str, workspace_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='edit')['user_id']
        body = await json_body(request, 'version', 'changes', optional=('message',))
        result = await run_in_threadpool(service.save, project_id, actor, workspace_id,
            request_key=request.headers.get('idempotency-key'), **body)
        return JSONResponse(result, status_code={'saved': 200, 'conflict': 409, 'invalid': 400}[result['status']])

    @app.post(prefix + '/{workspace_id}/validate')
    async def validate(project_id: str, workspace_id: str, request: Request):
        actor = authorize(request, capability='read')['user_id']
        body = await json_body(request, 'version', 'base_revision', 'bindings')
        return await run_in_threadpool(service.validate, project_id, actor, workspace_id, source_guard=check_paths, **body)

    @app.post(prefix + '/{workspace_id}/merges')
    async def merge_preview(project_id: str, workspace_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='edit')['user_id']
        body = await json_body(request, 'version', 'target_revision', 'target_graph')
        return await run_in_threadpool(service.merge_preview, project_id, actor, workspace_id,
            request_key=request.headers.get('idempotency-key'), **body)

    @app.get(prefix + '/{workspace_id}/merges/{merge_id}/file')
    def merge_file(project_id: str, workspace_id: str, merge_id: str, request: Request, path: str):
        return service.merge_file(project_id, authorize(request, capability='read')['user_id'], workspace_id, merge_id, path)

    @app.post(prefix + '/{workspace_id}/merges/{merge_id}/apply')
    async def merge_apply(project_id: str, workspace_id: str, merge_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='edit')['user_id']
        body = await json_body(request, 'version', 'resolutions')
        result = await run_in_threadpool(service.merge_apply, project_id, actor, workspace_id, merge_id,
            request_key=request.headers.get('idempotency-key'), **body)
        return JSONResponse(result, status_code={'merged': 200, 'conflict': 409, 'invalid': 400}[result['status']])

    @app.post(prefix + '/{workspace_id}/apply')
    async def apply(project_id: str, workspace_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='edit')['user_id']
        body = await json_body(request, 'version', 'base_revision', 'graph_name', 'bindings')
        result = await run_in_threadpool(service.apply, project_id, actor, workspace_id, source_guard=check_paths,
            request_key=request.headers.get('idempotency-key'), **body)
        return JSONResponse(result, status_code={'accepted': 200, 'conflict': 409, 'invalid': 400, 'rejected': 403}[result['status']])

    @app.post(prefix + '/{workspace_id}/jobs')
    async def submit(project_id: str, workspace_id: str, request: Request):
        principal = authorize(request, mutation=True, capability='run')
        body = await json_body(request, 'version', 'bindings', 'budget', 'environment')
        check_paths(body['bindings'])
        return await run_in_threadpool(service.submit, project_id, principal['user_id'], workspace_id,
            request_key=request.headers.get('idempotency-key'),
            attribution={key: principal[key] for key in ('credential_id', 'agent_id') if key in principal}, **body)

    @app.get(prefix + '/{workspace_id}/jobs/{job_id}')
    def job(project_id: str, workspace_id: str, job_id: str, request: Request, result: bool = False):
        return service.job(project_id, authorize(request, capability='read')['user_id'], workspace_id, job_id, result=result)

    @app.get(prefix + '/{workspace_id}/script-inputs')
    def script_inputs(project_id: str, workspace_id: str, request: Request,
                      job_id: str | None = None, offset: int = 0, limit: int = 20):
        actor = preview_actor(request, workspace_id=workspace_id)
        return private_answer(service.script_inputs(project_id, actor, workspace_id,
                                                   job_id=job_id, offset=offset, limit=limit))

    @app.post(prefix + '/{workspace_id}/scripts')
    async def apply_script(project_id: str, workspace_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='edit')['user_id']
        body = await json_body(request, 'version', 'base_revision', 'name', 'configuration')
        result = await run_in_threadpool(service.apply_script, project_id, actor, workspace_id,
            request_key=request.headers.get('idempotency-key'), **body)
        return JSONResponse(result, status_code={'accepted': 200, 'conflict': 409, 'invalid': 400, 'rejected': 403}[result['status']])

    @app.post(prefix + '/{workspace_id}/scripts/jobs')
    async def submit_script(project_id: str, workspace_id: str, request: Request):
        principal = authorize(request, mutation=True, capability='run')
        body = await json_body(request, 'version', 'script_request', 'budget', 'environment')
        return await run_in_threadpool(service.submit_script, project_id, principal['user_id'], workspace_id,
            request_key=request.headers.get('idempotency-key'),
            attribution={key: principal[key] for key in ('credential_id', 'agent_id') if key in principal}, **body)

    @app.post(prefix + '/{workspace_id}/preparations')
    async def preparation_preview(project_id: str, workspace_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='edit')['user_id']
        body = await json_body(request, 'version', 'base_revision', 'job_id', 'output_name')
        return await run_in_threadpool(service.preparation_preview, project_id, actor, workspace_id,
            request_key=request.headers.get('idempotency-key'), source_guard=check_paths, **body)

    @app.post(prefix + '/{workspace_id}/parameters')
    async def source_parameters(project_id: str, workspace_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='edit')['user_id']
        body = await json_body(request, 'version', 'base_revision', 'object_name', 'values',
            optional=('auto_names',))
        result = await run_in_threadpool(service.patch_parameters, project_id, actor, workspace_id,
            request_key=request.headers.get('idempotency-key'), **body)
        return JSONResponse(result, status_code={'saved': 200, 'conflict': 409, 'invalid': 400}[result['status']])

    @app.get(prefix + '/{workspace_id}/parameters')
    def source_parameter_state(project_id: str, workspace_id: str, request: Request, base_revision: str, object_name: str,
                               collection_id: str | None = None, row_id: str | None = None):
        return service.parameter_state(project_id, authorize(request, capability='read')['user_id'], workspace_id,
            base_revision=base_revision, object_name=object_name, collection_id=collection_id, row_id=row_id)

    @app.get(prefix + '/{workspace_id}/generator')
    def generator(project_id: str, workspace_id: str, request: Request, base_revision: str, object_name: str):
        return service.generator_state(project_id, authorize(request, capability='read')['user_id'], workspace_id,
            base_revision=base_revision, object_name=object_name)

    @app.post(prefix + '/{workspace_id}/generator')
    async def save_generator(project_id: str, workspace_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='edit')['user_id']
        body = await json_body(request, 'version', 'base_revision', 'object_name', 'execution',
            message='Нужны версия, ревизия, объект и параметры подготовки')
        result = await run_in_threadpool(service.patch_generator, project_id, actor, workspace_id,
            request_key=request.headers.get('idempotency-key'), **body)
        return JSONResponse(result, status_code={'saved': 200, 'conflict': 409, 'invalid': 400}[result['status']])

    @app.get(prefix + '/{workspace_id}/preparations/{request_id}')
    def preparation_document(project_id: str, workspace_id: str, request_id: str, request: Request):
        return service.preparation_document(project_id, authorize(request, capability='read')['user_id'], workspace_id, request_id)

    @app.post(prefix + '/{workspace_id}/preparations/{preview_id}/apply')
    async def preparation_apply(project_id: str, workspace_id: str, preview_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='edit')['user_id']
        body = await json_body(request, 'version', message='Нужна version рабочей области')
        result = await run_in_threadpool(service.preparation_apply, project_id, actor, workspace_id, preview_id,
            request_key=request.headers.get('idempotency-key'), source_guard=check_paths, **body)
        return JSONResponse(result, status_code={'accepted': 200, 'conflict': 409, 'invalid': 400}[result['status']])

    @app.get(prefix + '/{workspace_id}/jobs')
    def runs(project_id: str, workspace_id: str, request: Request):
        return service.runs(project_id, authorize(request, capability='read')['user_id'], workspace_id)

    @app.get(prefix + '/{workspace_id}/drafts/{request_id}')
    def draft(project_id: str, workspace_id: str, request_id: str, request: Request):
        return service.draft(project_id, authorize(request, capability='read')['user_id'], workspace_id, request_id)

    @app.get(prefix + '/{workspace_id}/archive')
    def archive(project_id: str, workspace_id: str, request: Request):
        content = service.export(project_id, authorize(request, capability='read')['user_id'], workspace_id)
        return Response(content, media_type='application/zip', headers={'Content-Disposition': 'attachment; filename="workspace.zip"'})

    @app.post(prefix + '/{workspace_id}/credential')
    def credential(project_id: str, workspace_id: str, request: Request):
        principal = authorize(request, mutation=True, capability='read')
        if 'auth_epoch' not in principal or not hasattr(app.state.auth, 'issue_token'):
            raise PlannerError('TOKEN_SCOPE', 'Создание подключения требует пользовательского сеанса')
        service.read(project_id, principal['user_id'], workspace_id)
        with projects.database.transaction() as connection:
            access = service._access(connection, project_id, principal['user_id'])
        scopes = [scope for scope in ('read', 'edit', 'run') if scope in access['capabilities']]
        result = app.state.auth.issue_token(principal, project_id=project_id, scopes=scopes,
            ttl_seconds=600, agent_id='workspace:' + workspace_id)
        live.reset(workspace_id)
        return result

    @app.post(prefix + '/{workspace_id}/disconnect')
    def disconnect(project_id: str, workspace_id: str, request: Request):
        principal = authorize(request, mutation=True, capability='read')
        service.read(project_id, principal['user_id'], workspace_id)
        if not hasattr(app.state.auth, 'tokens'):
            raise PlannerError('TOKEN_SCOPE', 'Отзыв подключения требует режима с пользовательскими токенами')
        app.state.auth.revoke_workspace_tokens(principal['user_id'], project_id, workspace_id)
        live.reset(workspace_id)
        return {'revoked': True, 'runtime_stopped': False}
