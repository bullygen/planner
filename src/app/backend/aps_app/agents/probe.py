"""Ollama compatibility probe using a real project-scoped MCP read and a second model reply."""

import json
import time

import httpx2
from mcp.client import ClientSession
from mcp.client.streamable_http import streamable_http_client
from starlette.concurrency import run_in_threadpool

from planner.errors import PlannerError

DOCUMENT = 'docs/planner/TUTORIALS.md'


async def check_tools(provider, model, app, project, actor, api_origin):
    identity = model['name']
    report = {'model': model, 'calls': [], 'num_ctx': 4096, 'num_predict': 256}
    if model['capabilities'] is not None and 'tools' not in model['capabilities']:
        return report | {'status': 'CONSULTANT_ONLY', 'reason': 'model_does_not_advertise_tools'}

    credential = await run_in_threadpool(app.state.auth.issue_token, actor, project_id=project, scopes=['read'],
        audience='aps-mcp-v1', agent_id='ollama-probe', ttl_seconds=60)
    try:
        # Use the app's real MCP ASGI route. The provider receives only a tool schema
        # and public document metadata, never this credential or a backend URL.
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app),
                headers={'Authorization': 'Bearer ' + credential['token']}, timeout=10) as http:
            async with streamable_http_client(api_origin.rstrip('/') + '/mcp/', http_client=http) as streams:
                async with ClientSession(*streams) as session:
                    await session.initialize()
                    catalogue = await session.list_tools()
                    tool = next(item for item in catalogue.tools if item.name == 'read_document')
                    schema = tool.model_dump(mode='json', by_alias=True)['inputSchema']
                    tools = [{'type': 'function', 'function': {'name': tool.name, 'description': tool.description, 'parameters': schema}}]
                    question = f'Use read_document for {DOCUMENT}, source reference, offset 0, limit 1. Then give the SHA-256 returned by that tool.'
                    messages = [{'role': 'user', 'content': question}]
                    started = time.monotonic()
                    message, usage = await provider.chat(identity, messages, tools)
                    report['calls'].append(usage | {'elapsed_s': time.monotonic() - started})
                    calls = message.get('tool_calls')
                    if not calls:
                        return report | {'status': 'CONSULTANT_ONLY', 'reason': 'no_tool_call_observed'}
                    if not isinstance(calls, list) or len(calls) != 1 or not isinstance(calls[0], dict):
                        raise PlannerError('OLLAMA_TOOL_INVALID', 'Ожидался один структурированный вызов')
                    function = calls[0].get('function')
                    if not isinstance(function, dict) or function.get('name') != tool.name:
                        raise PlannerError('OLLAMA_TOOL_INVALID', 'Модель выбрала неподходящий инструмент')
                    args = function.get('arguments')
                    if (not isinstance(args, dict) or set(args) - schema['properties'].keys()
                            or args.get('identifier') != DOCUMENT or args.get('source', 'reference') != 'reference'):
                        raise PlannerError('OLLAMA_TOOL_INVALID', 'Модель не запросила заданный публичный документ',
                                           calls=report['calls'])
                    # Forward the advertised schema unchanged, including optional revision=None.
                    # MCP validates offsets, limits and revisions; only the document metadata goes to the model.
                    answer = (await session.call_tool(tool.name, args)).model_dump(mode='json', by_alias=True)
                    if answer.get('isError'):
                        raise PlannerError('OLLAMA_TOOL_INVALID', 'MCP отклонил запрос модели к документу',
                                           calls=report['calls'])
                    metadata = answer['structuredContent']
                    report['tool'] = {key: metadata[key] for key in ('id', 'snapshot', 'sha256')}
                    messages.append({'role': 'assistant', 'content': message.get('content', ''),
                                     'tool_calls': [{'function': {'name': tool.name, 'arguments': args}}]})
                    messages.append({'role': 'tool', 'tool_name': tool.name, 'content': json.dumps(report['tool'])})
                    started = time.monotonic()
                    final, usage = await provider.chat(identity, messages)
                    report['calls'].append(usage | {'elapsed_s': time.monotonic() - started})
                    if final.get('tool_calls') or metadata['sha256'] not in final.get('content', '').lower():
                        raise PlannerError('OLLAMA_TOOL_RESULT_UNUSED', 'Ответ модели не вернул прочитанный SHA-256',
                                           calls=report['calls'], document=report['tool'])
                    # Revalidate the grant before releasing the completed report.
                    await run_in_threadpool(app.state.auth.authenticate_token, credential['token'], audience='aps-mcp-v1')
    except ExceptionGroup as group:
        # The SDK's task groups propagate failures from inside an MCP connection.
        error = group.subgroup(PlannerError)
        if error:
            while isinstance(error, BaseExceptionGroup):
                error = error.exceptions[0]
            raise error from None
        raise PlannerError('OLLAMA_TOOL_FAILED', 'Не удалось выполнить запрос через MCP') from None
    finally:
        await run_in_threadpool(app.state.auth.revoke_token, actor['user_id'], credential['id'])
    current = await provider.model(identity, model['digest'])
    if current != model:
        raise PlannerError('OLLAMA_MODEL_CHANGED', 'Описание модели изменилось во время проверки')
    return report | {'status': 'VERIFIED_TOOL_ROUNDTRIP', 'answer': final['content']}
