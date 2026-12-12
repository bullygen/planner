"""Проверка конкретных HTTP Host, включая IPv6; независима от сценария прибора."""

import ipaddress
import os
import re
from urllib.parse import urlsplit

from starlette.datastructures import Headers, URL
from starlette.responses import JSONResponse, RedirectResponse

from planner.errors import PlannerError


def host_name(value):
    """Привести серверное имя к единому виду без DNS/сетевых запросов.

    Конфигурация содержит конкретные ASCII имена и IP без порта, wildcard и
    zone ID. IPv6 допускается со скобками или без них; в HTTP скобки обязательны.
    Launcher использует этот же формат, оставаясь отдельным stdlib-скриптом.
    """
    if not isinstance(value, str) or not value or '%' in value:
        raise ValueError('allowed_hosts: нужны конкретные имена/IP')
    if ':' in value:
        address = value[1:-1] if value.startswith('[') and value.endswith(']') else value
        return f'[{ipaddress.IPv6Address(address)}]'
    if len(value) > 253 or not re.fullmatch(r'[A-Za-z0-9_](?:[A-Za-z0-9_.-]*[A-Za-z0-9_.])?', value):
        raise ValueError('allowed_hosts: нужно ASCII имя/IP без порта и wildcard')
    normalized = value.lower().removesuffix('.')
    if any(not part or len(part) > 63 or part.startswith('-') or part.endswith('-')
           for part in normalized.split('.')):
        raise ValueError('allowed_hosts: некорректное имя')
    return normalized


def allowed_host_names(values):
    """Пустой/неверный список — ошибка настройки, а не разрешение всех hosts."""
    if not isinstance(values, (list, tuple)) or not values:
        raise ValueError('allowed_hosts должен быть непустым списком имён/IP')
    return frozenset(host_name(value) for value in values)


def server_hosts(allowed_hosts=None, authentication_mode=None):
    """Validate server settings before either HTTP listener accepts traffic."""
    hosts = (os.environ.get("MISSION_PLANNER_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]").split(",")
             if allowed_hosts is None else allowed_hosts)
    allowed_host_names(hosts)
    mode = authentication_mode if authentication_mode is not None else os.environ.get('MISSION_PLANNER_AUTH_MODE', 'password')
    # Older installs may still supply 'none'. Every profile now uses accounts.
    if mode not in ('password', 'none'):
        raise PlannerError('AUTH_MODE_INVALID', 'Для доступа требуется режим password')
    return hosts


def request_host(value):
    """Отделить необязательный порт, не разрезая IPv6 по первому двоеточию."""
    match = re.fullmatch(r'(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9_.-]+)(?::([0-9]{1,5}))?', value)
    if not match or match[2] is not None and not 1 <= int(match[2]) <= 65535:
        raise ValueError('Неверный HTTP Host')
    return host_name(match[1])


class AllowedHostMiddleware:
    """Сравнить Host до разбора URL транспортной политикой и выполнения маршрута.

    В закреплённом Starlette 0.48 TrustedHostMiddleware делит Host по первому
    двоеточию и отклоняет IPv6. Здесь проверяется ровно один конкретный Host;
    X-Forwarded-Host не участвует. Заголовки приложения остаются неизменными.
    """

    def __init__(self, app, allowed_hosts):
        self.app = app
        self.allowed_hosts = allowed_host_names(allowed_hosts)

    async def __call__(self, scope, receive, send):
        if scope['type'] in ('http', 'websocket'):
            values = [value.decode('latin1') for key, value in scope.get('headers', ()) if key.lower() == b'host']
            try:
                valid = len(values) == 1 and request_host(values[0]) in self.allowed_hosts
            except ValueError:
                valid = False
            if not valid:
                if scope['type'] == 'websocket':
                    await send({'type': 'websocket.close', 'code': 1008})
                else:
                    response = JSONResponse({'code': '0487_HOST_FORBIDDEN', 'message': 'Недопустимый HTTP Host'},
                                            status_code=400, headers={'Cache-Control': 'no-store'})
                    await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


class DockerWorkspaceOrigins:
    """Route only the configured Docker editor origins to the workspace gateway."""

    def __init__(self, app, gateway):
        self.app, self.gateway = app, gateway
        registry = gateway.registry
        self.parent = registry.parent_origin
        self.workspace_origin = re.compile(re.escape(registry.origin_template).replace(
            re.escape('{workspace_id}'), r'[a-f0-9]{32}'))
        parent = urlsplit(self.parent)
        port = f':{parent.port}' if parent.port else ''
        self.local_aliases = {f'{parent.scheme}://{host}{port}' for host in ('127.0.0.1', 'localhost', '[::1]')}

    async def __call__(self, scope, receive, send):
        if scope['type'] in ('http', 'websocket'):
            hosts = Headers(scope=scope).getlist('host')
            if len(hosts) == 1:
                scheme = {'ws': 'http', 'wss': 'https'}.get(scope['scheme'], scope['scheme'])
                current = scheme + '://' + hosts[0].lower()
                if self.workspace_origin.fullmatch(current):
                    await self.gateway(scope, receive, send)
                    return
                if (current in self.local_aliases and scope.get('method') in ('GET', 'HEAD')
                        and scope['path'] in ('/', '/workbench', '/workbench/', '/workbench/index.html')):
                    target = URL(self.parent + '/workbench/').replace(query=URL(scope=scope).query)
                    await RedirectResponse(target, headers={'Cache-Control': 'no-store'})(scope, receive, send)
                    return
        await self.app(scope, receive, send)
