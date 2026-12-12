"""Project-scoped MCP connection inside the running app."""

from contextlib import asynccontextmanager

import httpx2
from mcp.client import ClientSession
from mcp.client.streamable_http import streamable_http_client


@asynccontextmanager
async def tool_session(app, api_origin, token):
    async with (
        httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app),
                          headers={'Authorization': 'Bearer ' + token}, timeout=10) as http,
        streamable_http_client(api_origin.rstrip('/') + '/mcp/', http_client=http) as streams,
        ClientSession(*streams) as session,
    ):
        await session.initialize()
        yield session
