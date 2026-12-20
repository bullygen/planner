"""Static confidential OAuth client for a shared WebUI. No provider or model credentials."""

import base64
import hashlib
import json
import os
import re
import secrets
from urllib.parse import parse_qsl, urlencode, urlsplit

from aps_app.db.schema import mcp_requests as requests
from fastapi import Request
from sqlalchemy import delete, insert, select
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, RedirectResponse

from planner.errors import PlannerError, error_code

from .auth import TOKEN_SCOPES


def install(app, authorize, json_body):
    auth = app.state.auth
    issuer = os.getenv('APS_PUBLIC_URL', '').rstrip('/')
    redirect = os.getenv('APS_OAUTH_CALLBACK', '')
    name = os.getenv('APS_OAUTH_CLIENT_ID', 'aps')
    secret = os.getenv('APS_OAUTH_CLIENT_SECRET', '')
    resource = issuer + '/mcp/'
    enabled = bool(redirect and name and secret and issuer)
    for url in (issuer, redirect):
        parsed = urlsplit(url)
        if url and (not parsed.hostname or parsed.scheme != 'https' or parsed.username is not None
                    or parsed.query or parsed.fragment or re.search(r'[\s\\"]', url)):
            raise PlannerError('HOST_CONFIGURATION_INVALID', 'Укажите точные публичные адреса HTTPS без параметров')
    if enabled and (len(secret) < 32 or not re.fullmatch(r'[\w.-]{1,128}', name, re.ASCII)):
        raise PlannerError('TOKEN_POLICY_INVALID', 'Задайте ID OAuth и секрет клиента длиной от 32 символов')
    app.state.public_url = issuer
    app.state.challenge = f'Bearer resource_metadata="{issuer}/.well-known/oauth-protected-resource/mcp/", scope="read"' if enabled else 'Bearer'

    @app.get('/api/v1/mcp/settings')
    def settings(request: Request):
        authorize(request)
        return {'url': resource if issuer else str(request.url_for('aps_mcp', path='/')),
                'oauth': {'client_id': name, 'redirect_uri': redirect} if enabled else None}

    if not enabled:
        return

    @app.get('/.well-known/oauth-protected-resource')
    @app.get('/.well-known/oauth-protected-resource/mcp/')
    @app.get('/.well-known/oauth-protected-resource/mcp')
    def protected_resource():
        return dict(resource=resource, authorization_servers=[issuer], scopes_supported=sorted(TOKEN_SCOPES),
                    bearer_methods_supported=['header'])

    @app.get('/.well-known/oauth-authorization-server')
    def metadata():
        return dict(issuer=issuer, authorization_endpoint=issuer + '/oauth/authorize', token_endpoint=issuer + '/oauth/token',
                    grant_types_supported=['authorization_code'], response_types_supported=['code'],
                    code_challenge_methods_supported=['S256'], scopes_supported=sorted(TOKEN_SCOPES),
                    token_endpoint_auth_methods_supported=['client_secret_post', 'client_secret_basic'])

    def exchange(kind, *, data=None, key=None, consume=False):
        now = auth.clock()
        with auth.database.transaction(write=True) as db:
            db.execute(delete(requests).where(requests.c.request_hash.in_(['consent', 'grant']), requests.c.expires < now))
            if data is not None:
                ticket = secrets.token_urlsafe(32)
                db.execute(insert(requests).values(id=auth.token_hash(ticket), request_hash=kind,
                    expires=data['expires'], response=json.dumps(data)))
                return ticket
            where = (requests.c.id == auth.token_hash(key)) & (requests.c.request_hash == kind)
            row = db.execute(select(requests.c.response).where(where).with_for_update()).scalar_one_or_none()
            if row is None:
                raise PlannerError('AUTH_REQUIRED', 'Запрос авторизации недействителен. Подключитесь заново.')
            if consume:
                db.execute(delete(requests).where(where))
            return json.loads(row)

    def failure(reason='invalid_request', status=400):
        return JSONResponse({'error': reason, 'code': error_code('AUTH_REQUIRED' if reason in (
            'invalid_client', 'invalid_grant') else 'TOKEN_POLICY_INVALID')}, status_code=status)

    @app.get('/oauth/authorize')
    def start(request: Request):
        p = request.query_params
        scopes = p['scope'].split() if 'scope' in p else TOKEN_SCOPES
        if (len(p) != len(p.multi_items()) or p.get('client_id') != name or p.get('redirect_uri') != redirect
                or p.get('response_type') != 'code' or p.get('resource', resource) != resource
                or p.get('code_challenge_method') != 'S256' or not re.fullmatch(r'[\w-]{43}', p.get('code_challenge', ''), re.ASCII)
                or not set(scopes) <= TOKEN_SCOPES or not 1 <= len(p.get('state', '')) <= 1024):
            return failure()
        key = exchange('consent', data=dict(expires=auth.clock() + 300, state=p['state'], challenge=p['code_challenge'],
            scopes=sorted(set(scopes) | {'read'}), client_id=name, redirect_uri=redirect, resource=resource))
        return RedirectResponse(issuer + '/workbench/#oauth=' + key, status_code=303)

    @app.get('/api/v1/oauth/requests/{key}')
    def prompt(key: str, request: Request):
        authorize(request)
        ticket = exchange('consent', key=key)
        return dict(client_name=name, redirect_uri=ticket['redirect_uri'], scopes=ticket['scopes'], expires=ticket['expires'])

    @app.post('/api/v1/oauth/requests/{key}')
    async def consent(key: str, request: Request):
        who = authorize(request, mutation=True)
        body = await json_body(request, 'allow', optional=('project_id', 'scopes'))
        ticket = await run_in_threadpool(exchange, 'consent', key=key, consume=True)
        scopes = body.get('scopes', ['read'])
        if (type(body['allow']) is not bool or not isinstance(scopes, list) or 'read' not in scopes
                or any(s not in ticket['scopes'] for s in scopes) or ticket['redirect_uri'] != redirect):
            raise PlannerError('TOKEN_POLICY_INVALID', 'Подтвердите доступ в рамках запрошенных прав')
        params = dict(state=ticket.pop('state'), iss=issuer)
        if body['allow']:
            ticket.update(expires=auth.clock() + 60, principal={k: who[k] for k in ('session_hash', 'auth_epoch', 'user_id')},
                          scopes=scopes, project_id=body.get('project_id', ''))
            params['code'] = await run_in_threadpool(exchange, 'grant', data=ticket)
        else:
            params['error'] = 'access_denied'
        return {'redirect_uri': redirect + '?' + urlencode(params)}

    @app.post('/oauth/token')
    async def token(request: Request):
        if request.headers.get('content-type', '').split(';')[0] != 'application/x-www-form-urlencoded':
            return failure()
        raw = bytearray()
        async for part in request.stream():
            if len(raw) + len(part) > 16384:
                return failure()
            raw.extend(part)
        try:
            pairs = parse_qsl(raw.decode(), strict_parsing=True, max_num_fields=16)
            p = dict(pairs)
            if len(pairs) != len(p) or p.get('grant_type') != 'authorization_code' or p.get('resource', resource) != resource:
                return failure()
            client, password = p.get('client_id', ''), p.get('client_secret', '')
            if header := request.headers.get('authorization'):
                if password or header[:6].lower() != 'basic ' or len(request.headers.getlist('authorization')) != 1:
                    return failure('invalid_client', 401)
                client, password = base64.b64decode(header[6:], validate=True).decode().split(':', 1)
            if client != name or not secrets.compare_digest(password.encode(), secret.encode()):
                return failure('invalid_client', 401)
            if (p.get('redirect_uri', redirect) != redirect or not re.fullmatch(r'[A-Za-z0-9._~-]{43,128}', p.get('code_verifier', ''))):
                return failure('invalid_grant')
            record = await run_in_threadpool(exchange, 'grant', key=p['code'], consume=True)
            challenge = base64.urlsafe_b64encode(hashlib.sha256(p['code_verifier'].encode()).digest()).decode().rstrip('=')
            if (record['redirect_uri'] != redirect or record['resource'] != resource or record['client_id'] != name
                    or not secrets.compare_digest(challenge, record['challenge'])):
                return failure('invalid_grant')
            issued = await run_in_threadpool(auth.issue_mcp, record['principal'], project_id=record['project_id'],
                scopes=record['scopes'], agent_id='open-webui', name='Open WebUI', ttl_seconds=3600, oauth=True)
        except (ValueError, KeyError):
            return failure('invalid_grant')
        return dict(access_token=issued['token'], token_type='Bearer', expires_in=3600, scope=' '.join(issued['scopes']))
