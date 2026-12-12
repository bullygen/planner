"""Private TLS API and IDE gateway fixture; code-server is started by its driver.

No container proof is claimed. All processes stay in the one local_check cgroup.
The runtime publication is injected only by this trusted local fixture.
"""

import argparse
import asyncio
import io
import json
import os
import socket
import sys
import time
import zipfile
from pathlib import Path

import uvicorn
from aps_app.adapters.web.api import create_app
from aps_app.workspaces.runtime import WorkspaceRuntimeRegistry

from planner.storage.local_project_store import atomic_json


def seed_workspace(app, args):
    actor = app.state.auth.create_user('route-owner', 'bounded-browser-route-password', 'admin', bootstrap=True)
    created = app.state.project_service.create(actor, title='Антенный проект в IDE')
    project, revision = created['project_id'], created['revision']
    app.state.project_service.fork(project, revision, 'work', actor)
    inputs = json.loads(args.inputs.read_text())
    for entity in (inputs['source'], inputs['world'], inputs['pipeline']):
        saved = app.state.project_service.configure(project, 'work', actor, base_revision=revision, entity=entity)
        assert saved['status'] == 'accepted', saved
        revision = saved['revision']
    service = app.state.workspaces
    workspace = service.create(project, 'work', actor, revision=revision, graph_name=inputs['pipeline']['name'])
    tutorial = app.state.reference_book.read('tutorials/antenna/19_instruments.py')['content']
    changes = {
        'main.py': tutorial, 'bindings.json': json.dumps({'world': inputs['world']['name']}),
        'analysis.py': '# Свободный пользовательский анализ до/после опыта.\n',
    }
    if args.project_v2:
        changes['main.py'] = tutorial.replace("project.get_item('user-program')", 'project.get_item(' + repr(inputs['world']['name']) + ')')
        changes['bindings.json'] = '{}'
        changes['aps-project.json'] = json.dumps({'format_id': 'aps-project-code-2.0', 'entrypoint': 'main.py:main', 'sections': {
            'world': {'symbol': 'main.py:build_world', 'projection': 'snapshot'},
            'goals': {'symbol': 'main.py:build_goals', 'projection': 'collection',
                'target': {'entity': inputs['world']['name'], 'path': '/data/observations', 'id_field': 'id'}},
            'project': {'symbol': 'main.py:build_project', 'projection': 'snapshot'},
            'analysis': {'symbol': 'main.py:analyze_results', 'projection': 'opaque'},
            'program': {'symbol': 'main.py:run_experiment', 'projection': 'regions', 'region': 'simulation',
                'graph_name': inputs['pipeline']['name'], 'planner_parameter': 'planner', 'project_parameter': 'project',
                'inputs': {'system': {'entity': inputs['world']['name']}}}}})
    if args.source_merge:
        assert args.project_v2
        changes['main.py'] = changes['main.py'].replace('    # aps:node plan\n',
            "    # aps:node inspect_model\n    inspected_name = planner.inspect(program, get='name')\n    # aps:node plan\n")
    service.save(project, actor, workspace['id'], version=1, request_key='seed-code', changes=changes)
    if args.source_merge or args.accept_project:
        from aps_app.adapters.web.api import check_server_input_paths
        accepted = service.apply(project, actor, workspace['id'], version=2, base_revision=revision,
            graph_name=inputs['pipeline']['name'], bindings={}, request_key='seed-region', source_guard=check_server_input_paths)
        assert accepted['status'] == 'accepted', accepted
        revision = accepted['revision']
    return project, revision, actor, workspace


def prepared_workspace(app, output):
    prior = json.loads((output / 'previous-queue.json').read_text())
    actor = app.state.auth.resolve_user('route-owner')['user_id']
    project, identity = prior['project_id'], prior['workspace_id']
    service = app.state.workspaces
    ws = service.read(project, actor, identity)
    revision = ws['current_project_revision']
    names = service.patch_parameters(project, actor, identity, version=ws['version'], base_revision=revision,
        object_name='carrier-and-instruments-v2', values={'physical-name': 'carrier-and-instruments-v3',
            'world-name': 'user-program-v3'}, request_key='ide-output-names')
    assert names['status'] == 'saved', names
    options = {'environment': {'id': 'browser-script', 'revision': 1},
        'budget': {'wall_time_s': 25, 'cpu_time_s': 25, 'cpu_count': 1, 'rss_bytes': 512 * 1024**2}}
    saved = service.save(project, actor, identity, version=names['version'], changes={'run.json': json.dumps(options)},
        request_key='ide-run-settings')
    assert saved['status'] == 'saved', saved
    return project, revision, actor, service.read(project, actor, identity)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--runtime', required=True, type=Path)
    parser.add_argument('--cert', required=True)
    parser.add_argument('--key', required=True)
    parser.add_argument('--inputs', required=True, type=Path)
    parser.add_argument('--project-v2', action='store_true')
    parser.add_argument('--accept-project', action='store_true')
    parser.add_argument('--prepared', action='store_true', help='Use a copy of the accepted generator inspection fixture')
    parser.add_argument('--scenario-workspace', type=Path, help='Open the workspace that submitted a scenario job')
    parser.add_argument('--existing-run', type=Path, help='Open the exact project and graph from a completed board submission')
    parser.add_argument('--reopen-workspace', type=Path, help='Resume an existing private editor after publication')
    parser.add_argument('--fixture-data', type=Path, help='Existing private APS data root for the supplied receipt')
    parser.add_argument('--source-merge', action='store_true')
    parser.add_argument('--live-scenario', choices=('S02','S08'))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    records = args.output / 'routes'; records.mkdir(mode=0o700)
    for name in ('sockets', 'bootstrap', 'project'):
        (args.runtime / name).mkdir(mode=0o700, parents=True, exist_ok=True)
    with socket.socket() as api_socket, socket.socket() as ide_socket:
        for listener in (api_socket, ide_socket):
            listener.bind(('127.0.0.1', 0)); listener.listen(128)
        api_origin = f'https://aps.localhost:{api_socket.getsockname()[1]}'
        registry = WorkspaceRuntimeRegistry(records, args.runtime / 'sockets',
            parent_origin=api_origin, origin_template='https://{workspace_id}.aps.localhost:' + str(ide_socket.getsockname()[1]),
            bootstrap_root=args.runtime / 'bootstrap', api_origin=f'https://127.0.0.1:{api_socket.getsockname()[1]}', trusted_fixture=True)
        data = args.fixture_data or (args.existing_run or args.output) / 'data'
        app = create_app(data, allowed_hosts=['aps.localhost', '127.0.0.1'], allow_insecure_lan=False,
                         authentication_mode='password', workspace_runtime=registry)
        @app.middleware('http')
        async def workspace_timings(request, call_next):
            measured = '/workspaces/' in request.url.path and request.method == 'POST'
            started = time.monotonic()
            if measured: print('workspace_start', request.url.path.rsplit('/', 1)[-1], flush=True)
            response = await call_next(request)
            if measured: print('workspace_end', request.url.path.rsplit('/', 1)[-1], response.status_code,
                               round(time.monotonic() - started, 3), flush=True)
            return response
        if args.live_scenario:
            actor = app.state.auth.create_user('route-owner', 'bounded-browser-route-password', 'admin', bootstrap=True)
            saved = app.state.project_service.create(actor, scenario=args.live_scenario)
            project, revision = saved['project_id'], saved['revision']
            workspace = app.state.workspaces.create(project, saved['branch_id'], actor, revision=revision, graph_name=saved['graph'])
            atomic_json(args.output / 'scenario.json', saved)
        elif args.scenario_workspace:
            receipt = json.loads(args.scenario_workspace.read_text())
            project = receipt['project_id']
            actor = app.state.auth.resolve_user('route-owner')['user_id']
            workspace = app.state.workspaces.read(project, actor, receipt['workspace'])
            revision = workspace['current_project_revision']
            assert receipt['branch'] == workspace['branch_id']
        elif args.existing_run:
            receipt = json.loads((args.existing_run / 'board-job.json').read_text())
            job = app.state.jobs.get(receipt['job_id'])
            assert job['status'] == 'COMPLETE'
            project, revision = job['project_id'], receipt['revision']
            actor = app.state.auth.resolve_user('route-owner')['user_id']
            service = app.state.workspaces
            if args.reopen_workspace:
                old = json.loads(args.reopen_workspace.read_bytes())
                assert old['project_id'] == project and old['revision'] == revision
                workspace = service.read(project, actor, old['workspace_id'])
                assert workspace['branch_id'] == old['branch'] and workspace['applied_revision']
                assert workspace['applied_revision'] != revision
            else:
                branch = 'ide-' + args.output.name
                app.state.project_service.fork(project, revision, branch, actor, request_key='reopen-' + branch)
                workspace = service.create(project, branch, actor, revision=revision, graph_name=job['object_name'])
                # Repeat the board calculation under its admitted compute budget.
                limits = job['attributes']['compute_budget']
                options = {'graph': {'budget': {key: limits[key] for key in
                    ('cpu_count', 'rss_bytes', 'wall_time_s', 'cpu_time_s')}}}
                service.save(project, actor, workspace['id'], version=workspace['version'],
                             changes={'run.json': json.dumps(options)}, request_key='ide-budget')
        elif args.prepared:
            project, revision, actor, workspace = prepared_workspace(app, args.output)
        else:
            project, revision, actor, workspace = seed_workspace(app, args)
        service = app.state.workspaces
        folder = (args.runtime / 'project').resolve()
        with zipfile.ZipFile(io.BytesIO(service.export(project, actor, workspace['id']))) as archive:
            for item in archive.infolist():
                target = (folder / item.filename).resolve()
                assert target.is_relative_to(folder)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.read(item))
        (folder / '.vscode').mkdir(exist_ok=True)
        (folder / '.vscode/settings.json').write_text(json.dumps({
            'python.defaultInterpreterPath': sys.executable, 'workbench.startupEditor': 'none',
            'git.openRepositoryInParentFolders': 'never', 'git.autoRepositoryDetection': False,
            'editor.minimap.enabled': False, 'editor.autoIndent': 'none', 'editor.fontSize': 14,
        }))
        directory = registry.socket_root / workspace['id'] / '1'; directory.mkdir(parents=True, mode=0o700)
        record = {'format_id': 'aps-workspace-runtime-1.0', 'project_id': project, 'workspace_id': workspace['id'],
            'user_id': actor, 'generation': 1, 'expires': time.time() + 3600, 'state': 'STARTING',
            'attestation': None, 'folder': str(folder)}
        record_path = records / (workspace['id'] + '.json'); atomic_json(record_path, record)
        atomic_json(args.output / 'server.json', {'url': api_origin, 'api_loopback': registry.api_origin,
            'workspace_id': workspace['id'], 'project_id': project, 'revision': revision, 'branch': workspace['branch_id'],
            'version': service.read(project, actor, workspace['id'])['version'], 'folder': str(folder), 'socket': str(directory / 'ide.sock'), 'record': str(record_path),
            'bootstrap': str(registry.bootstrap_root / workspace['id'] / '1' / 'connection.json')})
        async def serve():
            options = {'log_level': 'warning', 'ssl_certfile': args.cert, 'ssl_keyfile': args.key}
            api = uvicorn.Server(uvicorn.Config(app, **options))
            ide = uvicorn.Server(uvicorn.Config(app.state.workspace_gateway, **options))
            await asyncio.gather(api.serve(sockets=[api_socket]), ide.serve(sockets=[ide_socket]))
        asyncio.run(serve())


if __name__ == '__main__':
    main()
