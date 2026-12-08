"""SSE over the durable cursor, with credentials rechecked on every poll."""

import asyncio
import json
import time

from starlette.concurrency import run_in_threadpool

from planner.errors import PlannerError


async def event_stream(request, read_page, *, after, initial, seconds=25., poll_seconds=.25):
    deadline, heartbeat = time.monotonic() + seconds, 0.
    page = initial
    while True:
        last_sent = after
        for event in page['events']:
            yield f"id: {event['cursor']}\nevent: {event['kind']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
            last_sent = event['cursor']
        if page['cursor'] > last_sent:
            # Advance past access-filtered records without exposing them.
            yield f"id: {page['cursor']}\nevent: cursor\ndata: {{}}\n\n"
        after = page['cursor']
        if time.monotonic() >= deadline or await request.is_disconnected():
            return
        if time.monotonic() >= heartbeat:
            yield ': keepalive\n\n'
            heartbeat = time.monotonic() + 10.
        if after >= page['head_cursor']:
            await asyncio.sleep(poll_seconds)
        try:
            page = await run_in_threadpool(read_page, after)
        except PlannerError as error:
            if error.code not in {'0104_AUTH_REQUIRED', '0945_PROJECT_NOT_FOUND', '0942_PROJECT_FORBIDDEN', '1509_TOKEN_SCOPE', '1506_TOKEN_AUDIENCE'}:
                raise
            yield 'event: access.revoked\ndata: {}\n\n'
            return
