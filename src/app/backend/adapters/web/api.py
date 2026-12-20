"""FastAPI — authentication/transport adapter; все расчёты выполняет MSB в workers."""

import json
import os
import re
import secrets
import tempfile
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import msb_arch
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, RedirectResponse
from fastapi.staticfiles import StaticFiles
from msb_arch import ValidationError
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from aps_app.adapters.web.hosts import AllowedHostMiddleware, server_hosts
from aps_app.adapters.auth import monitor
from aps_app.adapters.auth.auth import server_auth
from aps_app.jobs.job_manager import JobManager
from planner import MissionPlanner
from planner.storage.layout import default_root
from planner.domain import MissionProject
from planner.errors import PlannerError
from planner.storage import ProjectStore, read_item
from planner.storage.local_project_store import safe_path

MAX_JSON_BYTES = 4 * 1024**2
MAX_UPLOAD_BYTES = 32 * 1024**2


def operation_value(response):
    """Восстановить код из ответа MSB. Остальные подробности исключения недоступны."""
    if response.ok:
        return response.value
    error_type = response.error_type
    if error_type == "PlannerError":
        code, separator, message = response.error.partition(": ")
        if separator and re.fullmatch(r"(?:[0-9]{4}_)?[A-Z][A-Z0-9_]{1,100}", code):
            if code == "0000_EXTERNAL_ERROR" and (source := re.match(r"\[([A-Za-z0-9_.-]{1,100})\] ", message)):
                raise PlannerError(code, message[source.end():], source_code=source[1], structured_details_available=False)
            raise PlannerError(code, message, structured_details_available=False)
    # Имена wire-ошибок сопоставляются только с публичным экспортом закреплённого MSB.
    named = getattr(msb_arch, error_type, None) if error_type in msb_arch.__all__ else None
    if error_type in {"KeyError", "TypeError", "ValueError"} or (
            isinstance(named, type) and issubclass(named, ValidationError)):
        raise PlannerError("INPUT_INVALID", "Поля конфигурации не прошли проверку MSB", error_type=error_type)
    raise PlannerError("OPERATION_FAILED", "Операция завершилась внутренней ошибкой; подробности сохранены в журнале")


async def json_body(request, *required, optional=None, message=None, code='INPUT_INVALID', max_bytes=MAX_JSON_BYTES):
    """Ограниченный body не позволяет занять память произвольным config upload."""
    data = bytearray()
    async for block in request.stream():
        data.extend(block)
        if len(data) > max_bytes:
            raise PlannerError("REQUEST_TOO_LARGE", f"Размер JSON превышает {max_bytes // 1024**2} МиБ")
    try:
        value = json.loads(data)
    except (ValueError, UnicodeError) as error:
        raise PlannerError("JSON_INVALID", "Некорректный JSON") from error
    if not isinstance(value, dict):
        raise PlannerError("JSON_INVALID", "Ожидается JSON object")
    if required or optional is not None:
        fields = set(value)
        if not fields.issuperset(required) or fields.difference(required, optional or ()):
            if message is None:
                message = ('Нужны ' + ', '.join(required[:-1]) + ' и ' + required[-1]
                           if len(required) > 1 else 'Проверьте поля запроса')
            raise PlannerError(code, message)
    return value


def check_server_input_paths(value, *, allowed_files=(), file_keys=()):
    """Браузер выбирает только объявленные плагинами файлы; host paths запрещены."""
    if isinstance(value, dict):
        for key, nested in value.items():
            if key in {"provenance", "diagnostics", "artifacts", "payload_refs"}:
                # Эти поля не используются для выбора входов native runner.
                continue
            if key in {"entrypoint", "python_module", "executable", "working_directory", "root", "data_root", "command", "shell"}:
                raise PlannerError("CONFIG_PATH_FORBIDDEN", "Проект не выбирает исполняемые файлы или серверные каталоги")
            if isinstance(nested, str) and (key.endswith(("_path", "_file", "_directory"))
                    or key in {"path", "filename"} or key in file_keys):
                if key == "relative_path" and nested.startswith("objects/sha256/") and ".." not in nested:
                    continue
                if nested not in allowed_files:
                    raise PlannerError("CONFIG_PATH_FORBIDDEN", "Входной файл должен быть объявлен установленным плагином", field=key)
            check_server_input_paths(nested, allowed_files=allowed_files, file_keys=file_keys)
    elif isinstance(value, list):
        for nested in value:
            check_server_input_paths(nested, allowed_files=allowed_files, file_keys=file_keys)


def create_app(data_root=None, *, allow_insecure_lan=None, allowed_hosts=None, auth_store=None, plugins=None,
               authentication_mode=None):
    """Настройки принадлежат серверу; проект не ослабляет HTTPS, роли или path guards."""
    data_root = Path(data_root) if data_root is not None else default_root()
    insecure = os.environ.get("ALLOW_INSECURE_LAN", "false").lower() == "true" if allow_insecure_lan is None else allow_insecure_lan
    session_cookie = 'planner_session' if insecure else '__Host-planner_session'
    hosts = server_hosts(allowed_hosts, authentication_mode)
    from functools import lru_cache, partial

    from planner.runtime.extensions import installed_plugins, validate_plugins, web_descriptors
    extensions = installed_plugins() if plugins is None else validate_plugins(plugins)
    input_files = frozenset(name for plugin in extensions for name in plugin.configuration_files)
    input_file_keys = frozenset(name for plugin in extensions for name in plugin.configuration_file_keys)
    planner_factory = partial(MissionPlanner, plugins=extensions, job_reader=lambda job_id: jobs.get(job_id))
    extension_assets = {(view.name, name): path for plugin in extensions
                        for view in plugin.web_extensions for name, path in view.assets.items()}
    store, jobs = ProjectStore(data_root), None
    jobs = JobManager(store, plugins=extensions)
    auth = server_auth(data_root, database=jobs.queue.database, auth_store=auth_store)
    app = FastAPI(title="Научные эксперименты", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store, app.state.jobs, app.state.auth = store, jobs, auth
    from aps_app.projects.service import ProjectService
    project_service = ProjectService(jobs.queue.database, store, plugins=extensions, jobs=jobs,
                                     default_environment=os.environ.get('APS_DEFAULT_JOB_ENVIRONMENT'))
    app.state.project_service = project_service

    @app.exception_handler(PlannerError)
    async def domain_error(_request, error):
        """Стабильные codes передаются UI без внутренних stack traces и passwords."""
        status = {"AUTH_REQUIRED": 401, "LOGIN_INVALID": 401, "ROLE_FORBIDDEN": 403, "CSRF_INVALID": 403,
                  "USER_EXISTS": 409, "LOGIN_THROTTLED": 429, "REVISION_CONFLICT": 409, "REQUEST_TOO_LARGE": 413,
                  "PROJECT_FORBIDDEN": 403, "BRANCH_PROTECTED": 403, "IDEMPOTENCY_CONFLICT": 409,
                  "REVIEW_NOT_FOUND": 404, "REVIEW_CONFLICT": 409, "REVIEW_CLOSED": 409,
                  "TOKEN_SCOPE": 403, "TOKEN_AUDIENCE": 401, "TOKEN_NOT_FOUND": 404,
                  "JOB_VERSION_CONFLICT": 409, "LOG_CURSOR_INVALID": 409, "EVENT_CURSOR_INVALID": 409, "MEMBERSHIP_CONFLICT": 412,
                  "SUBMISSION_NOT_FOUND": 404, "COMMAND_NOT_FOUND": 404,
                  "ENVIRONMENT_REVISION_CONFLICT": 409, "ENVIRONMENT_NOT_FOUND": 404,
                  'AGENT_CONFLICT': 409, 'AGENT_CONTEXT_STALE': 409, 'AGENT_SESSION_LIMIT': 409,
                  'AGENT_CHAT_NOT_FOUND': 404, 'AGENT_TURN_NOT_FOUND': 404, 'OLLAMA_PROFILE_NOT_FOUND': 404, 'OLLAMA_UNREACHABLE': 503, 'OLLAMA_TIMEOUT': 504,
                  'OLLAMA_PROVIDER_ERROR': 502, 'OLLAMA_PROTOCOL_ERROR': 502, 'OLLAMA_MODEL_CHANGED': 409,
                  'OLLAMA_PROBE_ACTIVE': 409, 'RESOURCE_REVISION_CONFLICT': 409, 'RESOURCE_CAPACITY_IN_USE': 409,
                  'RESOURCE_MIGRATION_REQUIRED': 409, 'RESOURCE_POOL_NOT_FOUND': 404,
                  'DOC_NOT_FOUND': 404, 'DOC_FULL_READ_REQUIRED': 403,
                  'REFERENCE_NOT_FOUND': 404, 'REFERENCE_UNAVAILABLE': 503, 'REFERENCE_VERSION_CHANGED': 409,
                  'WORKSPACE_NOT_FOUND': 404, 'WORKSPACE_FILE_NOT_FOUND': 404,
                  'WORKSPACE_CONFLICT': 409, 'WORKSPACE_UNAPPLIED': 409,
                  "BRANCH_NOT_FOUND": 404, "REVISION_NOT_FOUND": 404, "DRAFT_NOT_FOUND": 404,
                  "PROJECT_NOT_FOUND": 404, "PROJECT_OBJECT_NOT_FOUND": 404, "JOB_NOT_FOUND": 404, "OPERATION_FAILED": 500}.get(error.symbol, 400)
        return JSONResponse(error.to_dict(), status_code=status)

    @app.exception_handler(RequestValidationError)
    @app.exception_handler(HTTPException)
    @app.exception_handler(Exception)
    async def transport_error(_request, error):
        # Keep the HTTP status and protocol headers. Framework details can echo secrets.
        status = error.status_code if isinstance(error, HTTPException) else 422 if isinstance(error, RequestValidationError) else 500
        if status == 404:
            reason = PlannerError('HTTP_ROUTE_NOT_FOUND', 'Адрес или файл не найден')
        elif status == 405:
            reason = PlannerError('HTTP_METHOD_NOT_ALLOWED', 'Метод запроса не поддерживается по этому адресу')
        elif status < 500:
            reason = PlannerError('HTTP_REQUEST_INVALID', 'Проверьте параметры и формат запроса')
        else:
            reason = PlannerError('HTTP_SERVER_FAILURE', 'Ошибка обработки запроса. Проверьте журнал сервера')
        headers = error.headers if isinstance(error, HTTPException) else None
        return JSONResponse(reason.to_dict(), status_code=status, headers={**(headers or {}), 'Cache-Control': 'no-store'})

    @app.exception_handler(KeyError)
    @app.exception_handler(ValueError)
    async def invalid_input(_request, _error):
        """Не выводить введённые значения/системные пути в ответ на malformed input."""
        return JSONResponse({"code": "0511_INPUT_INVALID", "message": "Неверные поля, типы или значения запроса"}, status_code=400)

    @app.exception_handler(FileNotFoundError)
    async def missing_file(_request, _error):
        """Отсутствующий файл не раскрывает абсолютные пути сервера."""
        return JSONResponse({"code": "0462_FILE_NOT_FOUND", "message": "Файл или проект не найден"}, status_code=404)

    @app.middleware("http")
    async def transport_policy(request, call_next):
        """HTTPS и browser isolation headers применяются также к static UI."""
        if request.url.scheme != "https" and not insecure and request.url.path != "/health":
            return JSONResponse({"code": "0488_HTTPS_REQUIRED", "message": "Требуется HTTPS; HTTP разрешается только ALLOW_INSECURE_LAN=true"}, status_code=400)
        origin = request.headers.get("origin")
        if origin and request.method not in ("GET", "HEAD", "OPTIONS"):
            try:
                parsed = urlsplit(origin)
                same_origin = parsed.netloc == request.url.netloc and parsed.scheme == request.url.scheme
            except ValueError:
                same_origin = False
            if not same_origin:
                return JSONResponse({"code": "0848_ORIGIN_FORBIDDEN", "message": "Недопустимый origin"}, status_code=403)
        response = await call_next(request)

        nonce = getattr(request.state, 'editor_style_nonce', None)
        editor_styles = f" 'nonce-{nonce}'" if nonce else ""
        immutable_asset = response.status_code in (200, 304) and re.fullmatch(
            r'/workbench/assets/[\w.-]+-[\w-]{8}\.(?:js|mjs|css|woff2?)', request.url.path)
        response.headers.update({"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
                                 "Referrer-Policy": "same-origin",
                                 "Cache-Control": "private, max-age=31536000, immutable" if immutable_asset else "no-store",
                                 "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'" + editor_styles + "; img-src 'self' blob:; connect-src 'self'; frame-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"})
        if request.url.path in ('/workbench/pyodide.asm.wasm', '/workbench/python_stdlib.zip',
                                '/workbench/pyodide-lock.json', '/workbench/numpy.whl', '/workbench/local-python.js'):
            response.headers["Cache-Control"] = "private, no-cache"
        if request.url.path == '/workbench/local-python.js':
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; script-src 'wasm-unsafe-eval'; connect-src 'none'; "
                "worker-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        return response

    def authorize(request, role="viewer", *, mutation=False, capability=None):
        """Все endpoints, включая artifacts и progress, проходят одинаковый RBAC."""
        authorization = request.headers.get('authorization')
        if authorization:
            scheme, separator, token = authorization.partition(' ')
            if scheme.lower() != 'bearer' or not separator or request.cookies.get('planner_session') or request.cookies.get('__Host-planner_session'):
                raise PlannerError('AUTH_REQUIRED', 'Нужен один способ аутентификации')
            user = auth.authenticate_token(token, audience='aps-api-v1')
            if (role != 'viewer' or not request.url.path.startswith('/api/v1/projects/')
                    or request.path_params.get('project_id') != user['project_id']
                    or capability not in user['scopes']):
                raise PlannerError('TOKEN_SCOPE', 'Токен не разрешает этот проект или действие')
            return user
        user = auth.authenticate(request.cookies.get(session_cookie), minimum_role=role,
                                 csrf_token=request.headers.get("x-csrf-token"), mutation=mutation)
        if not request.url.path.startswith('/api/v1/'):
            # File projects and jobs share one store without per-account ACLs.
            if user['role'] == 'member' and request.url.path.split('/')[1:3] in (['api', 'projects'], ['api', 'jobs']):
                raise PlannerError('ROLE_FORBIDDEN', 'Используйте личные проекты Workbench')
            project_id = request.path_params.get('project_id', '')
            job_id = request.path_params.get('job_id')
            if job_id:
                project_id = jobs.get(job_id)['project_id']
            require_file_project(project_id)
        return user

    def require_file_project(project_id):
        # A durable ACL reservation precedes files, including a failed creation.
        # Project access depends on its reservation, independently of the ID prefix.
        if project_id and project_service.is_managed(project_id):
            raise PlannerError('PROJECT_FORBIDDEN', 'Для управляемого проекта нужен API ревизий')

    from aps_app.projects.http import install_routes
    install_routes(app, project_service, authorize, json_body,
                   partial(check_server_input_paths, allowed_files=input_files, file_keys=input_file_keys))
    from aps_app.adapters.reference.http import install_routes as install_reference_routes
    install_reference_routes(app, project_service, authorize)
    from aps_app.workspaces.http import install_routes as install_workspace_routes
    install_workspace_routes(app, project_service, authorize, json_body,
        partial(check_server_input_paths, allowed_files=input_files, file_keys=input_file_keys))
    from aps_app.docs_sync.http import install_routes as install_document_routes
    install_document_routes(app, project_service, authorize, json_body)
    from aps_app.projects.catalogue.http import install_routes as install_catalogue_routes
    install_catalogue_routes(app, project_service, authorize, json_body)
    from aps_app.projects.results.context import install_routes as install_context_routes
    install_context_routes(app, project_service, authorize)
    from aps_app.adapters.mcp.server import install as install_mcp
    install_mcp(app, allowed_hosts=hosts,
        check_paths=partial(check_server_input_paths, allowed_files=input_files, file_keys=input_file_keys))

    from aps_app.adapters.agents.http import install as install_agent_profiles
    install_agent_profiles(app, project_service, authorize, json_body)

    @app.post('/api/v1/tokens')
    async def issue_token(request: Request):
        principal = authorize(request, mutation=True)
        body = await json_body(request, 'project_id', 'scopes',
            optional=('audience', 'ttl_seconds', 'agent_id'), message='Нужны проект и список прав токена', code='1508_TOKEN_POLICY_INVALID')
        return await run_in_threadpool(auth.issue_token, principal, **body)

    @app.post('/api/v1/tokens/desktop')
    async def issue_desktop_token(request: Request):
        principal = authorize(request, mutation=True)
        body = await json_body(request, 'scopes', message='Укажите права Codex Desktop', code='1508_TOKEN_POLICY_INVALID')
        return await run_in_threadpool(auth.issue_desktop_token, principal, **body)

    @app.get('/api/v1/tokens')
    def list_tokens(request: Request, project_id: str | None = None, audience: str | None = None):
        return auth.tokens(authorize(request)['user_id'], project_id=project_id, audience=audience)

    @app.delete('/api/v1/tokens/{token_id}')
    def revoke_token(token_id: str, request: Request):
        auth.revoke_token(authorize(request, mutation=True)['user_id'], token_id)
        return {'ok': True}

    @app.put('/api/admin/environments/{environment_id}')
    async def publish_environment(environment_id: str, request: Request):
        from aps_app.projects.catalogue.store import EnvironmentStore
        principal = authorize(request, 'admin', mutation=True)
        body = await json_body(request, 'manifest', 'expected_revision',
            optional=('label', 'enabled'), code='0380_ENVIRONMENT_INVALID')
        result = await run_in_threadpool(EnvironmentStore(jobs.queue.database).publish, environment_id, **body)
        auth.audit(principal['username'], 'environment:publish', environment_id)
        return result

    @app.get("/health")
    def health():
        """Liveness не раскрывает проекты, версии секретов или private filesystem."""
        return {"status": "ok", "service": "mission-planner"}

    async def session_credentials(request, action, *, status_code=200):
        body = await json_body(request, 'username', 'password',
            message='Укажите имя пользователя и пароль', code='1617_USER_INVALID')
        address = request.client.host if request.client else "unknown"
        answer = await run_in_threadpool(action, body["username"], body["password"], address)
        response = JSONResponse({"user": answer["user"], "csrf_token": answer["csrf_token"]}, status_code=status_code)
        response.set_cookie(session_cookie, answer["token"], httponly=True, secure=not insecure, samesite="strict",
                            max_age=auth.session_seconds, path="/")
        return response

    @app.post("/api/session/login")
    async def login(request: Request):
        return await session_credentials(request, auth.login)

    @app.post("/api/session/register")
    async def register(request: Request):
        return await session_credentials(request, auth.register, status_code=201)

    @app.get("/api/session")
    def session(request: Request):
        """Восстановить browser session после reload без хранения токенов в localStorage."""
        return auth.session_response(request.cookies.get(session_cookie))

    @app.post("/api/session/logout")
    def logout(request: Request):
        """Logout требует CSRF и отзывает bearer token на сервере."""
        authorize(request, mutation=True)
        auth.logout(request.cookies.get(session_cookie))
        response = JSONResponse({"ok": True})
        response.delete_cookie(session_cookie, secure=not insecure, httponly=True, samesite="strict")
        return response

    @lru_cache(maxsize=1)
    def installed_catalogue():
        # Plugins are fixed when this app is created. Sessions still authorize each request.
        with planner_factory(MissionProject(name='catalogue')) as catalogue_planner:
            return catalogue_planner.get_catalogue()

    @app.get("/api/catalogue")
    def catalogue(request: Request):
        """Model/operations берутся из MSB introspection, не дублируются в HTTP dispatch."""
        authorize(request)
        return installed_catalogue() | {"web_extensions": web_descriptors(extensions)}

    @app.get("/api/extensions/{extension}/{asset}")
    def extension_asset(extension: str, asset: str, request: Request):
        """Только авторизованному клиенту и только файлы установленного расширения."""
        authorize(request)
        target = extension_assets.get((extension, asset))
        if target is None:
            raise PlannerError("ARTIFACT_FORBIDDEN", "Файл интерфейса не объявлен расширением")
        return FileResponse(target)

    @app.get("/api/projects")
    def projects(request: Request):
        authorize(request)
        return [row for row in store.list_projects() if not project_service.is_managed(row['id'])]

    @app.post("/api/projects")
    async def create_project(request: Request):
        user = authorize(request, "planner", mutation=True)
        body = await json_body(request)
        require_file_project(body['id'])
        try:
            project = store.create(body["id"], body.get("title", "Научный эксперимент"))
        except FileExistsError as error:
            raise PlannerError("PROJECT_EXISTS", "Проект уже существует") from error
        auth.audit(user["username"], "create_project", project.name)
        return {"id": project.name, "fingerprint": project.fingerprint()}

    @app.get("/api/projects/{project_id}")
    def get_project(project_id: str, request: Request):
        authorize(request)
        project = store.open(project_id)
        return {"project": project.to_dict(), "fingerprint": project.fingerprint()}

    @app.get("/api/projects/{project_id}/constraint-coverage")
    def inspect_constraint_coverage(project_id: str, request: Request, object_name: str | None = None,
                                    offset: int = 0, page_size: int = 100):
        """Viewer читает общий MSB отчёт; telemetry и модели не материализуются."""
        authorize(request)
        project = store.open(project_id)
        with planner_factory(project) as planner:
            result = operation_value(planner.constraint_coverage(project, object_name=object_name,
                                     offset=offset, page_size=page_size, raise_on_error=False))
        return result.to_dict()

    @app.get("/api/projects/{project_id}/objects/{object_name}")
    def inspect_object(project_id: str, object_name: str, request: Request, materialize: bool = False):
        """Большие массивы читаются только по явному запросу инспектора."""
        authorize(request)
        return read_item(store, project_id, object_name, materialize=materialize).to_dict()

    @app.get("/api/projects/{project_id}/objects/{object_name}/telemetry")
    def inspect_telemetry(project_id: str, object_name: str, request: Request):
        """Ленивый каталог величин и причин отказа без передачи полного trace в браузер."""
        authorize(request)
        from planner.runtime.telemetry import telemetry_summary
        entity = read_item(store, project_id, object_name, materialize=True)
        return telemetry_summary(entity, plugins=extensions)

    @app.get("/api/projects/{project_id}/objects/{object_name}/tasks/{task_name}")
    def read_task(project_id: str, object_name: str, task_name: str, request: Request):
        """Общая read-only поверхность: доступен только объявленный просмотр результата."""
        authorize(request)
        project = store.open(project_id)
        with planner_factory(project, artifact_store=store) as planner:
            task = planner.registry.task(task_name)
            if not task.READ_ONLY:
                raise PlannerError('TASK_NOT_READ_ONLY', 'Вычислительный шаг выполняется через очередь')
            arguments = dict(request.query_params)
            if set(arguments) & {'task', 'obj', 'operation', 'method', 'raise_on_error'}:
                raise PlannerError('TASK_ARGUMENT_INVALID', 'Параметры представления не могут менять маршрут операции')
            result = operation_value(planner.run_task(project.get_item(object_name),
                task=task_name, raise_on_error=False, **arguments))
        return JSONResponse(result.to_dict() if hasattr(result, 'to_dict') else result,
            headers={'Content-Disposition': 'attachment; filename="result.json"'})

    @app.get("/api/projects/{project_id}/objects/{object_name}/plot/{kind}")
    def plot(project_id: str, object_name: str, kind: str, request: Request, field: str | None = None):
        """Matplotlib Agg выполняется в threadpool FastAPI, без display и внешних CDN."""
        authorize(request)
        from planner.runtime.plots import render_plot
        project = store.open(project_id)
        from planner.runtime.extensions import plot_view
        from planner.storage.payloads import hydrate
        subject = project.get_item(object_name)
        view = plot_view(subject, kind, extensions)
        subject = view.subject(subject, kind) if view else subject
        if kind == 'schedule':
            with planner_factory(project, artifact_store=store) as planner:
                return Response(render_plot(subject, kind, field=field, plugins=extensions, planner=planner), media_type='image/png')
        entity = hydrate(subject, store, project_id)
        return Response(render_plot(entity, kind, field=field, plugins=extensions), media_type="image/png")

    @app.post("/api/projects/{project_id}/clone")
    async def clone_project(project_id: str, request: Request):
        user = authorize(request, "planner", mutation=True)
        body = await json_body(request)
        require_file_project(body['new_id'])
        project = await run_in_threadpool(store.clone, project_id, body["new_id"])
        auth.audit(user["username"], "clone", project_id + "/" + project.name)
        return {"id": project.name, "fingerprint": project.fingerprint()}

    @app.post("/api/projects/{project_id}/archive")
    async def archive_project(project_id: str, request: Request):
        user = authorize(request, "planner", mutation=True)
        body = await json_body(request)
        if type(body["archived"]) is not bool:
            raise PlannerError("INPUT_INVALID", "archived должен быть логическим значением")
        def change(project):
            project.get_item("metadata").archived = body["archived"]
        await run_in_threadpool(store.mutate, project_id, change, body["fingerprint"])
        auth.audit(user["username"], "archive", project_id)
        return {"fingerprint": store.open(project_id).fingerprint()}

    @app.get("/api/projects/{project_id}/verify")
    def verify_project(project_id: str, request: Request):
        authorize(request)
        return store.verify(project_id)

    @app.get("/api/projects/{project_id}/bundle")
    def export_project(project_id: str, request: Request):
        user = authorize(request)
        descriptor, filename = tempfile.mkstemp(suffix=".tar.gz", dir=store.root)
        os.close(descriptor)
        path = Path(filename)
        try:
            store.export_bundle(project_id, path)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        auth.audit(user["username"], "export", project_id)
        return FileResponse(path, filename=project_id + ".tar.gz", media_type="application/gzip",
                            background=BackgroundTask(path.unlink, missing_ok=True))

    @app.put("/api/projects/{project_id}/bundle")
    async def import_project(project_id: str, request: Request):
        """Потоковая загрузка bundle; распаковка отдельно проверяет expanded quota и hashes."""
        user = authorize(request, "planner", mutation=True)
        descriptor, filename = tempfile.mkstemp(suffix=".tar.gz", dir=store.root)
        path = Path(filename)
        try:
            total = 0
            with os.fdopen(descriptor, "wb") as stream:
                async for chunk in request.stream():
                    total += len(chunk)
                    if total > store.quota_bytes:
                        raise PlannerError("REQUEST_TOO_LARGE", "Bundle превышает квоту проекта")
                    stream.write(chunk)
            project = await run_in_threadpool(store.import_bundle, project_id, path)
            auth.audit(user["username"], "import", project_id)
            return {"id": project.name, "fingerprint": project.fingerprint()}
        finally:
            path.unlink(missing_ok=True)

    @app.post("/api/projects/{project_id}/operations/{operation}")
    async def operation(project_id: str, operation: str, request: Request):
        """Тонкий operation adapter: тяжелый запрос превращается в immutable worker job."""
        authorize(request)
        body = await json_body(request)
        if (set(body) - {'object_name', 'attributes', 'fingerprint', 'dry_run', 'contract_version'}
                or type(body.get('dry_run', False)) is not bool
                or 'object_name' in body and not isinstance(body['object_name'], (str, type(None)))
                or not body.get('dry_run') and not isinstance(body.get('fingerprint'), str)):
            raise PlannerError('INPUT_INVALID', 'Неизвестные управляющие поля запроса операции')
        attributes = body.get("attributes", {})
        if not isinstance(attributes, dict) or "raise_on_error" in attributes:
            raise PlannerError("INPUT_INVALID", "Аргументы операции должны быть JSON объектом без служебного поля raise_on_error")
        descriptor = jobs.catalogue.resolve(operation, attributes)
        if 'http' not in descriptor.interfaces or not descriptor.permissions:
            raise PlannerError('OPERATION_FORBIDDEN', 'Операция не опубликована для HTTP')
        role = 'admin' if 'admin' in descriptor.permissions else 'planner' if 'write' in descriptor.permissions else 'viewer'
        user = authorize(request, role, mutation=True)
        check_server_input_paths(attributes, allowed_files=input_files, file_keys=input_file_keys)
        # Импортированный локальным CLI проект проходит ту же границу перед исполнением.
        project_input = await run_in_threadpool(store.open, project_id)
        target = body.get('object_name')
        obj = project_input if target in (None, project_input.name) else project_input.get_item(target)
        if obj is not project_input:
            from planner.domain import ModelRegistryEntry
            # ModelContract содержит source paths build provenance, которые не
            # используются как native inputs. Model loader отдельно проверяет
            # content-addressed ArtifactRef, hash и weights_only state_dict.
            if not isinstance(obj, ModelRegistryEntry):
                check_server_input_paths(obj.to_dict(), allowed_files=input_files, file_keys=input_file_keys)
        if body.get('dry_run'):
            fingerprint = project_input.fingerprint()
            if body.get('fingerprint', fingerprint) != fingerprint:
                raise PlannerError('REVISION_CONFLICT', 'Исходный проект уже изменён')
            with planner_factory(project_input, artifact_store=store) as planner:
                normalized = await run_in_threadpool(planner.validate_request, operation, obj, attributes,
                                                     contract_version=body.get('contract_version'))
            return {'valid': True, 'operation': descriptor.id, 'attributes': normalized,
                    'contract_version': descriptor.contract_version, 'fingerprint': fingerprint}
        if body.get('contract_version', descriptor.contract_version) != descriptor.contract_version:
            raise PlannerError('OPERATION_VERSION_UNSUPPORTED', 'Несовместимая версия операции')
        if operation in jobs.HEAVY_OPERATIONS:
            result = await run_in_threadpool(jobs.enqueue, project_id, operation,
                '' if obj is project_input else obj.name, attributes, user["username"], body["fingerprint"])
            result.pop("token", None)
            auth.audit(user["username"], "enqueue:" + operation, result["id"])
            return {"job": result}
        if descriptor.execution_kind != 'interactive':
            raise PlannerError("OPERATION_FORBIDDEN", "Операция требует другую среду исполнения")
        def apply(project):
            from planner.ports.operation import portable
            journal = store.project_path(project_id) / "runs" / f"manual-{uuid.uuid4().hex}" / "journal.json"
            with planner_factory(project, artifact_store=store, journal_path=journal) as planner:
                obj = project if target in (None, project.name) else project.get_item(target)
                result = operation_value(getattr(planner, operation)(obj, raise_on_error=False, **attributes))
                return portable(result)
        result = await run_in_threadpool(store.mutate, project_id, apply, body["fingerprint"])
        auth.audit(user["username"], operation, project_id)
        return {"result": result, "fingerprint": store.open(project_id).fingerprint()}

    @app.get("/api/jobs")
    def list_jobs(request: Request, project_id: str | None = None):
        authorize(request)
        return [{**{key: value for key, value in job.items() if key not in {"token", "attributes"}},
                 "compute_budget": job["attributes"].get("compute_budget", {})} for job in jobs.list(project_id)
                if not project_service.is_managed(job['project_id'])]

    @app.get("/api/jobs/{job_id}/artifacts/{filename}")
    def run_artifact(job_id: str, filename: str, request: Request):
        """Инспектор воспроизводимости читает фиксированный набор run artifacts."""
        authorize(request)
        if filename not in {"manifest.json", "pipeline.json", "engine-lock.json", "journal.json", "metrics.json", "error.json", "worker.log", "usage.json", "simulator-calls.json", "evaluation-measurements.jsonl"}:
            raise PlannerError("ARTIFACT_FORBIDDEN", "Этот файл не опубликован в инспекторе")
        job = jobs.get(job_id)
        path = safe_path(store.project_path(job["project_id"]), f"runs/{job_id}/{filename}")
        return FileResponse(path, media_type="application/json" if filename.endswith(".json") else
                            "application/x-ndjson" if filename.endswith(".jsonl") else "text/plain")

    @app.post("/api/jobs/{job_id}/{action}")
    def control_job(job_id: str, action: str, request: Request):
        user = authorize(request, "planner", mutation=True)
        result = jobs.request(job_id, action)
        result.pop("token", None)
        auth.audit(user["username"], "job:" + action, job_id)
        return result

    @app.get("/api/projects/{project_id}/files")
    def files(project_id: str, request: Request):
        authorize(request)
        root = store.project_path(project_id) / "files"
        return [{"path": str(path.relative_to(root)), "size_bytes": path.stat().st_size} for path in sorted(root.rglob("*"))
                if path.is_file() and not path.is_symlink() and ".versions" not in path.parts]

    @app.put("/api/projects/{project_id}/files/{relative:path}")
    async def upload(project_id: str, relative: str, request: Request):
        user = authorize(request, "planner", mutation=True)
        content = bytearray()
        async for chunk in request.stream():
            content.extend(chunk)
            if len(content) > MAX_UPLOAD_BYTES:
                raise PlannerError("REQUEST_TOO_LARGE", "Файл превышает HTTP upload limit 32 MiB")
        store.upload(project_id, relative, bytes(content))
        auth.audit(user["username"], "upload", project_id + "/" + relative)
        return {"ok": True}

    @app.get("/api/projects/{project_id}/files/{relative:path}")
    def download(project_id: str, relative: str, request: Request):
        authorize(request)
        path = safe_path(store.project_path(project_id) / "files", relative)
        return FileResponse(path, media_type="application/octet-stream", filename=path.name, content_disposition_type="attachment")

    @app.delete("/api/projects/{project_id}/files/{relative:path}")
    def trash(project_id: str, relative: str, request: Request):
        user = authorize(request, "planner", mutation=True)
        token = store.trash(project_id, relative)
        auth.audit(user["username"], "trash", project_id + "/" + relative)
        return {"restore_token": token}

    @app.post("/api/projects/{project_id}/restore/{token}")
    def restore(project_id: str, token: str, request: Request):
        user = authorize(request, "planner", mutation=True)
        store.restore(project_id, token)
        auth.audit(user["username"], "restore", project_id)
        return {"ok": True}

    @app.get("/api/resources")
    def resources(request: Request):
        """Доступные RAM/CPU и текущие настройки для формы запуска задания."""
        authorize(request)
        from aps_app.jobs.queue.resource_policy import policy_status
        return {**policy_status(store.root), "heavy_operations": sorted(jobs.HEAVY_OPERATIONS),
                "training_operations": sorted(jobs.TRAINING_OPERATIONS), "task_kinds": jobs.task_kinds()}

    @app.put("/api/admin/resources")
    async def resource_settings(request: Request):
        """Администратор меняет бюджеты новых jobs без перезапуска web/worker."""
        user = authorize(request, "admin", mutation=True)
        body = await json_body(request)
        from aps_app.jobs.queue.resource_policy import update_policy
        result = await run_in_threadpool(update_policy, store.root, body["policies"], body["revision"])
        auth.audit(user["username"], "resource-policy:update", result["revision"])
        return result

    @app.get('/api/admin/resource-pools')
    def resource_pools(request: Request):
        authorize(request, 'admin')
        return jobs.queue.resources.snapshot()

    @app.put('/api/admin/resource-pools/{pool_id}')
    async def configure_resource_pool(pool_id: str, request: Request):
        user = authorize(request, 'admin', mutation=True)
        body = await json_body(request, 'capacity', 'expected_revision',
            optional=('enabled', 'kinds', 'environments'), code='1039_RESOURCE_POLICY_INVALID')
        result = await run_in_threadpool(jobs.queue.resources.configure_pool, pool_id, **body)
        auth.audit(user['username'], 'resource-pool:update', pool_id)
        return result

    @app.put('/api/admin/resource-quotas/{scope}/{subject}')
    async def configure_resource_quota(scope: str, subject: str, request: Request):
        user = authorize(request, 'admin', mutation=True)
        body = await json_body(request, 'capacity', 'expected_revision', code='1039_RESOURCE_POLICY_INVALID')
        result = await run_in_threadpool(jobs.queue.resources.configure_quota, scope, subject, **body)
        auth.audit(user['username'], 'resource-quota:update', scope + ':' + subject)
        return result

    @app.get('/api/admin/overview')
    def overview(request: Request):
        authorize(request, 'admin')
        return monitor.overview(auth)

    @app.get('/api/admin/projects/{project}/history')
    def history(project: str, request: Request, offset: int = 0):
        authorize(request, 'admin')
        return monitor.project_history(auth, project, offset)

    @app.post('/api/session/presence')
    async def presence(request: Request):
        user = authorize(request, mutation=True)
        body = await json_body(request, 'tab', 'project_id')
        await run_in_threadpool(monitor.presence, auth, user, body['tab'], body['project_id'])
        return {'ok': True}

    @app.get("/api/admin/users")
    def users(request: Request):
        authorize(request, "admin")
        return auth.users()

    @app.patch("/api/admin/users/{username}")
    async def change_access(username: str, request: Request):
        user = authorize(request, "admin", mutation=True)
        body = await json_body(request)
        if set(body) == {'username'}:
            await run_in_threadpool(auth.rename_user, username, body['username'], user['username'])
        elif set(body) == {'new_password'}:
            await run_in_threadpool(auth.change_password, username, body['new_password'], user['username'])
        elif set(body) == {'role', 'active'}:
            await run_in_threadpool(auth.set_access, username, body["role"], body["active"], user["username"])
        else:
            raise PlannerError('INPUT_INVALID', 'Укажите новое имя, новый пароль или права доступа')
        return {"ok": True}

    @app.delete('/api/admin/users/{username}')
    def delete_user(username: str, request: Request):
        user = authorize(request, 'admin', mutation=True)
        auth.delete_user(username, user['username'])
        return {'ok': True}

    @app.get("/api/admin/audit")
    def audit(request: Request):
        authorize(request, "admin")
        return auth.audit_events()

    @app.post("/api/admin/users")
    async def create_user(request: Request):
        user = authorize(request, "admin", mutation=True)
        body = await json_body(request)
        await run_in_threadpool(auth.create_user, body["username"], body["password"], body["role"], actor=user["username"])
        return {"ok": True}

    @app.post("/api/session/password")
    async def password(request: Request):
        user = authorize(request, mutation=True)
        body = await json_body(request)
        await run_in_threadpool(auth.change_password, user["user_id"], body["new_password"], actor=user["username"])
        return {"ok": True, "message": "Пароль изменён; войдите снова"}

    workbench = Path(__file__).resolve().parents[2] / 'web_assets'
    if (workbench / 'index.html').is_file():
        html = (workbench / 'index.html').read_text(encoding='utf-8')

        @app.get('/workbench/', include_in_schema=False)
        @app.get('/workbench/index.html', include_in_schema=False)
        def workbench_index(request: Request):
            # CodeMirror creates its style sheet at runtime. Authorize only this document.
            nonce = request.state.editor_style_nonce = secrets.token_urlsafe(24)
            tag = f'<meta name="aps-style-nonce" content="{nonce}">'
            return Response(html.replace('</head>', tag + '</head>', 1), media_type='text/html')

        app.mount('/workbench', StaticFiles(directory=workbench, html=True), name='workbench')
    @app.get("/")
    def index():
        return RedirectResponse('/workbench/', status_code=307)
    app.add_middleware(AllowedHostMiddleware, allowed_hosts=hosts)
    return app
