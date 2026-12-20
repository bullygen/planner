"""Versioned transport for project revisions; MSB owns configuration semantics."""

from fastapi import Request
from typing import Literal
from urllib.parse import quote
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from planner.errors import PlannerError


def install_routes(app, service, authorize, json_body, check_paths):
    def signed_in(request, **options):
        return authorize(request, **options)['user_id']

    @app.get('/api/v1/public-projects')
    def public_catalogue(request: Request, after: str = '', limit: int = 30, search: str = ''):
        signed_in(request, capability='read')
        return service.public_catalogue(after=after, limit=limit, search=search)

    @app.get('/api/v1/projects/{project_id}/published/{revision}')
    def published(project_id: str, revision: str, request: Request, graph: str | None = None):
        return service.public_snapshot(project_id, signed_in(request, capability='read'), revision=revision, graph=graph)

    @app.get('/api/v1/projects/{project_id}/published/{revision}/status')
    def published_status(project_id: str, revision: str, request: Request):
        return service.public_snapshot(project_id, signed_in(request, capability='read'), revision=revision, status_only=True)

    @app.get('/api/v1/projects/{project_id}/visibility')
    def visibility(project_id: str, request: Request):
        return service.visibility(project_id, signed_in(request, capability='members'))

    @app.put('/api/v1/projects/{project_id}/visibility')
    async def set_visibility(project_id: str, request: Request):
        actor = signed_in(request, capability='members', mutation=True)
        body = await json_body(request, 'revision', 'version')
        return await run_in_threadpool(service.set_visibility, project_id, actor, **body)

    @app.post('/api/v1/projects/{project_id}/forks')
    async def copy_project(project_id: str, request: Request):
        actor = signed_in(request, capability='fork.project', mutation=True)
        body = await json_body(request, 'revision', 'title', message='Нужны исходная ревизия и название форка')
        return await run_in_threadpool(service.copy_project, project_id, actor, request_key=request.headers.get('idempotency-key'), **body)

    @app.get('/api/v1/projects/{project_id}/reviews')
    def reviews(project_id: str, request: Request, offset: int = 0, limit: int = 25):
        return service.list_reviews(project_id, authorize(request, capability='read')['user_id'], offset=offset, limit=limit)

    @app.post('/api/v1/projects/{project_id}/reviews')
    async def propose(project_id: str, request: Request):
        actor = authorize(request, capability='edit', mutation=True)['user_id']
        body = await json_body(request, 'branch', 'revision', 'title',
            message='Укажите ветвь, ревизию и название предложения')
        return await run_in_threadpool(service.propose, project_id, actor, request_key=request.headers.get('idempotency-key'), **body)

    @app.get('/api/v1/projects/{project_id}/reviews/{identity}')
    def preview_review(project_id: str, identity: str, request: Request):
        return service.review_preview(project_id, authorize(request, capability='read')['user_id'], identity)

    @app.post('/api/v1/projects/{project_id}/reviews/{identity}/decision')
    async def decide_review(project_id: str, identity: str, request: Request):
        actor = authorize(request, capability='members', mutation=True)['user_id']
        body = await json_body(request, 'action', 'expected_target',
            optional=('note',), message='Укажите решение и ревизию общей ветви')
        return await run_in_threadpool(service.decide_review, project_id, actor, identity, **body)

    @app.get('/api/v1/projects')
    def list_projects(request: Request, limit: int = 100, offset: int = 0, search: str = '', group: str = 'all'):
        actor = authorize(request, capability='read')['user_id']
        return service.list(actor, limit=limit, offset=offset, search=search, group=group)

    @app.delete('/api/v1/projects/{project_id}')
    def remove_project(project_id: str, request: Request):
        return service.remove_project(project_id, signed_in(request, capability='members', mutation=True))

    @app.get('/api/v1/authoring-library/{collection}')
    def authoring_profiles(collection: str, request: Request):
        from aps_app.projects.inputs.authoring_library import profiles
        signed_in(request, capability='read')
        return profiles(collection)

    @app.get('/api/v1/examples')
    def examples(request: Request, components: bool = False):
        from aps_app.projects.inputs.examples import catalogue
        signed_in(request, capability='read')
        return catalogue(components=components)

    @app.post('/api/v1/projects')
    async def create_project(request: Request):
        actor = authorize(request, 'member', mutation=True)['user_id']
        body = await json_body(request,
            optional=('title', 'example'), message='Укажите название проекта или выберите учебный пример')
        return await run_in_threadpool(service.create, actor, **body)

    @app.get('/api/v1/projects/{project_id}/branches')
    def list_branches(project_id: str, request: Request, after: str = '', limit: int = 30):
        return service.list_branches(project_id, authorize(request, capability='read')['user_id'], after=after, limit=limit)

    @app.get('/api/v1/projects/{project_id}/inputs')
    def inputs(project_id: str, request: Request, after: str = '', limit: int = 25):
        from aps_app.projects.inputs.uploads import input_catalogue
        who = authorize(request, capability='read')
        page = input_catalogue(service, project_id, who['user_id'], after=after, limit=limit)
        if 'scopes' in who and 'edit' not in who['scopes']:
            page['can_upload'] = False
        return page

    @app.get('/api/v1/projects/{project_id}/inputs/{sha256}')
    def download_input(project_id: str, sha256: str, request: Request):
        from fastapi.responses import FileResponse
        from aps_app.projects.inputs.uploads import download
        path, name = download(service, project_id, signed_in(request, capability='read'), sha256)
        return FileResponse(path, filename=name.rsplit('/', 1)[-1], media_type='application/octet-stream')

    @app.put('/api/v1/projects/{project_id}/inputs/{sha256}')
    @app.post('/api/v1/projects/{project_id}/inputs')
    async def upload(project_id: str, size_bytes: int, request: Request, filename: str, sha256: str | None = None,
                     replace_sha256: str | None = None):
        from aps_app.projects.inputs.uploads import InputUpload
        actor = authorize(request, capability='edit', mutation=True)['user_id']
        if 'content-encoding' in request.headers or ('content-length' in request.headers and request.headers['content-length'] != str(size_bytes)):
            raise PlannerError('INPUT_UPLOAD_SIZE', 'Передайте точные байты заявленного размера')
        value = InputUpload(service, project_id, actor, sha256, size_bytes, request.headers.get('content-type', 'application/octet-stream'),
                            filename, replace_sha256=replace_sha256)
        try:
            await run_in_threadpool(value.begin)
            async for block in request.stream():
                if block:
                    await run_in_threadpool(value.write, block)
            authorize(request, capability='edit', mutation=True)
            reference = await run_in_threadpool(value.finish)
            return JSONResponse(reference, headers={'X-APS-Input-Name': quote(value.filename, safe='')})
        finally:
            await run_in_threadpool(value.close)

    @app.get('/api/v1/projects/{project_id}/revisions/{revision}/history')
    def history(project_id: str, revision: str, request: Request, limit: int = 20):
        return service.history(project_id, authorize(request, capability='read')['user_id'], revision=revision, limit=limit)

    @app.get('/api/v1/projects/{project_id}/compare')
    def compare(project_id: str, request: Request, before: str, after: str, offset: int = 0, limit: int = 25):
        return service.compare_revisions(project_id, authorize(request, capability='read')['user_id'],
                                         before=before, after=after, offset=offset, limit=limit)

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

    @app.post('/api/v1/projects/{project_id}/personal-branch')
    def personal_branch(project_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='fork')['user_id']
        return service.personal_branch(project_id, actor)

    @app.post('/api/v1/projects/{project_id}/branches')
    async def fork(project_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='fork')['user_id']
        body = await json_body(request)
        return await run_in_threadpool(service.fork, project_id, body['revision'], body['branch_id'], actor,
                                      request_key=request.headers.get('idempotency-key'))

    @app.get('/api/v1/projects/{project_id}/members')
    def roster(project_id: str, request: Request, offset: int = 0, limit: int = 30):
        return service.membership_page(project_id, authorize(request, capability='members')['user_id'], offset=offset, limit=limit)

    @app.get('/api/v1/projects/{project_id}/member-candidates')
    def candidates(project_id: str, request: Request, search: str = '', offset: int = 0, limit: int = 30):
        return service.membership_page(project_id, authorize(request, capability='members')['user_id'],
                                       candidates=True, search=search, offset=offset, limit=limit)

    @app.put('/api/v1/projects/{project_id}/members/{user_id}')
    async def member(project_id: str, user_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='members')['user_id']
        body = await json_body(request,
            optional=('role', 'read_paths', 'write_paths', 'capabilities'), message='Неизвестные поля политики доступа')
        await run_in_threadpool(service.require_owner, project_id, actor)
        member = await run_in_threadpool(app.state.auth.resolve_user, user_id)
        expected = request.headers.get('if-match')
        if 'if-none-match' in request.headers:
            if request.headers['if-none-match'] != '*' or expected is not None:
                raise PlannerError('PROJECT_MEMBER_CONDITION', 'Некорректное условие изменения участника')
            expected = 'absent'
        await run_in_threadpool(service.set_member, project_id, actor, member['user_id'], expected=expected, **body)
        return {'ok': True}

    @app.delete('/api/v1/projects/{project_id}/members/{user_id}')
    def remove_member(project_id: str, user_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='members')['user_id']
        service.require_owner(project_id, actor)
        member = app.state.auth.resolve_user(user_id, active_only=False)
        service.remove_member(project_id, actor, member['user_id'], expected=request.headers.get('if-match'))
        return {'ok': True}

    @app.post('/api/v1/projects/{project_id}/branches/{branch_id}/configure')
    async def configure(project_id: str, branch_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='edit')['user_id']
        body = await json_body(request, 'base_revision', 'entity',
            optional=('source_text', 'source_origin', 'bindings', 'json_origin', 'library_profile'))
        check_paths(body['entity'])
        result = await run_in_threadpool(service.configure, project_id, branch_id, actor,
                                        request_key=request.headers.get('idempotency-key'), **body)
        status = {'accepted': 200, 'conflict': 409, 'invalid': 400, 'rejected': 403}[result['status']]
        return JSONResponse(result, status_code=status)

    @app.post('/api/v1/projects/{project_id}/branches/{branch_id}/world-preview')
    async def preview_world(project_id: str, branch_id: str, request: Request):
        actor = signed_in(request, capability='read')
        body = await json_body(request, 'revision', 'entity',
            optional=('source_text', 'previous_source', 'file_selection'), message='Укажите мир проекта')
        return await run_in_threadpool(service.preview_world, project_id, branch_id, actor, **body)

    @app.post('/api/v1/projects/{project_id}/branches/{branch_id}/workflow-preview')
    async def preview_workflow(project_id: str, branch_id: str, request: Request):
        actor = signed_in(request, capability='read')
        body = await json_body(request, 'revision', 'entity', 'source_origin', 'bindings',
            message='Укажите граф, исходный объект и входы')
        return await run_in_threadpool(service.preview_graph, project_id, branch_id, actor, **body)

    @app.get('/api/v1/projects/{project_id}/branches/{branch_id}/workflow-bindings')
    def read_bindings(project_id: str, branch_id: str, object_name: str, request: Request, revision: str | None = None):
        return service.read_bindings(project_id, branch_id, authorize(request, capability='read')['user_id'],
                                     object_name=object_name, revision=revision)

    @app.get('/api/v1/projects/{project_id}/branches/{branch_id}/workflow')
    def read_workflow(project_id: str, branch_id: str, request: Request, object_name: str, revision: str | None = None):
        actor = authorize(request, capability='read')['user_id']
        return service.read_source(project_id, branch_id, actor, object_name=object_name, revision=revision)

    @app.post('/api/v1/projects/{project_id}/branches/{branch_id}/workflow')
    async def save_workflow(project_id: str, branch_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='edit')['user_id']
        body = await json_body(request, 'base_revision', 'object_name', 'source_text', 'bindings')
        if not isinstance(body['bindings'], dict):
            raise PlannerError('SOURCE_BINDINGS_INVALID', 'bindings должен быть словарём входов')
        check_paths(body['bindings'])
        result = await run_in_threadpool(service.configure, project_id, branch_id, actor,
            base_revision=body['base_revision'], entity={'type': 'PipelineDefinition', 'name': body['object_name']},
            source_text=body['source_text'], code_edit=True, bindings=body['bindings'], source_guard=check_paths,
            request_key=request.headers.get('idempotency-key'))
        status = {'accepted': 200, 'conflict': 409, 'invalid': 400, 'rejected': 403}[result['status']]
        return JSONResponse(result, status_code=status)

    @app.get('/api/v1/projects/{project_id}/branches/{branch_id}/preparation')
    def read_preparation(project_id: str, branch_id: str, request: Request, object_name: str, revision: str | None = None):
        return service.read_preparation(project_id, branch_id, authorize(request, capability='read')['user_id'],
            object_name=object_name, revision=revision)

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
        body = await json_body(request, 'revision', 'operation', 'object_name', 'attributes',
            optional=('environment',), message='Нужны ревизия, операция, объект и параметры')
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

    @app.get('/api/v1/projects/{project_id}/jobs/{job_id}/calendar/spatial')
    def calendar_spatial(project_id:str, job_id:str, request:Request, layer:Literal['map','orbit'],
                         step:str|None=None, variant:str|None=None, time_s:float|None=None,
                         start_s:float|None=None, end_s:float|None=None, resource_id:str|None=None):
        return service.read_job(project_id,job_id,authorize(request,capability='read')['user_id'],calendar=layer,
                                step=step,variant=variant,cursor_s=time_s,start_s=start_s,end_s=end_s,resource_id=resource_id)

    @app.get('/api/v1/projects/{project_id}/jobs/{job_id}/calendar/catalogue')
    def calendar_catalogue(project_id: str, job_id: str, request: Request,
                           step: str | None = None, variant: str | None = None):
        return service.read_job(project_id, job_id, authorize(request, capability='read')['user_id'],
                                calendar='catalogue', step=step, variant=variant)

    @app.get('/api/v1/projects/{project_id}/jobs/{job_id}/calendar/solver')
    def calendar_solver(project_id: str, job_id: str, request: Request, step: str | None = None, variant: str | None = None,
                        section: Literal['rules','network','both']='both', constraint_goal: str | None = None):
        return service.read_job(project_id, job_id, authorize(request, capability='read')['user_id'], calendar='solver',
                                step=step, variant=variant, solver_section=section, constraint_goal=constraint_goal)

    @app.get('/api/v1/projects/{project_id}/jobs/{job_id}/calendar/series')
    def calendar_series(project_id: str, job_id: str, request: Request, step: str | None = None,
                        variant: str | None = None, field: str | None = None, start_s: float | None = None, end_s: float | None = None,
                        group_offset: int = 0, group_limit: int = 8, line_context: bool = False, constraint_goal: str | None = None, constraint_action: str | None = None):
        return service.read_job(project_id, job_id, authorize(request, capability='read')['user_id'], calendar='series',
                                step=step, variant=variant, plot_field=field, start_s=start_s, end_s=end_s,
                                group_offset=group_offset, group_limit=group_limit, line_context=line_context, constraint_goal=constraint_goal, constraint_action=constraint_action)

    @app.get('/api/v1/projects/{project_id}/jobs/{job_id}/calendar/baselines')
    def calendar_baselines(project_id: str, job_id: str, request: Request, dataset: str, step: str | None = None,
                           variant: str | None = None, a: str | None = None, b: str | None = None, offset: int = 0, limit: int = 20):
        return service.read_job(project_id,job_id,authorize(request,capability='read')['user_id'],calendar='baselines',
                                dataset=dataset,step=step,variant=variant,station_a=a,station_b=b,offset=offset,limit=limit)

    @app.get('/api/v1/projects/{project_id}/jobs/{job_id}/calendar/outputs')
    def calendar_outputs(project_id: str, job_id: str, request: Request, offset: int = 0, limit: int = 50):
        return service.read_job(project_id, job_id, authorize(request, capability='read')['user_id'], calendar='outputs', offset=offset, limit=limit)

    @app.get('/api/v1/projects/{project_id}/jobs/{job_id}/calendar')
    def calendar_window(project_id: str, job_id: str, request: Request, step: str | None = None,
                        start_s: float | None = None, end_s: float | None = None, offset: int = 0, limit: int = 100, variant: str | None = None):
        return service.calendar_window(project_id, job_id, authorize(request, capability='read')['user_id'],
                                       step=step, variant=variant, start_s=start_s, end_s=end_s, offset=offset, limit=limit)

    @app.get('/api/v1/projects/{project_id}/jobs/{job_id}/calendar/slots')
    def calendar_slots(project_id: str, job_id: str, request: Request, branch: str,
                       step: str | None = None, variant: str | None = None):
        from aps_app.projects.calendar import slots
        return slots(service, project_id, job_id, signed_in(request, capability='read'), branch, step, variant)

    @app.post('/api/v1/projects/{project_id}/jobs/{job_id}/calendar/file')
    async def calendar_file(project_id: str, job_id: str, request: Request):
        from aps_app.projects.calendar import download
        actor = signed_in(request, capability='read', mutation=True)
        body = await json_body(request, 'branch', 'step', 'changes', optional=('variant','movable','readable'))
        return await run_in_threadpool(download, service, project_id, job_id, actor, **body)

    @app.get('/api/v1/projects/{project_id}/jobs/{job_id}/calendar/compare')
    def calendar_compare(project_id: str, job_id: str, request: Request, other_job: str,
                         step: str | None = None, variant: str | None = None,
                         other_step: str | None = None, other_variant: str | None = None):
        from aps_app.projects.calendar import compare
        return compare(service, project_id, job_id, authorize(request, capability='read')['user_id'],
                       other_job=other_job, step=step, variant=variant, other_step=other_step, other_variant=other_variant)

    @app.post('/api/v1/projects/{project_id}/jobs/{job_id}/calendar/preview')
    async def calendar_preview(project_id: str, job_id: str, request: Request):
        from aps_app.projects.calendar import preview
        actor = signed_in(request, capability='read', mutation=True)
        body = await json_body(request, 'action_id', 'branch', 'step', 'changes', optional=('variant','forecast'))
        return await run_in_threadpool(preview, service, project_id, job_id, actor, **body)

    @app.post('/api/v1/projects/{project_id}/branches/{branch_id}/calendar')
    async def calendar_version(project_id: str, branch_id: str, request: Request):
        actor = authorize(request, mutation=True, capability='edit')['user_id']
        body = await json_body(request, 'base_revision','job','step','name',
                               optional=('changes','content','variant','movable'), max_bytes=9*1024**2)
        if ('content' in body and (not isinstance(body['content'], str) or 'changes' in body or 'movable' in body)
                or 'content' not in body and not isinstance(body.get('changes'), list)):
            raise PlannerError('CALENDAR_EDIT_SOURCE', 'Нужны версия, исходное задание, шаг и правки календаря')
        value = await run_in_threadpool(service.calendar_version, project_id, branch_id, actor, source_guard=check_paths,
                                        request_key=request.headers.get('idempotency-key'), **body)
        return JSONResponse(value, status_code={'accepted': 200, 'conflict': 409, 'invalid': 400, 'rejected': 403}[value['status']])

    @app.get('/api/v1/projects/{project_id}/jobs/{job_id}/benchmark')
    def benchmark(project_id:str,job_id:str,request:Request,step:str|None=None,offset:int=0,limit:int=20):
        return service.read_job(project_id,job_id,authorize(request,capability='read')['user_id'],
                                calendar='benchmark',step=step,limit=limit,offset=offset)

    @app.get('/api/v1/projects/{project_id}/jobs/{job_id}/value')
    def job_value(project_id: str, job_id: str, request: Request, path: str, step: str | None = None):
        return service.read_job(project_id, job_id, authorize(request, capability='read')['user_id'], field=path, step=step)

    @app.get('/api/v1/projects/{project_id}/jobs/{job_id}/commands')
    def command_receipt(project_id: str, job_id: str, request: Request, request_key: str):
        return service.command_receipt(project_id, job_id, authorize(request, capability='read')['user_id'], request_key)

    @app.get('/api/v1/projects/{project_id}/jobs/{job_id}/result')
    def result(project_id: str, job_id: str, request: Request):
        return service.read_job(project_id, job_id, authorize(request, capability='read')['user_id'], result=True)

    @app.post('/api/v1/projects/{project_id}/jobs/{job_id}/control')
    async def control(project_id: str, job_id: str, request: Request):
        principal = authorize(request, mutation=True, capability='run')
        body = await json_body(request, 'action', 'expected_version')
        return await run_in_threadpool(service.control_job, project_id, job_id, principal['user_id'],
                                      request_key=request.headers.get('idempotency-key'), **body)

    @app.get('/api/v1/projects/{project_id}/jobs/{job_id}/logs')
    def logs(project_id: str, job_id: str, request: Request, offset: int = 0, limit: int = 65536):
        return service.read_log(project_id, job_id, authorize(request, capability='read')['user_id'], offset=offset, limit=limit)

    @app.get('/api/v1/projects/{project_id}/environments')
    def environments(project_id: str, request: Request):
        from aps_app.projects.catalogue.store import EnvironmentStore
        principal = authorize(request, capability='read')
        with service.database.transaction() as connection:
            service._access(connection, project_id, principal['user_id'])
        return {'environments': EnvironmentStore(service.database).list()}

    @app.get('/api/v1/projects/{project_id}/environments/{environment_id}/catalogue')
    def catalogue(project_id: str, environment_id: str, request: Request):
        from aps_app.projects.catalogue.store import EnvironmentStore
        principal = authorize(request, capability='read')
        with service.database.transaction() as connection:
            service._access(connection, project_id, principal['user_id'])
        registry = EnvironmentStore(service.database)
        record = registry.get(environment_id)
        manifest = registry.manifest(record['manifest_digest'])
        return {'environment': record, 'catalog_digest': manifest['catalog_digest'],
                'engine_digest': manifest['engine_digest'], 'delivery': manifest['delivery'],
                'catalogue': manifest['catalogue'], 'scientific_readiness': manifest['scientific_readiness']}
