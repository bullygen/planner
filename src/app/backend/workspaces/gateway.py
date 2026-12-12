"""A separate-origin authenticated HTTP/WebSocket gateway for private code-server.

Only controller-published Unix sockets are reachable. Neither browser cookies
nor APS bearer credentials are forwarded to the untrusted workspace runtime.
"""

import asyncio
import logging
import json
import os
from contextlib import suppress
from urllib.parse import urlsplit

import httpx
import anyio
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.websockets import WebSocket, WebSocketDisconnect
from websockets.asyncio.client import unix_connect
from websockets.exceptions import ConnectionClosed

from aps_app.adapters.auth.auth import IDE_SESSION_AUDIENCE, IDE_TICKET_AUDIENCE
from aps_app.workspaces.runtime import origin
from planner.errors import PlannerError

IDE_MAX_MESSAGE_BYTES = 16 * 1024**2

HOP_HEADERS = {'connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization',
               'te', 'trailer', 'transfer-encoding', 'upgrade'}
REQUEST_DROP = HOP_HEADERS | {'cookie', 'authorization', 'host', 'content-length', 'forwarded',
    'x-forwarded-host', 'x-forwarded-proto', 'x-forwarded-for', 'x-csrf-token'}


def cookie_name(endpoint):
    return '__Host-aps_ide' if endpoint.origin.startswith('https://') else 'aps_ide'


class ProxyResponse(StreamingResponse):
    def __init__(self, *args, cleanup, **kwargs):
        super().__init__(*args, **kwargs)
        self.cleanup = cleanup

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self.cleanup()


class WorkspaceGateway:
    def __init__(self, workspaces, auth, registry):
        self.workspaces, self.auth, self.registry = workspaces, auth, registry
        self.workspaces.runtime_registry = registry
        self.connections = {}

    def _endpoint(self, request):
        hosts = request.headers.getlist('host')
        if len(hosts) != 1:
            raise PlannerError('HOST_FORBIDDEN', 'Нужен один hostname IDE')
        current = origin(('https' if request.url.scheme in {'https', 'wss'} else 'http') + '://' + hosts[0])
        workspace = (urlsplit(current).hostname or '').split('.')[0]
        endpoint = self.registry.resolve(workspace)
        if current != endpoint.origin:
            raise PlannerError('HOST_FORBIDDEN', 'Hostname не соответствует workspace')
        return endpoint

    def _access(self, endpoint, token):
        principal = self.auth.authenticate_token(token, audience=IDE_SESSION_AUDIENCE)
        if (principal['project_id'] != endpoint.project_id or principal['user_id'] != endpoint.user_id
                or principal['agent_id'] != self.auth._ide_identity(endpoint.workspace_id, endpoint.generation)):
            raise PlannerError('WORKSPACE_NOT_FOUND', 'Рабочая область не найдена или недоступна')
        current = self.registry.resolve(endpoint.workspace_id)
        if current != endpoint:
            # Lease renewal may extend expiry without changing the runtime.
            if (current.project_id, current.user_id, current.generation, current.origin, current.socket_path, current.folder, current.proof_identity) != (
                    endpoint.project_id, endpoint.user_id, endpoint.generation, endpoint.origin, endpoint.socket_path, endpoint.folder, endpoint.proof_identity):
                raise PlannerError('WORKSPACE_RUNTIME_CHANGED', 'Исполнитель рабочей области изменился')
        with self.workspaces.database.transaction() as connection:
            self.workspaces._access(connection, endpoint.project_id, principal['user_id'], endpoint.workspace_id, capability='edit')
        return principal

    async def open(self, project_id, workspace_id, principal, *, expected_generation=None):
        if 'session_hash' not in principal:
            raise PlannerError('AUTH_REQUIRED', 'Открытие IDE требует входа пользователя')
        await run_in_threadpool(self.workspaces.read, project_id, principal['user_id'], workspace_id)
        provisioner = self.registry.provisioner
        if provisioner:
            endpoint = await run_in_threadpool(provisioner.ensure, self.workspaces, project_id, principal['user_id'],
                                               workspace_id, expected_generation=expected_generation)
        else:
            endpoint = await run_in_threadpool(self.registry.resolve, workspace_id)
        if endpoint.project_id != project_id or endpoint.user_id != principal['user_id']:
            raise PlannerError('WORKSPACE_NOT_FOUND', 'Исполнитель не принадлежит этой рабочей области')
        if expected_generation is not None and expected_generation != endpoint.generation:
            raise PlannerError('WORKSPACE_RUNTIME_CHANGED', 'Открыто другое поколение IDE')
        loop = asyncio.get_running_loop()
        deadline = loop.time() + (15 if provisioner else 0)
        while True:
            try:
                with self.registry.socket(endpoint) as socket_path:
                    async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=socket_path), trust_env=False, timeout=5) as client:
                        response = await client.get('http://code-server/healthz', headers={'host': urlsplit(endpoint.origin).netloc})
                if response.status_code != 200:
                    raise PlannerError('WORKSPACE_RUNTIME_NOT_READY', 'IDE ещё не готова')
                break
            except (PlannerError, httpx.HTTPError) as error:
                if isinstance(error, PlannerError) and error.code not in {'1664_WORKSPACE_SOCKET_INVALID', '1662_WORKSPACE_RUNTIME_NOT_READY'}:
                    raise
                if isinstance(error, PlannerError) and error.code == '1664_WORKSPACE_SOCKET_INVALID' and os.path.lexists(endpoint.socket_path):
                    raise
                if loop.time() >= deadline:
                    if isinstance(error, PlannerError):
                        raise
                    raise PlannerError('WORKSPACE_UPSTREAM_UNAVAILABLE', 'IDE не ответила на проверку готовности') from None
                await asyncio.sleep(.15)
        def check_access():
            with self.workspaces.database.transaction() as connection:
                self.workspaces._access(connection, project_id, principal['user_id'], workspace_id, capability='edit')
        await run_in_threadpool(check_access)
        ticket = await run_in_threadpool(self.auth.issue_ide_ticket, principal, project_id=project_id,
            workspace_id=workspace_id, generation=endpoint.generation)
        if self.registry.bootstrap_root is not None:
            credential = await run_in_threadpool(self.auth.issue_workspace_token, principal,
                project_id=project_id, workspace_id=workspace_id)
            try:
                await run_in_threadpool(self.registry.bootstrap, endpoint, credential['token'])
            except BaseException:
                await run_in_threadpool(self.auth.revoke_token, principal['user_id'], credential['id'])
                await run_in_threadpool(self.auth.revoke_token, principal['user_id'], ticket['id'])
                raise
        return endpoint.public() | {'workspace_id': workspace_id, 'can_stop': bool(provisioner), 'ticket': ticket['token'],
                                   'ticket_expires': ticket['expires']}

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'lifespan':
            while True:
                message = await receive()
                if message['type'] == 'lifespan.startup':
                    await send({'type': 'lifespan.startup.complete'})
                elif message['type'] == 'lifespan.shutdown':
                    await send({'type': 'lifespan.shutdown.complete'}); return
        if scope['type'] == 'websocket':
            await self.websocket(WebSocket(scope, receive, send)); return
        request = Request(scope, receive)
        try:
            # Authenticate before looking up a private routing record. Invalid
            # credentials cannot distinguish existing and absent workspace IDs.
            bootstrap = request.url.path == '/_aps/bootstrap'
            ticket = None
            if bootstrap:
                if request.headers.get('origin') != self.registry.parent_origin:
                    raise PlannerError('ORIGIN_FORBIDDEN', 'Откройте IDE из APS')
                if request.method == 'OPTIONS':
                    await Response(status_code=204, headers=self._cors_headers() | {
                        'Access-Control-Allow-Methods': 'POST', 'Access-Control-Allow-Headers': 'Content-Type'})(scope, receive, send)
                    return
                if request.method != 'POST':
                    await Response(status_code=405)(scope, receive, send); return
                ticket = await self._ticket(request)
                principal = await run_in_threadpool(self.auth.authenticate_token, ticket, audience=IDE_TICKET_AUDIENCE)
            else:
                name = '__Host-aps_ide' if request.url.scheme == 'https' else 'aps_ide'
                principal = await run_in_threadpool(self.auth.authenticate_token, request.cookies.get(name), audience=IDE_SESSION_AUDIENCE)
            subject = (request.url.hostname or '').split('.')[0]
            if not principal['agent_id'] or not principal['agent_id'].startswith('ide:' + subject + ':'):
                raise PlannerError('WORKSPACE_NOT_FOUND', 'Рабочая область не найдена или недоступна')
            endpoint = await run_in_threadpool(self._endpoint, request)
            if bootstrap:
                response = await self.bootstrap(ticket, endpoint, request.cookies.get(cookie_name(endpoint)))
            else:
                await run_in_threadpool(self._access, endpoint, request.cookies.get(cookie_name(endpoint)))
                if request.url.path == '/_aps/session' and request.method == 'GET':
                    response = JSONResponse({'workspace_id': endpoint.workspace_id, 'generation': endpoint.generation},
                        headers=self._cors_headers() if request.headers.get('origin') == self.registry.parent_origin else {'Cache-Control': 'no-store'})
                elif request.method not in {'GET', 'HEAD'} and request.headers.get('origin') != endpoint.origin:
                    raise PlannerError('ORIGIN_FORBIDDEN', 'Недопустимый origin IDE')
                else:
                    response = await self.proxy(request, endpoint)
        except PlannerError as error:
            status = 401 if error.code in {'0104_AUTH_REQUIRED', '1506_TOKEN_AUDIENCE'} else 403
            headers = self._cors_headers() if request.url.path.startswith('/_aps/') and request.headers.get('origin') == self.registry.parent_origin else {'Cache-Control': 'no-store'}
            response = JSONResponse({'code': error.code}, status_code=status, headers=headers)
        except (httpx.HTTPError, OSError):
            response = JSONResponse({'code': '1668_WORKSPACE_UPSTREAM_UNAVAILABLE'}, status_code=503,
                headers={'Cache-Control': 'no-store'})
        # Streaming failures cannot be replaced with a second HTTP response.
        await response(scope, receive, send)

    def _cors_headers(self):
        return {'Access-Control-Allow-Origin': self.registry.parent_origin,
                'Access-Control-Allow-Credentials': 'true', 'Vary': 'Origin', 'Cache-Control': 'no-store'}

    async def _ticket(self, request):
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 2048:
                raise PlannerError('REQUEST_TOO_LARGE', 'Ticket слишком большой')
        try:
            body = json.loads(raw)
            if not isinstance(body, dict) or set(body) != {'ticket'} or not isinstance(body['ticket'], str) or not body['ticket'].isascii():
                raise ValueError()
        except (ValueError, UnicodeError):
            raise PlannerError('INPUT_INVALID', 'Нужен ticket IDE') from None
        return body['ticket']

    async def bootstrap(self, ticket, endpoint, existing_token):
        answer = await run_in_threadpool(self.auth.exchange_ide_ticket, ticket, project_id=endpoint.project_id,
            workspace_id=endpoint.workspace_id, generation=endpoint.generation, existing_token=existing_token)
        response = Response(status_code=204, headers=self._cors_headers())
        secure = endpoint.origin.startswith('https://')
        response.set_cookie(cookie_name(endpoint), answer['token'], httponly=True,
            secure=secure, samesite='none' if secure else 'strict', max_age=600, path='/')
        if secure:
            # Python 3.12's Morsel does not yet expose the CHIPS attribute.
            response.headers['set-cookie'] += '; Partitioned'
        return response

    def _response_headers(self, upstream, endpoint):
        connection_fields = {part.strip().lower() for part in upstream.headers.get('connection', '').split(',')}
        headers = {key: value for key, value in upstream.headers.items() if key.lower() not in
            HOP_HEADERS | connection_fields | {'set-cookie', 'x-frame-options', 'access-control-allow-origin', 'access-control-allow-credentials'}}
        location = headers.get('location')
        if location:
            parsed = urlsplit(location)
            if parsed.netloc:
                if parsed.netloc not in {'code-server', urlsplit(endpoint.origin).netloc}:
                    raise PlannerError('WORKSPACE_REDIRECT_FORBIDDEN', 'IDE пытается перенаправить на другой сервис')
                headers['location'] = endpoint.origin + (parsed.path or '/') + ('?' + parsed.query if parsed.query else '')
        directives = [part.strip() for part in headers.get('content-security-policy', '').split(';')
                      if part.strip() and not part.strip().lower().startswith('frame-ancestors')]
        headers['content-security-policy'] = '; '.join([*directives, "frame-ancestors 'self' " + self.registry.parent_origin])
        headers.update({'cache-control': 'no-store', 'referrer-policy': 'no-referrer', 'x-content-type-options': 'nosniff'})
        return headers

    async def proxy(self, request, endpoint):
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 4 * 1024**2:
                raise PlannerError('REQUEST_TOO_LARGE', 'Запрос IDE превышает 4 MiB')
        connection_fields = {part.strip().lower() for part in request.headers.get('connection', '').split(',')}
        headers = {key: value for key, value in request.headers.items() if key.lower() not in REQUEST_DROP | connection_fields}
        headers.update({'host': urlsplit(endpoint.origin).netloc, 'x-forwarded-proto': urlsplit(endpoint.origin).scheme})
        raw_path = request.scope.get('raw_path', request.url.path.encode())
        query = request.scope.get('query_string', b'')
        url = httpx.URL(scheme='http', host='code-server', raw_path=raw_path + (b'?' + query if query else b''))
        pin = self.registry.socket(endpoint)
        socket_path = pin.__enter__()
        client = httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=socket_path), trust_env=False,
                                  follow_redirects=False, timeout=httpx.Timeout(30, connect=5))
        response = None
        try:
            response = await client.send(client.build_request(request.method, url, headers=headers, content=bytes(body)), stream=True)
            output_headers = self._response_headers(response, endpoint)
        except BaseException:
            if response is not None: await response.aclose()
            await client.aclose(); pin.__exit__(None, None, None)
            raise
        closed = False
        async def cleanup():
            nonlocal closed
            if not closed:
                closed = True
                with anyio.CancelScope(shield=True):
                    try:
                        await response.aclose(); await client.aclose()
                    finally:
                        pin.__exit__(None, None, None)
        return ProxyResponse(response.aiter_raw(), status_code=response.status_code, headers=output_headers, cleanup=cleanup)

    async def websocket(self, client):
        tasks = []
        endpoint = None
        counted = False
        try:
            endpoint = await run_in_threadpool(self._endpoint, client)
            if client.headers.get('origin') != endpoint.origin:
                raise PlannerError('ORIGIN_FORBIDDEN', 'Недопустимый origin WebSocket')
            token = client.cookies.get(cookie_name(endpoint))
            await run_in_threadpool(self._access, endpoint, token)
            if self.connections.get(endpoint.workspace_id, 0) >= 8:
                raise PlannerError('WORKSPACE_CONNECTION_LIMIT', 'Слишком много соединений IDE')
            self.connections[endpoint.workspace_id] = self.connections.get(endpoint.workspace_id, 0) + 1; counted = True
            path = client.scope.get('raw_path', client.url.path.encode()).decode('ascii')
            query = client.scope.get('query_string', b'').decode('ascii')
            uri = 'ws://' + urlsplit(endpoint.origin).netloc + path + ('?' + query if query else '')
            with self.registry.socket(endpoint) as socket_path:
                async with unix_connect(socket_path, uri=uri, origin=endpoint.origin,
                    subprotocols=client.scope.get('subprotocols') or None, compression=None,
                    additional_headers={'X-Forwarded-Proto': urlsplit(endpoint.origin).scheme},
                    open_timeout=5, close_timeout=2, max_size=IDE_MAX_MESSAGE_BYTES, max_queue=4, proxy=None) as upstream:
                    await client.accept(subprotocol=upstream.subprotocol)
                    async def outward():
                        while True:
                            message = await client.receive()
                            if message['type'] == 'websocket.disconnect': return
                            await run_in_threadpool(self._access, endpoint, token)
                            value = message.get('bytes') if message.get('bytes') is not None else message.get('text', '')
                            size = len(value.encode('utf8')) if isinstance(value, str) else len(value)
                            if size > IDE_MAX_MESSAGE_BYTES:
                                logging.getLogger(__name__).info('IDE WebSocket message rejected: size=%s; type=%s', size, type(value).__name__)
                                raise PlannerError('REQUEST_TOO_LARGE', 'WebSocket сообщение слишком большое')
                            await upstream.send(value)
                    async def inward():
                        async for message in upstream:
                            if isinstance(message, str): await client.send_text(message)
                            else: await client.send_bytes(message)
                    async def watch_access():
                        while True:
                            await asyncio.sleep(2)
                            await run_in_threadpool(self._access, endpoint, token)
                    tasks = [asyncio.create_task(outward()), asyncio.create_task(inward()), asyncio.create_task(watch_access())]
                    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in done: task.result()
        except (PlannerError, OSError, ValueError, ConnectionClosed, WebSocketDisconnect) as error:
            # Log only codes/types: upstream messages and URLs may contain
            # editor connection secrets or user document contents.
            code = error.code if isinstance(error, PlannerError) else type(error).__name__
            received = getattr(getattr(error, 'rcvd', None), 'code', None)
            logging.getLogger(__name__).info('IDE WebSocket closed: %s; upstream_code=%s', code, received)
        finally:
            for task in tasks: task.cancel()
            if tasks: await asyncio.gather(*tasks, return_exceptions=True)
            if counted:
                self.connections[endpoint.workspace_id] -= 1
                if not self.connections[endpoint.workspace_id]: del self.connections[endpoint.workspace_id]
            with suppress(RuntimeError, WebSocketDisconnect): await client.close(code=1008)


def create_gateway_app():
    """ASGI factory for a separate listener behind the workspace TLS origin."""
    from aps_app.adapters.web.hosts import server_hosts
    from aps_app.adapters.auth.auth import server_auth
    from aps_app.projects.service import ProjectService
    from aps_app.workspaces.runtime import WorkspaceRuntimeRegistry
    from aps_app.workspaces.service import Workspaces
    from planner.storage.layout import default_root
    from planner.storage.local_project_store import ProjectStore

    server_hosts()
    config = os.environ.get('APS_WORKSPACE_GATEWAY_CONFIG')
    if not config:
        raise RuntimeError('Set APS_WORKSPACE_GATEWAY_CONFIG for the IDE listener')
    registry = WorkspaceRuntimeRegistry.from_file(config)
    root = default_root()
    auth = server_auth(root)
    projects = ProjectService(auth.database, ProjectStore(root), plugins=())
    return WorkspaceGateway(Workspaces(projects), auth, registry)
