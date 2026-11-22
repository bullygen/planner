"""Exercise a public scenario's editable world, workspace graph, job and saved plots in a temporary installation."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.worker import run_worker
from planner.client import RemotePlanner
from planner.storage.local_project_store import ProjectStore
from sqlalchemy import URL

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixture_api import api_session, credential


def submit(args, root, receipt):
    tutorial = runpy.run_path(str(args.source))
    manifest = tutorial['PROJECT_CODE']
    code = manifest['sections']['program']
    graph = code['graph_name']
    branch = 'observations'
    if args.soap_tables:
        target = root/'projects/model-inputs/models/soap/Files'
        target.mkdir(parents=True, exist_ok=True)
        for source in args.soap_tables.iterdir():
            if source.is_file() and not (target/source.name).exists():
                os.link(source, target/source.name)
    with api_session(args.fixture, *(['--resume'] if receipt.exists() else [])) as (url, session):
        result = session.post('/api/v1/projects', json={'title':args.title}).raise_for_status().json()
        pid, revision = result['project_id'], result['revision']
        with credential(session,pid,['read','edit','fork','run']) as token, RemotePlanner(
                url,project_id=pid,token=token,allow_insecure=True,timeout=45) as remote:
            remote.fork(revision,branch,request_key='branch')
            options = json.loads(args.options)
            if args.ephemeris:
                from planner.plugins.science.astrometry.ariadna_inputs import CATALOGUES
                import ariadna_data
                eop = args.eop or ariadna_data.catalogue_directory()/'EOPC04_14_IAU2000_62-now.cat'
                paths = {'ephemeris':args.ephemeris, 'eop':eop, **{key:eop.parent/key for key in CATALOGUES}}
                options['file_refs'] = {key:remote.upload_file(file, media_type=(
                    'application/octet-stream' if key=='ephemeris' else 'text/plain')).to_dict() for key,file in paths.items()}
            intent = tutorial['make_intent'](**options)
            world = tutorial['make_world'](intent)
            for obj in (intent,world):
                revision = remote.configure(branch,revision,obj.to_dict(),request_key='configuration-'+obj.name)['revision']
            ws = remote.open_workspace(branch,revision)
            files = ws.save_files(ws.state()['version'], {'main.py':args.source.read_text(),
                'aps-project.json':json.dumps(manifest)},request_key='code')
            assert ws.validate(files['version'],revision)['scope']=='selected_function_region'
            applied = ws.apply_workflow(files['version'],revision,graph,request_key='apply')
            accepted = remote.workflow(branch,graph,revision=applied['revision'])
            assert accepted['source_text']==args.source.read_text() and {'bind','program'} <= set(accepted['source_map'])
            bindings = {alias:item['entity'] for alias,item in code['inputs'].items()}
            assert bindings['world']==world.name
            job = ws.submit_pipeline(applied['workspace_version'],bindings=bindings,
                compute_budget={'cpu_count':1,'rss_bytes':620000000, 'wall_time_s':args.job_seconds,
                                'cpu_time_s':args.job_seconds-2},request_key='submit')
            receipt.write_text(json.dumps(job.to_dict() | {'branch':branch,'world':world.name,'graph':graph,
                'nodes':list(accepted['source_map']),'scenario':args.scenario,'workspace':ws.workspace_id}))
            print(job.to_dict())


def compare(args, root, receipt, case):
    local = json.loads(args.stages.read_bytes())
    pid, jid = case['project_id'],case['job_id']
    directory = root/'projects'/pid
    with api_session(args.fixture,'--resume') as (_,session):
        api=f'/api/v1/projects/{pid}/jobs/{jid}'
        steps = session.get(api+'/result',timeout=40).raise_for_status().json()['result']['data']['steps']
        assert set(steps)==set(case['nodes']),list(steps)
        assert all(row['status']=='COMPLETE' for row in steps.values()), {k:v.get('error') for k,v in steps.items()}
        items = json.loads((directory/'runs'/jid/'output-project.json').read_bytes())['items']
        def materialized(entity, field):
            ref=entity.get('payload_refs',{}).get(field)
            return json.loads((directory/ref['relative_path']).read_bytes()) if ref else entity[field]
        for step, key, field in [('check','plan','actions'),('execute','execution','executed_actions'),
                                  ('measure','measurements','records'),('estimate','estimate','metrics')]:
            actual=items[steps[step]['output']['name']]
            assert materialized(actual,field)==local[key][field], (step,field)
        catalog=session.get(api+'/calendar/series',params={'step':'check'},timeout=30).raise_for_status().json()['fields']
        case['fields']=[next(f['id'] for f in catalog if f['source']==source and f['id'].endswith(suffix))
                        for source,suffix in args.field]
        for field_id in case['fields']:
            for axis in ('az_rate_deg_s','el_rate_deg_s'):
                if not field_id.endswith('"'+axis+'"]'):
                    continue
                page=session.get(api+'/calendar/series',params={'step':'check','field':field_id,'line_context':'true'},
                                 timeout=30).raise_for_status().json()
                by_station={}
                for row in local['execution']['telemetry']:
                    for sample in row.get('axis_samples',[]):
                        by_station.setdefault(row['station_id'],set()).add((sample['time_s'],sample[axis]))
                assert len(page['groups'])==len(by_station)>0
                for group in page['groups']:
                    station=group['label'].split(' · ')[-1]
                    samples=by_station[station]
                    points={tuple(pt) for pt in group['points'] if pt[1] is not None}
                    assert points and points<=samples
                    for extremum in (min,max):
                        assert extremum(y for _,y in points)==extremum(y for _,y in samples)
                    print(station,axis,'deg/s',min(y for _,y in points),max(y for _,y in points),'plotted',len(points))
        receipt.write_text(json.dumps(case))
        print('Matched L2 actions, L3 execution, L4 records and metrics', local['estimate']['metrics'])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['submit','worker','compare','world','schedule'])
    parser.add_argument('fixture',type=Path)
    parser.add_argument('--source',type=Path)
    parser.add_argument('--title')
    parser.add_argument('--scenario',choices=['S01','S02','S03','S04','S05','S06','S07','S08','S09'])
    parser.add_argument('--soap-tables',type=Path)
    parser.add_argument('--ephemeris',type=Path)
    parser.add_argument('--eop',type=Path)
    parser.add_argument('--options',default='{}')
    parser.add_argument('--job-seconds',type=int,default=50)
    parser.add_argument('--stages',type=Path)
    parser.add_argument('--field',action='append',nargs=2,metavar=('SOURCE','ID_SUFFIX'))
    args=parser.parse_args()
    args.fixture=args.fixture.resolve()
    root=args.fixture/'data'
    # fixture_api's saved browser sessions use this DB in the private test installation.
    (root/'system').mkdir(parents=True,exist_ok=True)
    os.environ['APS_DATABASE_URL']=str(URL.create('sqlite',database=str(root/'system/jobs.sqlite')))
    receipt=args.fixture/'queued.json'
    if args.phase=='submit':
        if not args.source or not args.title or not args.scenario: parser.error('submit requires source, title, scenario')
        submit(args,root,receipt)
        return
    case=json.loads(receipt.read_text())
    if args.phase=='worker':
        jobs=JobManager(ProjectStore(root))
        if jobs.get(case['job_id'])['status']=='QUEUED':
            run_worker(root,once=True,job_id=case['job_id'],executor='offline-process')
        row=jobs.get(case['job_id'])
        assert row['status']=='COMPLETE',(row['status'],row.get('error'))
    elif args.phase=='compare':
        if not args.stages or not args.field: parser.error('compare requires stages and a published field')
        compare(args,root,receipt,case)
    else:
        with api_session(args.fixture,'--resume') as (url,_):
            subprocess.run(['build/tools/node-v26.13.1-linux-x64/bin/node',Path(__file__).with_name('scenario-screens.mjs'),
                            url,receipt,args.phase],check=True)


if __name__=='__main__':
    main()
