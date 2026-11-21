"""Operator-driven MCP client for a bounded local fixture, not a scripted agent.

Requests arrive on stdin as a JSON list chosen by the connected operator/model.
Each invocation reopens the same project and keeps a credential-free transcript.
Use an installed app/planner consumer through scripts/local_check.py.
"""

import argparse
import asyncio
from contextlib import asynccontextmanager
import json
import logging
import os
from pathlib import Path
import secrets
import socket
import subprocess
import time

import httpx2
import uvicorn
from aps_app.adapters.web.api import create_app
from fastapi.testclient import TestClient
from mcp.client import ClientSession
from mcp.client.streamable_http import streamable_http_client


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


@asynccontextmanager
async def sdk_client(endpoint, token):
    async with httpx2.AsyncClient(headers={'Authorization': 'Bearer ' + token}, timeout=30) as http:
        async with streamable_http_client(endpoint, http_client=http) as streams:
            async with ClientSession(*streams) as session:
                initialized = await session.initialize()

                async def call(request):
                    if request['method'] == 'tools/list':
                        answer = await session.list_tools()
                    elif request['method'] == 'tools/call':
                        answer = await session.call_tool(request['name'], request.get('arguments', {}))
                    elif request['method'] == 'resources/read':
                        answer = await session.read_resource(request['uri'])
                    else:
                        raise ValueError('Only MCP list/call/read requests are supported')
                    return answer.model_dump(mode='json', by_alias=True, exclude_none=True)
                yield {'server': initialized.server_info.model_dump(), 'protocol': initialized.protocol_version}, call


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path)
    parser.add_argument('--codex', type=Path, help='Use the installed native Codex MCP transport')
    parser.add_argument('--worker', help='Operator starts one accepted queue job using the normal worker')
    args = parser.parse_args()
    import sys
    requests = json.load(sys.stdin)
    assert isinstance(requests, list) and len(requests) <= 20
    logging.disable(logging.WARNING)
    if args.worker:
        if not (args.root / 'connection.json').is_file():
            parser.error('--worker requires an existing fixture project')
        subprocess.run([sys.executable, '-I', '-c',
            'import sys; from aps_app.jobs.worker import run_worker; run_worker(sys.argv[1], once=True, job_id=sys.argv[2])',
            str(args.root / 'data'), args.worker], check=True)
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
        if args.codex:
            # Only this fixture module is imported alongside installed APS packages.
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from codex_client import native_client
            client = native_client(args.codex.resolve(), endpoint, connection['token'])
        else:
            client = sdk_client(endpoint, connection['token'])
        async with client as (identity, call):
            print(json.dumps({'connection': identity, 'project': connection['project']}, ensure_ascii=False))
            for request in requests:
                started = time.monotonic()
                result = await call(request)
                row = {'request': request, 'response': result, 'elapsed_s': time.monotonic() - started,
                       'timestamp': time.time(), 'connection': identity}
                if 'protocol' in identity:
                    row['protocol'] = identity['protocol']
                text = json.dumps(row, ensure_ascii=False)
                if connection['token'] in text:
                    raise RuntimeError('Credential in fixture response')
                with (args.root / 'transcript.jsonl').open('a') as log:
                    log.write(text + '\n')
                print(text, flush=True)
    finally:
        server.should_exit = True
        await task
        sock.close()


if __name__ == '__main__':
    asyncio.run(main())
