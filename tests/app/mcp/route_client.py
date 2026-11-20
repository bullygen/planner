"""Operator-driven MCP client for a bounded local fixture, not a scripted agent.

Requests arrive on stdin as a JSON list chosen by the connected operator/model.
Each invocation reopens the same project and keeps a credential-free transcript.
Use an installed app/planner consumer through scripts/local_check.py.
"""

import argparse
import asyncio
import json
import logging
import os
from pathlib import Path
import secrets
import socket
import time

import httpx2
import uvicorn
from aps_app.adapters.web.api import create_app
from fastapi.testclient import TestClient
from mcp.client import ClientSession
from mcp.client.streamable_http import streamable_http_client
from starlette.concurrency import run_in_threadpool


def prepare(root):
    root.mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    app = create_app(root / 'data', allow_insecure_lan=True, allowed_hosts=['127.0.0.1'])
    private = root / 'connection.json'
    if private.is_file():
        return app, json.loads(private.read_text())
    password = secrets.token_urlsafe(32)
    app.state.auth.create_user('route-owner', password, 'admin')
    with TestClient(app, base_url='http://127.0.0.1') as bootstrap:
        login = bootstrap.post('/api/session/login', json={'username': 'route-owner', 'password': password}).json()
        bootstrap.headers['x-csrf-token'] = login['csrf_token']
        project = bootstrap.post('/api/v1/projects', json={'title': 'Interactive MCP acceptance'}).json()
        issued = bootstrap.post('/api/v1/tokens', json={'project_id': project['project_id'],
            'scopes': ['read', 'edit', 'fork', 'run'], 'audience': 'aps-mcp-v1',
            'ttl_seconds': 3600, 'agent_id': 'codex-interactive-mcp'}).json()
        assert 'token' in issued, issued.get('code')
    value = {'project': project, 'token': issued['token']}
    with private.open('x') as stream:
        os.chmod(private, 0o600)
        json.dump(value, stream)
    return app, value


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path)
    parser.add_argument('--worker', help='Operator starts one accepted queue job using the normal worker')
    args = parser.parse_args()
    import sys
    requests = json.load(sys.stdin)
    assert isinstance(requests, list) and len(requests) <= 20
    logging.disable(logging.WARNING)
    app, connection = prepare(args.root)
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    sock.listen()
    endpoint = f'http://127.0.0.1:{sock.getsockname()[1]}/mcp/'
    server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level='error', lifespan='on'))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        for _ in range(200):
            if server.started:
                break
            if task.done():
                await task
            await asyncio.sleep(.01)
        assert server.started, 'ASGI startup failed'
        if args.worker:
            from aps_app.jobs.worker import run_worker
            await run_in_threadpool(run_worker, app.state.store.root, once=True, job_id=args.worker)
        async with httpx2.AsyncClient(headers={'Authorization': 'Bearer ' + connection['token']}, timeout=30) as http:
            async with streamable_http_client(endpoint, http_client=http) as streams:
                async with ClientSession(*streams) as session:
                    initialized = await session.initialize()
                    print(json.dumps({'connection': {'server': initialized.server_info.model_dump(),
                        'protocol': initialized.protocol_version}, 'project': connection['project']}, ensure_ascii=False))
                    for request in requests:
                        started = time.monotonic()
                        if request['method'] == 'tools/list':
                            answer = await session.list_tools()
                        elif request['method'] == 'tools/call':
                            answer = await session.call_tool(request['name'], request.get('arguments', {}))
                        elif request['method'] == 'resources/read':
                            answer = await session.read_resource(request['uri'])
                        else:
                            raise ValueError('Only MCP list/call/read requests are supported')
                        result = answer.model_dump(mode='json', by_alias=True, exclude_none=True)
                        row = {'request': request, 'response': result, 'elapsed_s': time.monotonic() - started,
                               'timestamp': time.time(), 'protocol': initialized.protocol_version}
                        with (args.root / 'transcript.jsonl').open('a') as log:
                            log.write(json.dumps(row, ensure_ascii=False) + '\n')
                        print(json.dumps(row, ensure_ascii=False), flush=True)
    finally:
        server.should_exit = True
        await task
        sock.close()


if __name__ == '__main__':
    asyncio.run(main())
