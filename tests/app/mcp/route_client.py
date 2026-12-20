"""Interactive Streamable HTTP client for the APS endpoint in a disposable test project."""

import argparse
import asyncio
from contextlib import asynccontextmanager
from getpass import getpass
import json
import sys
from urllib.parse import urlsplit

import httpx2
from mcp.client import ClientSession
from mcp.client.streamable_http import streamable_http_client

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


async def action(client, operation, ref, /, *, request_id=None, limit=None, **args):
    command=operation.split('.')[0]
    params=dict(op=operation+'.v1',ref=ref,args=args)
    if request_id:
        params['request_id']=request_id
    if limit:
        params['limit']=limit
    answer=await client({'method':'tools/call','name':command,'arguments':params})
    if answer.get('isError'):
        raise RuntimeError(answer['content'])
    return answer['structuredContent']['data']


async def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('endpoint')
    url=parser.parse_args().endpoint
    parsed=urlsplit(url)
    if parsed.scheme!='https' and (parsed.scheme!='http' or parsed.hostname not in ('localhost','127.0.0.1','::1')):
        parser.error('Use HTTPS for remote APS')
    token=getpass('Ключ APS ')
    async with sdk_client(url,token) as (info,call):
        print(json.dumps(info))
        for line in sys.stdin:
            answer=json.dumps(await call(json.loads(line)),ensure_ascii=False)
            if token in answer:
                raise RuntimeError('Credential in response')
            print(answer,flush=True)


if __name__=='__main__':
    asyncio.run(main())
