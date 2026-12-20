"""Time a single authenticated read over the external APS MCP transport."""

import argparse
import hashlib
import json
from pathlib import Path
import statistics
import sys
import tempfile
import time

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixture_api import api_session, credential


def measure(client, project_ref, identifier, limit):
    samples = []
    for index in range(21):
        request = {'jsonrpc': '2.0', 'id': index + 1, 'method': 'tools/call', 'params': {
            'name': 'read', 'arguments': {'op': 'read.document.v1', 'ref': project_ref,
                                        'args': {'identifier': identifier}, 'limit': limit}}}
        start = time.perf_counter()
        answer = client.post('/mcp/', json=request).raise_for_status().json()
        samples.append((time.perf_counter() - start) * 1000)
        result = answer['result']['structuredContent']['data']
        assert answer['id'] == index + 1 and result['id'] == identifier
        if index == 0:
            digest = result['sha256']
        assert digest == result['sha256'] and len(result['content']) == min(limit, result['total_chars'])
        if not result['truncated']:
            assert hashlib.sha256(result['content'].encode()).hexdigest() == digest
    return {'first_ms': samples[0], 'median_next_20_ms': statistics.median(samples[1:]),
            'all_ms': samples, 'sha256': digest, 'returned_chars': len(result['content'])}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory, api_session(Path(directory)) as (url, session):
        project = session.post('/api/v1/projects', json={'title': 'Read latency'}).raise_for_status().json()
        identifier = 'docs/planner/TUTORIALS.md'
        with credential(session, project['project_id'], ['read'], mcp=True) as token:
            with httpx.Client(base_url=url, headers={'Authorization': 'Bearer ' + token,
                    'Accept': 'application/json, text/event-stream', 'MCP-Protocol-Version': '2025-11-25'},
                    trust_env=False) as client:
                reply = client.post('/mcp/', json={'jsonrpc': '2.0', 'id': 100, 'method': 'tools/call',
                    'params': {'name':'get_context', 'arguments':{}}}).raise_for_status().json()
                ref = reply['result']['structuredContent']['data']['project_ref']
                measured = {str(limit): measure(client, ref, identifier, limit) for limit in [1, 50]}
                assert measured['1']['sha256'] == measured['50']['sha256']
    receipt = {'status': 'PASS', 'document': identifier, 'model_invoked': False, 'transport': 'loopback HTTP',
               'includes': 'client request, MCP authorization, document lookup, response and JSON decode',
               'limits_in_characters': measured, 'target_server': False}
    args.output.write_text(json.dumps(receipt, indent=2) + '\n')
    print(json.dumps({key: value['median_next_20_ms'] for key, value in measured.items()}))


if __name__ == '__main__':
    main()
