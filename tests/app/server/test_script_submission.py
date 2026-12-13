"""Installed script publication/submission receipts retain the original code and revision."""

import pytest
from aps_app.projects.catalogue.manifest import export_environment
from aps_app.projects.catalogue.store import EnvironmentStore
from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.queue.store import SQLQueueStore

from planner import MissionPlanner
from planner.errors import PlannerError
from planner.storage.local_project_store import digest

from .test_workspace_scripts import rig
from .test_prepared_inputs import preparation

__all__ = ['rig', 'preparation']


def test_script_receipt_survives_private_edits_and_lost_submit_response(rig, monkeypatch):
    projects, workspaces, project, workspace, config = rig
    projects.jobs = JobManager(projects.store, plugins=projects.plugins, queue_store=SQLQueueStore(projects.database))
    snapshot = projects.store.open(project)
    with MissionPlanner(snapshot, plugins=projects.plugins) as planner:
        manifest = export_environment(planner=planner, image_ref='example.invalid/aps@sha256:' + 'b' * 64)
    EnvironmentStore(projects.database).publish('scripts', manifest)
    projects.jobs.queue.resources.configure_pool('scripts', executor='podman',
        capacity={'cpu_count': 1, 'rss_bytes': 512 * 1024**2, 'max_jobs': 1})
    applied = workspaces.apply_script(project, 'owner', workspace['id'], version=1, base_revision=workspace['base_revision'],
        name='program', configuration=config, request_key='apply')
    assert applied['status'] == 'accepted', applied
    saved = workspaces.save(project, 'owner', workspace['id'], version=applied['workspace_version'],
        changes={'private.txt': 'not part of this program'}, request_key='private')
    args = {'version': saved['version'], 'script_request': applied['script_request'], 'budget': {
        'rss_bytes': 256 * 1024**2, 'cpu_count': 1, 'wall_time_s': 20., 'cpu_time_s': 20.},
        'environment': {'id': 'scripts', 'revision': 1}, 'request_key': 'run'}
    import aps_app.projects.service as service_module
    monkeypatch.setattr(service_module, 'MissionPlanner', lambda *_args, **_kwargs: pytest.fail('plain admission rebuilt the same catalogue'))
    with pytest.raises(PlannerError, match='COMPUTE_BUDGET_INVALID'):
        workspaces.submit_script(project, 'owner', workspace['id'], **{**args, 'budget': {'rss_bytes': -1}, 'request_key': 'bad-budget'})
    assert projects.jobs.list() == []
    response = workspaces.submit_script(project, 'owner', workspace['id'], **args)
    job = projects.jobs.get(response['job_id'])
    request = projects.jobs.read_request(job)
    assert request['operation'] == 'run_script' and request['provenance']['experiment_revision']['revision'] == applied['revision']
    assert request['execution_requirements']['executor'] == 'podman'
    updated = workspaces.save(project, 'owner', workspace['id'], version=saved['version'],
        changes={'main.py': 'unfinished('}, request_key='after-acceptance')
    assert workspaces.submit_script(project, 'owner', workspace['id'], **args) == response
    assert len(projects.jobs.list()) == 1
    assert digest(projects.jobs.read_request(job)) == digest(request)
    with pytest.raises(PlannerError, match='WORKSPACE_UNAPPLIED'):
        workspaces.submit_script(project, 'owner', workspace['id'], **{**args, 'version': updated['version'], 'request_key': 'new'})


def test_explicitly_restricted_project_catalogue_is_not_expanded_by_queue(rig):
    projects, workspaces, project, workspace, config = rig
    projects.jobs = JobManager(projects.store, plugins=projects.plugins, queue_store=SQLQueueStore(projects.database))
    applied = workspaces.apply_script(project, 'owner', workspace['id'], version=1, base_revision=workspace['base_revision'],
        name='program', configuration=config, request_key='apply')
    projects.plugins = ()
    with pytest.raises(PlannerError, match='OPERATION_UNAVAILABLE'):
        projects.submit(project, 'work', 'owner', revision=applied['revision'], operation='run_script',
            object_name='program', attributes={}, request_key='restricted')
    assert projects.jobs.list() == []


def save_manual_program(projects, project, revision):
    change = {'action_id': 'scan', 'patch': {'start_s': 65.}}
    item = {'type':'DataProduct', 'name':'Проба', 'format_id':'experiment-system-1.0',
            'data':{'observations':[{'id':'scan', 'start_s':65.}]},
            'provenance':{'calendar_overlay':{'source':{'plan':'original'}, 'changes':[change]}}}
    saved = projects.configure(project, 'work', 'owner', base_revision=revision, entity=item)
    assert saved['status'] == 'accepted', saved
    return saved['revision']


def test_analysis_pins_two_project_runs_across_edits_and_replays(preparation):
    import json
    from planner.domain import ArtifactRef
    service, project, initial, produce = preparation
    head = save_manual_program(service.projects, project, initial['base_revision'])
    first, a = produce(extra="entities[0]['data'].update(width_m=1.25, payload_refs={'notes':'author'})", base_revision=head)
    ws, b = produce(extra="entities[0]['data']['width_m'] = 1.75")
    assert first['base_revision'] != ws['base_revision']
    selected = {name: dict(job_id=job, revision=state['base_revision'], step='project', variant=None)
                for name, state, job in [('small', first, a), ('wide', ws, b)]}
    selected['draft'] = dict(manual_schedule='Проба', revision=ws['base_revision'])
    code = '''import json
from pathlib import Path
from planner.client.script import read_result
def width(name):
    data = read_result(name)['entities'][0]['data']
    if name == 'small':
        assert data['payload_refs']['notes'] == 'author'
    return data['width_m']
draft = read_result('draft')['manual_schedule']
Path('report.json').write_text(json.dumps({'difference_m':width('wide')-width('small'),
    'start_s':draft['data']['observations'][0]['start_s']}))
'''
    updated = service.save(project, 'owner', ws['id'], version=ws['version'], changes={'compare.py':code},
                           request_key='save-analysis')
    config = dict(files=['compare.py'], entrypoint='compare.py', inputs={}, results=selected, outputs={
        'report':dict(path='report.json', media_type='application/json', max_bytes=1024, json_schema=True)},
        network='none', disk_bytes=8 * 1024**2, log_bytes=8192, seed=7, argv=[], environment={})
    args = dict(version=updated['version'], base_revision=ws['base_revision'], name='sizes', configuration=config, request_key='sizes')
    accepted = service.apply_script(project, 'owner', ws['id'], **args)
    assert accepted['status'] == 'accepted', accepted
    assert service.apply_script(project, 'owner', ws['id'], **args) == accepted
    page = service.script_inputs(project, 'owner', ws['id'], limit=1)
    from planner.domain.jobs import artifact_references
    snapshot = service.projects.read(project, 'work', 'owner')['project']
    assert page['project_input_bytes'] == sum(ref.size_bytes for ref in artifact_references(snapshot)) > 0
    assert page['runs'][0]['job_id'] == b and page['next_offset'] == 1
    assert service.script_inputs(project, 'owner', ws['id'], offset=1)['runs'][0]['job_id'] == a
    assert [o['step'] for o in service.script_inputs(project, 'owner', ws['id'], job_id=a)['outputs']] == ['project']
    declared = service.projects.read(project, 'work', 'owner')['project']['items']['sizes']
    refs = declared['data']['inputs']
    saved = service.save(project, 'owner', ws['id'], version=accepted['workspace_version'],
                         changes={'later.py': '# personal changes'}, request_key='next')
    for key, width in [('small', 1.25), ('wide', 1.75)]:
        assert declared['provenance']['results'][key]['revision'] == selected[key]['revision']
        data = json.loads(service.projects.store.read_artifact(project, ArtifactRef.from_dict(refs[key])))
        assert data['entities'][0]['data']['width_m'] == width
    submit = dict(version=saved['version'], script_request=accepted['script_request'], request_key='submit-analysis',
                  environment={'id':'scripts','revision':1}, budget=dict(cpu_count=1, rss_bytes=256*1024**2,
                  wall_time_s=20., cpu_time_s=20.))
    receipt = service.submit_script(project, 'owner', ws['id'], **submit)
    assert receipt == service.submit_script(project, 'owner', ws['id'], **submit)
    jobs = service.projects.jobs
    queued = jobs.read_request(jobs.get(receipt['job_id']))
    assert {r['sha256'] for r in refs.values()} <= {r['sha256'] for r in queued['input_artifacts']}
    for bad, code in [({'step':'missing'}, 'RUN_STEP_UNAVAILABLE'), ({'variant':'/front/4'}, 'CALENDAR_VARIANT_UNAVAILABLE'),
                      ({'revision':ws['base_revision']}, 'SCRIPT_INPUT_FORBIDDEN')]:
        with pytest.raises(PlannerError, match=code):
            service.apply_script(project, 'owner', ws['id'], **{**args, 'version':saved['version'],
                'request_key':'bad-' + code, 'base_revision':accepted['revision'],
                'configuration':config | {'results':{'bad':selected['small'] | bad}}})
    other = service.projects.create('owner')
    service.projects.fork(other['project_id'], other['revision'], 'trial', 'owner')
    foreign = service.create(other['project_id'], 'trial', 'owner', revision=other['revision'], graph_name='')
    with pytest.raises(PlannerError, match='JOB_NOT_FOUND'):
        service.apply_script(other['project_id'], 'owner', foreign['id'],
                             **{**args, 'version':1, 'base_revision':other['revision'],
                                'configuration':config | {'files':['main.py'], 'entrypoint':'main.py'}})
    # A collaborator may lose access to part of the project after applying the script.
    permit = dict(role='editor', capabilities=['read','edit','run','fork'])
    service.projects.set_member(project, 'owner', 'analyst', **permit)
    service.projects.fork(project, accepted['revision'], 'analysis', 'analyst')
    personal = service.create(project, 'analysis', 'analyst', revision=accepted['revision'], graph_name='')
    selections = selected | {'draft':dict(manual_schedule='Проба', revision=accepted['revision'])}
    copy = service.apply_script(project, 'analyst', personal['id'], version=1, base_revision=accepted['revision'],
        name='copy', configuration=config | {'files':['main.py'], 'entrypoint':'main.py', 'results':selections}, request_key='copy')
    assert copy['status'] == 'accepted', copy
    service.projects.set_member(project, 'owner', 'analyst', read_paths=['/items/copy'], write_paths=['/items/copy'], **permit)
    with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
        service.script_inputs(project, 'analyst', personal['id'])
    with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
        service.submit_script(project, 'analyst', personal['id'], **{**submit, 'version':copy['workspace_version'],
                              'script_request':copy['script_request']})
    assert len(jobs.list()) == 3
    produce.execute(receipt['job_id'])
    answer = service.job(project, 'owner', ws['id'], receipt['job_id'], result=True)
    assert answer['analysis_report'] == {'difference_m': .5, 'start_s':65.}


def test_analysis_reads_manual_program_before_check_only_from_selected_branch(rig):
    import json
    from planner.domain import ArtifactRef
    projects, service, project, ws, config = rig
    head = save_manual_program(projects, project, ws['base_revision'])
    page = service.script_inputs(project, 'owner', ws['id'])
    assert page['runs'] == []
    draft, = page['manual_schedules']
    selected = {'manual_schedule':'Проба', 'revision':head}
    assert draft['title'] == 'Проба' and selected.items() <= draft.items()
    def apply(actor, workspace, version, selection, key):
        return service.apply_script(project, actor, workspace, version=version, base_revision=head,
            name='comparison', configuration=config | {'results':{'draft':selection}}, request_key=key)
    for key, invalid in [('stale', {'revision':ws['base_revision']}), ('unknown', {'manual_schedule':'other'})]:
        with pytest.raises(PlannerError, match='SCRIPT_INPUT_FORBIDDEN'):
            apply('owner', ws['id'], ws['version'], selected | invalid, key)
    projects.set_member(project, 'owner', 'analyst', role='editor')
    projects.fork(project, head, 'trial', 'analyst')
    other = service.create(project, 'trial', 'analyst', revision=head, graph_name='')
    projects.set_member(project, 'owner', 'analyst', role='editor',
                        read_paths=['/items/comparison'], write_paths=['/items/comparison'])
    with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
        service.script_inputs(project, 'analyst', other['id'])
    with pytest.raises(PlannerError, match='PROJECT_FORBIDDEN'):
        apply('analyst', other['id'], other['version'], selected, 'limited')
    accepted = apply('owner', ws['id'], ws['version'], selected, 'apply')
    assert accepted['status'] == 'accepted', accepted
    items = projects.read(project, 'work', 'owner')['project']['items']
    program = items['comparison']
    assert program['provenance']['results']['draft'] == dict(selected, payloads=[])
    ref = ArtifactRef.from_dict(program['data']['inputs']['draft'])
    assert json.loads(projects.store.read_artifact(project, ref)) == {'manual_schedule':items['Проба']}
    assert service.script_inputs(project, 'owner', ws['id'])['runs'] == []


def test_binary_files_pinned_at_apply_and_reusable_from_worker(preparation, tmp_path, monkeypatch):
    from aps_app.projects.inputs.uploads import InputUpload
    from planner.client.script import input_path, output_path
    from planner.domain import ArtifactRef
    service, project, ws, produce = preparation
    mesh, orbit = 'мир/экран.vtk', 'orbit/2026.bsp'
    shape = b'# vtk DataFile Version 3.0\nshape\nBINARY\nDATASET POLYDATA\nPOINTS 65536 float\n' + bytes(65536 * 12)
    eph = b'DAF/SPK ' + bytes(range(256)) * 3000
    code = """from planner.client.script import input_path, output_path
shape = input_path('мир/экран.vtk').read_bytes()
eph = input_path('orbit/2026.bsp').read_bytes()
output_path('combined').write_bytes(shape + eph)
"""
    config = dict(files=['merge.py'], entrypoint='merge.py', inputs={mesh: mesh, orbit: orbit}, outputs={
        'combined':dict(path='data/combined.bin', media_type='application/octet-stream',
                        max_bytes=4*1024**2, json_schema=None)}, network='none',
        disk_bytes=32 * 1024**2, log_bytes=8192, seed=7, argv=[], environment={})

    def upload(path, data, previous=None):
        value = InputUpload(service.projects, project, 'owner', None, len(data), 'application/octet-stream',
                            path, replace_sha256=previous)
        try:
            value.begin()
            value.write(data)
            return value.finish()['sha256']
        finally:
            value.close()

    with monkeypatch.context() as local:
        local.chdir(tmp_path)
        local.delenv('APS_SCRIPT_CONTEXT', raising=False)
        for name, data in [(mesh, shape), (orbit, eph)]:
            file = tmp_path / 'inputs' / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(data)
        exec(code, {})
        assert output_path('combined').read_bytes() == shape + eph
        assert input_path(mesh).read_bytes() == shape
    first = upload(mesh, shape)
    upload(orbit, eph)
    service.save(project, 'owner', ws['id'], version=ws['version'], changes={'merge.py':code}, request_key='save')
    for index in range(2):
        ws = service.read(project, 'owner', ws['id'])
        applied = service.apply_script(project, 'owner', ws['id'], version=ws['version'], name=f'combine-{index}',
            base_revision=ws['base_revision'], configuration=config, request_key=f'apply-{index}')
        assert applied['status'] == 'accepted', applied
        if not index:
            upload(mesh, shape[:-1] + b'X', first)
        job = service.submit_script(project, 'owner', ws['id'], version=applied['workspace_version'],
            script_request=applied['script_request'], request_key=f'run-{index}', environment={'id':'scripts','revision':1},
            budget=dict(cpu_count=1, rss_bytes=256*1024**2, wall_time_s=20., cpu_time_s=20.))['job_id']
        produce.execute(job)
        result = service.job(project, 'owner', ws['id'], job, result=True)['result']
        ref = ArtifactRef.from_dict(result['artifacts']['combined'])
        expected = shape if not index else shape[:-1] + b'X'
        assert service.projects.store.read_artifact(project, ref) == expected + eph
        output, = service.script_inputs(project, 'owner', ws['id'], job_id=job)['outputs']
        assert output['step'] == 'combined' and output['size_bytes'] == len(expected + eph)
        if not index:
            config['inputs'] = {mesh:mesh}
            config['results'] = {orbit:dict(job_id=job, revision=applied['revision'], step='combined')}
            eph = shape + eph
