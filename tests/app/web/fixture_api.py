"""Authenticated loopback client for bounded, out-of-process installed-wheel checks."""

from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import httpx


@contextmanager
def api_session(output, *flags):
    with tempfile.TemporaryDirectory() as temp:
        ready = Path(temp) / 'url.json'
        command = [sys.executable, '-I', str(Path(__file__).with_name('server.py')), '--output',
                   str(output), '--no-worker', '--ready-file', str(ready), *flags]
        server = subprocess.Popen(command)
        try:
            deadline = time.monotonic() + 15
            while not ready.exists():
                if server.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError('Fixture API did not start')
                time.sleep(.05)
            url = json.loads(ready.read_text())['url']
            with httpx.Client(base_url=url, trust_env=False) as session:
                login = session.post('/api/session/login', json={
                    'username': 'route-owner', 'password': 'bounded-browser-route-password'})
                session.headers['x-csrf-token'] = login.raise_for_status().json()['csrf_token']
                yield url, session
        finally:
            server.terminate()
            server.wait(timeout=5)


@contextmanager
def credential(session, project_id, scopes, *, mcp=False, **options):
    endpoint = '/api/v1/tokens'
    if mcp:
        endpoint += '/mcp'
        options = {'agent_id': 'other', 'ttl_seconds': 600, **options}
    issued = session.post(endpoint, json={'project_id': project_id,
                          'scopes': scopes, **options}).raise_for_status().json()
    try:
        yield issued['token']
    finally:
        session.delete('/api/v1/tokens/' + issued['id']).raise_for_status()
