"""Reprepare the editable S08 geometry and verify its new physical execution."""

import argparse
import json
import os
from pathlib import Path

from sqlalchemy import URL

from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.worker import run_worker
from planner.client import RemoteError, RemotePlanner
from planner.client.workspace import WorkspaceHandle
from planner.storage.local_project_store import ProjectStore

import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from fixture_api import api_session, credential
from scenario_project import prepare_inputs


def submit(fixture, case, *, prepared=False):
    edit=json.loads((fixture/'edit.json').read_bytes())
    pid,branch=case['project_id'],case['branch']
    with api_session(fixture,'--resume') as (url,session), credential(session,pid,['read','edit','run']) as token, \
            RemotePlanner(url,project_id=pid,token=token,allow_insecure=True) as remote:
        ws=WorkspaceHandle(remote,edit['workspace'],branch)
        version=ws.state()['version']
        revision=remote.revision(branch)['revision']
        graph_name=case['graph']
        assert remote.revision(branch,revision=case['revision'])['active_workflow']==graph_name
        original=remote.workflow(branch,graph_name,revision=case['revision'])
        if not prepared:
            assert version==edit['version']
            try:
                ws.validate(version,revision)
            except RemoteError as error:
                assert error.code in ('1291_SOURCE_PARAMETER_PREPARATION_REQUIRED','1290_SOURCE_PARAMETER_MISMATCH')
            else:
                raise AssertionError('Edited geometry accepted against stale inputs')
            accepted=prepare_inputs(ws,version,revision,fixture,{},'prepare-edited')
            revision,version=accepted['revision'],accepted['workspace_version']
        items=remote.revision(branch,revision=revision)['project']['items']
        def position(name):
            return items[name]['scenario']['config']['soap_payload']['geometry']['polygons']['parameters'][1]['position'][1]
        assert [position(k) for k in ('telescope-reference','telescope-trial','telescope-trial-v2')]==[2.,4.,3.5]
        assert {r['input_ref'] for r in items['screen-trial-v2']['data']['model_bindings']}=={'telescope-trial-v2'}
        projection=ws.validate(version,revision)
        assert projection['scope']=='selected_function_region' and projection['entity']['name']==graph_name
        applied=ws.apply_workflow(version,revision,graph_name)
        assert applied['status']=='accepted',applied
        assert remote.revision(branch,revision=applied['revision'])['active_workflow']==graph_name
        graph=remote.workflow(branch,graph_name,revision=applied['revision'])
        assert graph['bindings']==projection['bindings'] and graph['bindings']['world']=='screen-trial-v2'
        assert graph['source_map']==projection['source_map']
        assert remote.workflow(branch,graph_name,revision=case['revision'])==original
        job=ws.submit_pipeline(applied['workspace_version'],bindings=graph['bindings'],compute_budget={
            'cpu_count':1,'rss_bytes':620000000,'wall_time_s':160,'cpu_time_s':158})
        assert job.revision==applied['revision']
        (fixture/'edited-job.json').write_text(json.dumps(job.to_dict()))


def verify(fixture,case):
    job=json.loads((fixture/'edited-job.json').read_bytes())
    jobs=JobManager(ProjectStore(fixture/'data'))
    if jobs.get(job['job_id'])['status']=='QUEUED':
        run_worker(fixture/'data',once=True,job_id=job['job_id'],executor='offline-process',pool_id='scenario-process')
    state=jobs.get(job['job_id'])
    assert state['status']=='COMPLETE',state['error']
    pid=case['project_id']
    with api_session(fixture,'--resume') as (_,session):
        def execution(jid):
            steps=session.get(f'/api/v1/projects/{pid}/jobs/{jid}/result').raise_for_status().json()['result']['data']['steps']
            doc=json.loads((fixture/'data/projects'/pid/'runs'/jid/'output-project.json').read_bytes())
            return doc['items'][steps['execute']['output']['name']]
        original,updated=execution(case['job_id']),execution(job['job_id'])
        assert updated['schedule']['scenario']['config']['soap_payload']['geometry']['polygons']['parameters'][1]['position'][1]==3.5
        def commands(twin):
            return [(a['name'],a['start_s'],a['duration_s'],a['parameters']) for a in twin['schedule']['actions']]
        assert commands(original)==commands(updated)
        peaks=[v['metrics']['maximum_wheel_momentum_fraction'] for v in (original,updated)]
        assert peaks[0]!=peaks[1]
        print('Изменение Y с 4 до 3,5 м, пиковая доля кинетического момента',peaks)


def accept_ide_shape(fixture, submitted):
    import hashlib
    from math import cos, radians, sin

    project, branch = submitted['project_id'], submitted['branch']
    original = json.loads((fixture/'edited-job.json').read_bytes())
    with api_session(fixture,'--resume') as (url,session), credential(session,project,['read','edit','run']) as token, \
            RemotePlanner(url,project_id=project,token=token,allow_insecure=True) as remote:
        ws = WorkspaceHandle(remote,submitted['workspace'],branch)
        state = ws.state()
        preview = ws.preview_preparation(state['version'],state['current_project_revision'],submitted['job_id'],'project')
        assert preview['status']=='ready', preview
        accepted = ws.accept_preparation(state['version'],preview['request_id'])
        assert accepted['status']=='accepted', accepted
        items = remote.revision(branch,revision=accepted['revision'])['project']['items']
        old = remote.revision(branch,revision=original['revision'])['project']['items']
        for name in ('telescope-reference','screen-reference','telescope-trial-v2','screen-trial-v2'):
            assert items[name]==old[name], name
        def surfaces(name):
            return items[name]['scenario']['config']['soap_payload']['geometry']['polygons']['parameters']
        earlier = surfaces('telescope-trial-v2')
        tilted = surfaces('telescope-tilted')
        assert tilted[0] == earlier[0] and tilted[2:] == earlier[2:]
        assert tilted[1] == {**earlier[1], 'normal': [-cos(radians(15)), 0., sin(radians(15))]}
        assert tilted[1]['position'] == [-1.025, 3.5, 0.]
        name = remote.revision(branch,revision=original['revision'])['active_workflow']
        assert name
        previous_source = remote.workflow(branch,name,revision=original['revision'])
        projection = ws.validate(accepted['workspace_version'],accepted['revision'])
        assert projection['scope']=='selected_function_region' and projection['entity']['name']==name
        assert projection['bindings']=={'world':'screen-tilted','reference':'screen-reference'}
        graph = ws.apply_workflow(accepted['workspace_version'],accepted['revision'],name)
        assert graph['status']=='accepted', graph
        assert remote.revision(branch,revision=graph['revision'])['active_workflow']==name
        published = remote.workflow(branch,name,revision=graph['revision'])
        assert published['bindings']==projection['bindings']
        assert set(published['source_map'])==set(previous_source['source_map'])
        assert published['source_map']==projection['source_map']
        assert remote.workflow(branch,name,revision=original['revision'])==previous_source
        source = published['source_text'].encode()
        assert hashlib.sha256(source).hexdigest()==published['source_hash']
        job = ws.submit_pipeline(graph['workspace_version'],bindings=published['bindings'],
            compute_budget={'cpu_count':1,'rss_bytes':620000000,'wall_time_s':56,'cpu_time_s':54})
        assert job.revision==graph['revision']
        (fixture/'tilted-job.json').write_text(json.dumps({**job.to_dict(),'graph':name,'branch':branch,
            'workspace':ws.workspace_id,'source_sha256':published['source_hash']}))
        (fixture/'accepted.py').write_bytes(source)


def prepare_ide(fixture, case):
    """Open the board-edited workspace with the same bounded script profile as its first preparation."""
    job = json.loads((fixture / 'edited-job.json').read_bytes())
    project, branch = case['project_id'], case['branch']
    with api_session(fixture, '--resume') as (url, session), credential(session, project, ['read', 'edit']) as token, \
            RemotePlanner(url, project_id=project, token=token, allow_insecure=True) as remote:
        ws = WorkspaceHandle(remote, case['workspace'], branch)
        state = ws.state()
        assert state['current_project_revision'] == job['revision']
        options = {'environment': {'id': 'browser-script', 'revision': 1},
                   'budget': {'cpu_count': 1, 'rss_bytes': 512 * 1024**2, 'wall_time_s': 40, 'cpu_time_s': 35}}
        if 'run.json' in state['files']:
            assert json.loads(ws.read_file('run.json')['text']) == options
        else:
            ws.save_files(state['version'], {'run.json': json.dumps(options)})
    edit = {
        'receipt': str(fixture / 'queued.json'),
        'object': 'screen-trial-v2', 'script': 'prepare-tilted', 'expected': ['center_y_m = 3.5'],
        'replacements': [
            ['return screen_geometry(polygons, right_y_m)',
             "shape = screen_geometry(polygons, right_y_m)\n"
             "    angle = math.radians(15.)\n"
             "    shape['parameters'][1]['normal'][:] = [-math.cos(angle), 0., math.sin(angle)]\n"
             "    return shape"],
            ['telescope = "telescope-trial-v2"', 'telescope = "telescope-tilted"'],
            ['world = "screen-trial-v2"', 'world = "screen-tilted"'],
        ],
        'synchronized': [
            ["'world': 'screen-trial-v2'", "'world': 'screen-tilted'"],
            ['world = project.get_item("screen-trial-v2")', 'world = project.get_item("screen-tilted")'],
        ],
    }
    (fixture / 'ide-edit.json').write_text(json.dumps(edit, ensure_ascii=False))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase',choices=('submit','apply','verify','prepare-ide','accept-ide'))
    parser.add_argument('fixture',type=Path)
    parser.add_argument('--ide-submission',type=Path)
    args=parser.parse_args()
    fixture=args.fixture.resolve()
    os.environ['APS_DATABASE_URL']=str(URL.create('sqlite',database=str(fixture/'data/system/jobs.sqlite')))
    case=json.loads((fixture/'queued.json').read_bytes())
    if args.phase=='accept-ide':
        if not args.ide_submission:
            parser.error('accept-ide requires the accepted generator job receipt')
        accept_ide_shape(fixture,json.loads(args.ide_submission.read_bytes()))
    elif args.phase=='prepare-ide':
        prepare_ide(fixture,case)
    elif args.phase=='verify':
        verify(fixture,case)
    else:
        submit(fixture,case,prepared=args.phase=='apply')
