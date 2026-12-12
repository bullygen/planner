"""Project-scoped LAN provider discovery, with no user-supplied connection URLs."""

import asyncio
from datetime import datetime, timezone
import os

from fastapi import Request
from starlette.concurrency import run_in_threadpool

from aps_app.adapters.agents.chats import Chats
from aps_app.adapters.agents.cloud import cloud_profiles
from aps_app.adapters.agents.tools import TOOLS
from aps_app.adapters.agents.conversation import run_turn
from aps_app.adapters.agents.ollama import load_profiles
from aps_app.adapters.agents.probe import check_tools
from planner.errors import PlannerError


def install(app, projects, authorize, json_body):
    profiles = load_profiles(os.environ.get('APS_OLLAMA_PROFILES'))
    clouds = cloud_profiles(os.environ.get('APS_CLOUD_MODELS'))
    if clouds.keys() & profiles.keys():
        raise PlannerError('AGENT_CLOUD_PROFILE_INVALID', 'У профилей Ollama и облака должны быть разные ID')
    prefix = '/api/v1/projects/{project_id}/agents/ollama'

    def access(project, request, mutation=False):
        who = authorize(request, mutation=mutation, capability='read')
        with projects.database.transaction() as connection:
            projects._access(connection, project, who['user_id'])
        return who

    def configured(identity):
        if identity not in profiles:
            raise PlannerError('OLLAMA_PROFILE_NOT_FOUND', 'Профиль Ollama не настроен на этом сервере')
        return profiles[identity]

    @app.get(prefix)
    def registry(project_id: str, request: Request):
        access(project_id, request)
        return {'profiles': [profile.public() for profile in profiles.values()]}

    @app.get(prefix + '/{profile_id}/models')
    async def inventory(project_id: str, profile_id: str, request: Request):
        await run_in_threadpool(access, project_id, request)
        try:
            async with asyncio.timeout(10), configured(profile_id).client() as client:
                return await client.inventory()
        except TimeoutError:
            raise PlannerError('OLLAMA_TIMEOUT', 'Истекло время чтения списка моделей') from None

    active = set()

    @app.post(prefix + '/{profile_id}/check')
    async def check(project_id: str, profile_id: str, request: Request):
        actor = await run_in_threadpool(access, project_id, request, True)
        if 'auth_epoch' not in actor or 'credential_id' in actor:
            raise PlannerError('AUTH_REQUIRED', 'Для проверки модели нужен личный сеанс APS')
        body = await json_body(request)
        if (set(body) != {'model', 'digest'} or not isinstance(body['model'], str) or not 1 <= len(body['model']) <= 256
                or body['digest'] is not None and (not isinstance(body['digest'], str) or len(body['digest']) > 160)):
            raise PlannerError('OLLAMA_MODEL_INVALID', 'Выберите имя и digest модели из списка')
        key = (project_id, actor['user_id'])
        if key in active:
            raise PlannerError('OLLAMA_PROBE_ACTIVE', 'Проверка для этого пользователя и проекта уже выполняется')
        active.add(key)
        try:
            async with asyncio.timeout(45), configured(profile_id).client() as client:
                model = await client.model(body['model'], body['digest'])
                report = await check_tools(client, model, app, project_id, actor, str(request.base_url))
                return report | {'format_id': 'aps-ollama-tool-check-1.0', 'profile': client.profile.public(),
                                 'checked_at': datetime.now(timezone.utc).isoformat(), 'offline_test': 'not_measured'}
        except TimeoutError:
            raise PlannerError('OLLAMA_TIMEOUT', 'Истекло время проверки модели') from None
        finally:
            active.discard(key)


    chats = Chats(projects)
    session_path = '/api/v1/projects/{project_id}/agents/chats'

    def named(project, request, mutation=False):
        actor = access(project, request, mutation)
        if 'auth_epoch' not in actor or 'credential_id' in actor:
            raise PlannerError('AUTH_REQUIRED', 'Диалог принадлежит личному сеансу APS')
        return actor

    def cloud_connection(identity, request):
        if identity not in clouds or request.headers.get('x-aps-provider-id') != identity:
            raise PlannerError('AGENT_PROVIDER_KEY_REQUIRED', 'Подключите ключ выбранного профиля')
        if request.url.scheme != 'https' and request.url.hostname not in {'127.0.0.1', 'localhost', '::1'}:
            raise PlannerError('AGENT_PROVIDER_TLS_REQUIRED', 'Передача личного ключа требует HTTPS')
        return clouds[identity].authenticated(request.headers.get('x-aps-provider-key'))

    cloud_path = '/api/v1/projects/{project_id}/agents/cloud'

    @app.get(cloud_path)
    def cloud_registry(project_id: str, request: Request):
        named(project_id, request)
        return {'profiles': [profile.public() for profile in clouds.values()]}

    @app.post(cloud_path + '/{profile_id}/models')
    async def cloud_inventory(project_id: str, profile_id: str, request: Request):
        await run_in_threadpool(named, project_id, request, True)
        if await json_body(request):
            raise PlannerError('AGENT_SETTINGS_INVALID', 'Модели выбираются из профиля установки')
        try:
            async with asyncio.timeout(12), cloud_connection(profile_id, request).client() as provider:
                return await provider.inventory()
        except TimeoutError:
            raise PlannerError('AGENT_PROVIDER_TIMEOUT', 'Истекло время чтения моделей провайдера') from None

    @app.get(session_path)
    def list_chats(project_id: str, request: Request, branch_id: str):
        actor = named(project_id, request)
        return {'chats': chats.list(project_id, actor['user_id'], branch_id),
                'tool_scopes': {scope: sorted(names) for scope, names in TOOLS.items()}}

    @app.post(session_path)
    async def create_chat(project_id: str, request: Request):
        actor = await run_in_threadpool(named, project_id, request, True)
        body = await json_body(request)
        required = {'profile', 'model', 'digest', 'scopes', 'branch_id'}
        if not required <= body.keys() <= required | {'tool_names'} or any(
                not isinstance(body[k], str) for k in ('profile', 'model', 'branch_id')):
            raise PlannerError('AGENT_SETTINGS_INVALID', 'Нужны профиль, модель, digest, ветвь и права')
        key = request.headers.get('idempotency-key')
        identity, fingerprint = chats.creation(project_id, actor['user_id'], body['branch_id'], body['profile'],
            body['model'], body['digest'], body['scopes'], key, body.get('tool_names'))
        existing = await run_in_threadpool(chats.existing, project_id, actor['user_id'], identity, fingerprint)
        if existing is not None:
            return existing
        profile = (cloud_connection(body['profile'], request) if body['profile'] in clouds
                   else configured(body['profile']))
        try:
            async with asyncio.timeout(10), profile.client() as provider:
                model = await provider.model(body['model'], body['digest'])
        except TimeoutError:
            raise PlannerError('OLLAMA_TIMEOUT', 'Истекло время проверки модели') from None
        return await run_in_threadpool(chats.create, project_id, actor['user_id'], body['branch_id'],
            profile, model, body['scopes'], key, body.get('tool_names'))

    @app.get(session_path + '/{chat_id}')
    def read_chat(project_id: str, chat_id: str, request: Request):
        actor = named(project_id, request)
        return chats.read(project_id, actor['user_id'], chat_id)

    @app.post(session_path + '/{chat_id}/turns')
    async def ask(project_id: str, chat_id: str, request: Request):
        actor = await run_in_threadpool(named, project_id, request, True)
        body = await json_body(request, 'version', 'prompt', 'context',
            message='Нужны версия, вопрос и видимый контекст', code='0034_AGENT_TURN_INVALID')
        key = request.headers.get('idempotency-key')
        current = await run_in_threadpool(chats.read, project_id, actor['user_id'], chat_id)
        identity = current['settings']['profile']['id']
        profile = profiles.get(identity)
        if current['settings']['profile'].get('personal_key') and not any(turn['request_key']==key for turn in current['turns']):
            profile = cloud_connection(identity, request)
        chat, started = await run_in_threadpool(chats.begin, project_id, actor['user_id'], chat_id,
            key=key, **body)
        if not started:
            return chat
        return await run_turn(chats, app, actor, project_id, chat, profile, str(request.base_url))

    @app.post(session_path + '/{chat_id}/turns/{turn_id}/cancel')
    async def cancel(project_id: str, chat_id: str, turn_id: str, request: Request):
        actor = await run_in_threadpool(named, project_id, request, True)
        if await json_body(request):
            raise PlannerError('AGENT_TURN_INVALID', 'Отмена относится к одному принятому вопросу')
        chat = await run_in_threadpool(chats.cancel, project_id, actor['user_id'], chat_id, turn_id)
        turn = next(t for t in chat['turns'] if t['id'] == turn_id)
        if turn['status'] == 'CANCELLED' and turn.get('credential_id'):
            await run_in_threadpool(app.state.auth.revoke_token, actor['user_id'], turn['credential_id'])
        return chat


    @app.post(session_path + '/{chat_id}/close')
    async def close_chat(project_id: str, chat_id: str, request: Request):
        actor = await run_in_threadpool(named, project_id, request, True)
        if await json_body(request):
            raise PlannerError('AGENT_SETTINGS_INVALID', 'Закрывается выбранный диалог')
        chat = await run_in_threadpool(chats.close, project_id, actor['user_id'], chat_id)
        if chat['turns']:
            last = chat['turns'][-1]
            if last['status'] == 'CANCELLED' and last.get('credential_id'):
                await run_in_threadpool(app.state.auth.revoke_token, actor['user_id'], last['credential_id'])
        return chat
