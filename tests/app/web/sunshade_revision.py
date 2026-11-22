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
        if not prepared:
            assert version==edit['version']
            try:
                ws.validate(version,revision)
            except RemoteError as error:
                assert error.code in ('SOURCE_PARAMETER_PREPARATION_REQUIRED','SOURCE_PARAMETER_MISMATCH')
            else:
                raise AssertionError('Edited geometry accepted against stale inputs')
            accepted=prepare_inputs(ws,version,revision,fixture,{},'prepare-edited')
            revision,version=accepted['revision'],accepted['workspace_version']
        items=remote.revision(branch,revision=revision)['project']['items']
        def position(name):
            return items[name]['scenario']['config']['soap_payload']['geometry']['polygons']['parameters'][1]['position'][1]
        assert [position(k) for k in ('telescope-reference','telescope-trial','telescope-edited')]==[2.,4.,3.5]
        assert {r['input_ref'] for r in items['screen-edited']['data']['model_bindings']}=={'telescope-edited'}
        assert ws.validate(version,revision)['scope']=='selected_function_region'
        graph_name='sunshade-edited'
        applied=ws.apply_workflow(version,revision,graph_name)
        graph=remote.workflow(branch,graph_name,revision=applied['revision'])
        assert graph['bindings']['world']=='screen-edited'
        job=ws.submit_pipeline(applied['workspace_version'],bindings=graph['bindings'],compute_budget={
            'cpu_count':1,'rss_bytes':620000000,'wall_time_s':160,'cpu_time_s':158})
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
        print('Изменение Y с 4 до 3,5 м · пиковая доля кинетического момента',peaks)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase',choices=('submit','apply','verify'))
    parser.add_argument('fixture',type=Path)
    args=parser.parse_args()
    fixture=args.fixture.resolve()
    os.environ['APS_DATABASE_URL']=str(URL.create('sqlite',database=str(fixture/'data/system/jobs.sqlite')))
    case=json.loads((fixture/'queued.json').read_bytes())
    if args.phase=='verify':
        verify(fixture,case)
    else:
        submit(fixture,case,prepared=args.phase=='apply')
