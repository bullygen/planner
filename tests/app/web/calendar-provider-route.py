"""Run two independently installed tutorials through the usual queue and calendar."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from fixture_api import api_session

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('phase',choices=['submit','worker','browser'])
parser.add_argument('case',choices=['scipy','mujoco'])
parser.add_argument('fixture',type=Path)
parser.add_argument('out',type=Path)
args=parser.parse_args()
args.out.mkdir(parents=True,exist_ok=True)
receipt=args.out/(args.case+'-job.json')
if args.phase=='worker':
    from aps_app.jobs.job_manager import JobManager
    from aps_app.jobs.worker import run_worker
    from planner.storage.local_project_store import ProjectStore
    jid=json.loads(receipt.read_text())['job_id']
    root=args.fixture/'data';manager=JobManager(ProjectStore(root))
    if manager.get(jid)['status']=='QUEUED':
        run_worker(root,once=True,job_id=jid)
    state=manager.get(jid)
    if state['status']!='COMPLETE':
        raise RuntimeError((state['status'],state.get('error')))
else:
    with api_session(args.fixture,'--resume') as (url,session):
        if args.phase=='submit':
            if args.case=='scipy':
                from scipy_scheduler_example import example_intent
            else:
                from mujoco_planner_example import example_intent
            intent=example_intent()
            branch='models'
            other=args.out/'scipy-job.json'
            if args.case=='mujoco' and other.is_file():
                project={'project_id':json.loads(other.read_text())['project']}
                base='/api/v1/projects/'+project['project_id']+'/branches'
                project['revision']=session.get(base+'/'+branch).raise_for_status().json()['revision']
            else:
                project=session.post('/api/v1/projects',json={'title':'Смена моделей в календаре'}).raise_for_status().json()
                base='/api/v1/projects/'+project['project_id']+'/branches'
                session.post(base,json={'branch_id':branch,'revision':project['revision']}).raise_for_status()
            rev=session.post(base+'/'+branch+'/configure',json={'base_revision':project['revision'],'entity':intent.to_dict()}).raise_for_status().json()['revision']
            budget={'cpu_count':1,'cpu_time_s':40,'rss_bytes':536870912,'wall_time_s':45}
            job=session.post(base+'/'+branch+'/jobs',json={'revision':rev,'operation':'evaluate','object_name':intent.name,
                      'attributes':{'compute_budget':budget}},headers={'Idempotency-Key':'inspect-calendar-'+args.case}).raise_for_status().json()
            receipt.write_text(json.dumps({**job,'project':project['project_id'],'branch':branch,'scheduler':intent.scenario.profile.scheduler,
                'twin':intent.scenario.profile.twin,'revision':rev},indent=2)+'\n')
        else:
            case=json.loads(receipt.read_text())
            address='/api/v1/projects/'+case['project']+'/jobs/'+case['job_id']+'/calendar'
            plan=session.get(address).raise_for_status().json()
            fields=session.get(address+'/series').raise_for_status().json()['fields']
            assert plan['actions'] and fields
            execution=next(f for f in fields if f['source'].startswith('Исполнение') and f.get('kind','number')=='number')
            details=session.get(address+'/solver',params={'section':'rules'}).raise_for_status().json()
            assert details['input_goals']
            evidence={'case':case,'series':execution,'fields':len(fields),'actions':len(plan['actions']),
                      'origin':plan['solver_origin'],'first':plan['actions'][0]['id']}
            (args.out/(args.case+'-calendar.json')).write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n')
            subprocess.run(['build/tools/node-v26.13.1-linux-x64/bin/node','tests/app/web/calendar-provider-route.mjs',url,
                            args.out,args.case],check=True)
