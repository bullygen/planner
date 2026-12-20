"""Drive the installed Codex app-server MCP client with calls supplied by the agent.

Only a local APS fixture is connected. No model turn, shell tool or developer
account credential is required. The native client's settings live in a temporary
directory for this process, never in the user's Codex configuration.
"""

import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import tempfile
import tomllib
from urllib.parse import urlsplit


@asynccontextmanager
async def native_client(executable, endpoint, token, *, configuration=None, reload=False):
    target = urlsplit(endpoint)
    desktop = configuration is not None
    if (target.scheme != 'http' or target.hostname != '127.0.0.1' or target.username
            or target.password or target.query or target.fragment or target.path != '/mcp/'):
        raise ValueError('Expected a private loopback APS fixture')
    with tempfile.TemporaryDirectory(prefix='aps-native-mcp-') as temporary:
        root = Path(temporary)
        settings = root / 'client'; settings.mkdir(mode=0o700)
        workspace = root / 'workspace'; workspace.mkdir()
        path = settings / 'config.toml'
        base = 'analytics.enabled = false\ncheck_for_update_on_startup = false\n'
        if desktop:
            expected = {'url': endpoint, 'http_headers': {'Authorization': 'Bearer ' + token}}
            if tomllib.loads(configuration) != {'mcp_servers': {'aps': expected}}:
                raise ValueError('Unexpected Codex Desktop configuration')
        else:
            configuration = '[mcp_servers.aps]\nurl = ' + json.dumps(endpoint) + '\nbearer_token_env_var = "APS_MCP_TOKEN"\n'
        path.write_text(base if reload else base + configuration)
        env = {key: os.environ[key] for key in ('PATH', 'LANG', 'LC_ALL', 'HOME') if key in os.environ}
        if not desktop:
            env['APS_MCP_TOKEN'] = token
        proc = await asyncio.create_subprocess_exec(str(executable), 'app-server', '--listen', 'stdio://',
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            limit=2**20, cwd=workspace, env=env | {'CODEX_HOME': str(settings)})
        number = 0

        async def send(message):
            proc.stdin.write((json.dumps(message) + '\n').encode())
            await proc.stdin.drain()

        async def rpc(method, params):
            nonlocal number
            number += 1
            await send({'method': method, 'params': params, 'id': number})
            async with asyncio.timeout(15):
                while line := await proc.stdout.readline():
                    result = json.loads(line)
                    if 'method' in result:
                        if 'id' in result:
                            raise RuntimeError('Unexpected native client request: ' + result['method'])
                        continue
                    if result.get('id') != number:
                        raise RuntimeError('Unexpected native client response')
                    if 'error' in result:
                        raise RuntimeError(str(result['error']).replace(token, '[redacted]'))
                    return result['result']
                raise RuntimeError('Native Codex client closed its output')
        try:
            identity = await rpc('initialize', {'clientInfo': {'name': 'aps-acceptance', 'version': '1'}})
            await send({'method': 'initialized'})
            async def new_thread():
                result = await rpc('thread/start', {'cwd': str(workspace), 'ephemeral': True,
                    'sandbox': 'read-only', 'approvalPolicy': 'never'})
                return result['thread']['id']

            thread_id = await new_thread()
            if reload:
                path.write_text(base + configuration)
                await rpc('config/mcpServer/reload', {})
            threads = [thread_id, await new_thread()] if desktop else [thread_id]

            async def call(request):
                params = {'threadId': threads[request.get('chat', 0)], 'server': 'aps'}
                if request['method'] == 'tools/list':
                    servers = await rpc('mcpServerStatus/list', {'threadId': thread_id, 'serverName': 'aps', 'detail': 'full'})
                    return {'servers': servers['data']}
                if request['method'] == 'resources/read':
                    return await rpc('mcpServer/resource/read', params | {'uri': request['uri']})
                if request['method'] == 'tools/call':
                    return await rpc('mcpServer/tool/call', params | {'tool': request['name'], 'arguments': request.get('arguments', {})})
                raise ValueError('Expected list/call/read')
            yield {'client': identity.get('userAgent'), 'thread_id': thread_id, 'transport': 'codex-app-server'}, call
        finally:
            if proc.returncode is None:
                proc.stdin.close()
                try:
                    await asyncio.wait_for(proc.wait(), 2)
                except TimeoutError:
                    proc.kill()
                    await proc.wait()


async def check_desktop(executable, supplied):
    """Use a browser-generated header with no environment token or real account."""
    for reload in (False, True):
        async with native_client(executable, supplied['endpoint'], supplied['token'],
                                 configuration=supplied['configuration'], reload=reload) as (_, call):
            index = await call({'method': 'tools/call', 'name': 'get_context'})
            visible = {p['project_id'] for p in index['structuredContent']['data']['projects']}
            assert set(supplied['projects']) <= visible
            for chat in (0, 1, 0):
                pid = supplied['projects'][chat]
                result = await call({'method': 'tools/call', 'name': 'get_context', 'chat': chat,
                                     'arguments': {'project_id': pid, 'branch_id': 'main'}})
                assert result['structuredContent']['data']['project_id'] == pid
                assert result['structuredContent']['trace_id']
            print('Codex Desktop two chats OK, reload =', reload, flush=True)


async def check_browser_connection():
    """Check the configuration copied from the APS browser panel using the native client."""
    import sys
    supplied = json.load(sys.stdin)
    if supplied.get('desktop'):
        await check_desktop(Path(sys.argv[1]), supplied)
        return
    entry = tomllib.loads(supplied['configuration'])
    endpoint = supplied['endpoint']
    assert entry == {'mcp_servers': {'aps': {'url': endpoint, 'bearer_token_env_var': 'APS_MCP_TOKEN'}}}
    async with native_client(Path(sys.argv[1]), endpoint, supplied['token']) as (identity, call):
        answer = await call({'method': 'tools/call', 'name': 'get_context',
                             'arguments': {'branch_id': supplied['branch']}})
        if answer.get('isError'):
            raise RuntimeError('Native client could not inspect the selected project')
        document = answer['structuredContent']['data']
        assert document['project_id'] == supplied['project_id'] and document['revision'] == supplied['revision']
        result = {'client': identity, 'project_id': document['project_id'], 'revision': document['revision']}
        if 'requests' in supplied:
            requests = supplied['requests']
            assert isinstance(requests, list) and len(requests) <= 12
            replies = []
            for request in requests:
                request['arguments']['ref'] = document['project_ref']
                reply = await call(request)
                if reply.get('isError'):
                    raise RuntimeError('Native MCP call failed: ' + request.get('name', request['method']))
                replies.append(reply['structuredContent']['data'])
            result['replies'] = replies
        encoded = json.dumps(result, ensure_ascii=False)
        if supplied['token'] in encoded:
            raise RuntimeError('Credential in native MCP reply')
        print(encoded)


if __name__ == '__main__':
    asyncio.run(check_browser_connection())
