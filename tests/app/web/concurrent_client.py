"""Submit and repeat one intent from a second account while Chromium submits its own graph."""
import json
from pathlib import Path
import sys

import httpx
from planner.client import RemotePlanner

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixture_api import credential


def run(url, project, revision):
    with httpx.Client(base_url=url, trust_env=False) as session:
        login = session.post('/api/session/login', json={
            'username': 'route-other', 'password': 'bounded-browser-route-password'}).raise_for_status()
        session.headers['x-csrf-token'] = login.json()['csrf_token']
        with credential(session, project, ['read', 'run']) as token, RemotePlanner(
                url, project_id=project, token=token, allow_insecure=True, timeout=20) as remote:
            options = {'bindings': {'input': 'python-input'}, 'request_key': 'second-account'}
            first = remote.submit_pipeline('work', revision, 'workflow', **options)
            retry = remote.submit_pipeline('work', revision, 'workflow', **options)
            assert retry.job_id == first.job_id and first.wait(timeout=18)['status'] == 'COMPLETE'
            result = first.result()
            print(json.dumps({'job': first.job_id, 'revision': first.revision, 'value': result['result']['data']['steps']['step_1']['output']['value']}))


if __name__ == '__main__':
    run(*sys.argv[1:])
