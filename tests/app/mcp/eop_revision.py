"""Use the installed native MCP client on the actual accepted S03 IDE revision."""

import argparse
import asyncio
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys

from planner.client import RemotePlanner

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / 'web'))
from codex_client import native_client
from fixture_api import api_session, credential


async def execute(url, token, directory, original, ide, graph, phase, executable):
    binary = executable or shutil.which('codex')
    if not binary:
        raise RuntimeError('Installed native Codex client required')
    async with native_client(Path(binary), url + '/mcp/', token) as (identity, client):
        async def call(tool, **arguments):
            result = await client({'method': 'tools/call', 'name': tool, 'arguments': arguments})
            if result.get('isError'):
                raise RuntimeError(tool + ': ' + str(result['content']))
            return result['structuredContent']
        before = await call('read_run_value', job_id=ide['job_id'], step='estimate', path='/metrics/data_rank')
        assert before['value'] == original.get('expected_data_rank', 2) and before['revision'] == ide['revision']
        ide_graph = ide.get('graph', 'eop-from-ide')
        if phase == 'submit':
            declared = await call('read_workflow_source', branch_id=ide['branch'], revision=ide['revision'],
                                  object_name=ide_graph, node_id='measure')
            assert declared['sha256'] == ide['source_sha256'] and declared['source_range'] == ide['source_map']['measure']
            fork = await call('fork_project', revision=ide['revision'], branch_id='agent-eop', request_key='branch-eop-agent')
            assert fork['revision'] == ide['revision']
            proposed = deepcopy(graph)
            assert proposed['steps']['measure']['attributes']['seed'] == 44
            proposed['name'] = 'eop-from-agent'
            proposed['steps']['measure']['attributes']['seed'] = 45
            accepted = await call('propose_patch', branch_id='agent-eop', base_revision=ide['revision'],
                entity=proposed, source_origin=ide_graph, request_key='eop-agent-seed')
            options = {'branch_id': 'agent-eop', 'revision': accepted['revision'], 'operation': 'run_pipeline',
                'object_name': 'eop-from-agent', 'attributes': {'bindings': {'intent': original.get('intent', 'antenna-demo')},
                    'compute_budget': {'cpu_count':1, 'rss_bytes':536870912, 'wall_time_s':45, 'cpu_time_s':45}}, 'request_key':'eop-agent-run'}
            job = await call('submit_run', **options)
            assert (await call('submit_run', **options))['job_id'] == job['job_id']
            report = {'client':identity, 'result':'QUEUED', 'project_id':original['project_id'],
                'branch':'agent-eop','revision':accepted['revision'],'job_id':job['job_id'],'source_revision':ide['revision'],
                'source_sha256':declared['sha256'], 'seed':45}
            (directory / 'agent-job.json').write_text(json.dumps(report, indent=2))
        else:
            job = json.loads((directory / 'agent-job.json').read_text())
            board = json.loads((directory / 'board-job.json').read_text())
            ids = [row['job_id'] for row in (original, board, ide, job)]
            values = {}
            for step, path in [('measure','/records/0/observed_delay_s'), ('measure','/records/0/reference_delay_s'),
                               ('estimate','/metrics/data_rank'), ('estimate','/metrics/posterior_rank')]:
                rows = [await call('read_run_value', job_id=job_id, step=step, path=path) for job_id in ids]
                values[path] = [row['value'] for row in rows]
                assert len(set(values[path])) == (4 if 'observed_delay' in path else 1)
                assert all(row['publication_sha256'] for row in rows)
            (directory / 'agent-comparison.json').write_text(json.dumps({'status':'PASS', 'client':identity,
                'jobs':ids,'seeds':[42,43,44,45], 'values':values, 'scientific_acceptance':False,'target_server':False},indent=2))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('phase', choices=('submit','compare'))
    parser.add_argument('directory', type=Path)
    parser.add_argument('ide_receipt', type=Path)
    parser.add_argument('--client', type=Path, help='Installed Codex executable')
    parser.add_argument('--fixture-root', type=Path, help='Directory with the original server data and submit receipt')
    args = parser.parse_args()
    directory = args.directory.resolve()
    original = json.loads((directory / 'queued.json').read_text())
    ide = json.loads(args.ide_receipt.read_text())
    project = original['project_id']
    assert project == ide['project_id']
    with api_session(args.fixture_root or directory, '--resume') as (url, session):
        with credential(session, project, ['read']) as token, RemotePlanner(url, project_id=project, token=token, allow_insecure=True) as remote:
            source = remote.workflow(ide['branch'], ide.get('graph', 'eop-from-ide'), revision=ide['revision'])
            assert source['source_hash'] == ide['source_sha256'] and len(source['source_map']) == 5
        scopes = ['read', 'fork', 'edit', 'run'] if args.phase == 'submit' else ['read']
        with credential(session, project, scopes, audience='aps-mcp-v1', agent_id='codex-eop-project') as token:
            asyncio.run(execute(url, token, directory, original, ide, source['entity'], args.phase, args.client))


if __name__ == '__main__':
    main()
