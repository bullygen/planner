"""Exercise provider replacements in one project using installed providers and the shared queue."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixture_api import api_session


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def example(kind):
    if kind == 'joint':
        from mujoco_planner_example import example_intent
        return example_intent()
    if kind in ('spectrum', 'invalid'):
        from scipy_spectrum_example import example_intent
        intent = example_intent(science=True)
        if kind == 'invalid':
            intent.scenario.config['external_spectrum']['bandwidth_hz'] = -1
        return intent
    from scipy_scheduler_example import example_intent
    intent = example_intent()
    if kind == 'gds':
        intent.scenario.profile.scheduler = 'gds'
    return intent


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('phase', choices=('submit','work','catalogue','browser'))
parser.add_argument('fixture',type=Path)
parser.add_argument('baseline',type=Path)
parser.add_argument('out',type=Path)
parser.add_argument('kind',nargs='?',choices=('gds','assignment','joint','spectrum','invalid','science','engines'))
args=parser.parse_args()
args.out.mkdir(parents=True,exist_ok=True)
baseline=json.loads(args.baseline.read_text())
receipt=args.out/(str(args.kind)+'.json')
if args.phase == 'work':
    from planner.storage.local_project_store import ProjectStore
    from aps_app.jobs.worker import run_worker
    from aps_app.jobs.job_manager import JobManager
    case=json.loads(receipt.read_text())
    store=ProjectStore(args.fixture/'data')
    manager=JobManager(store)
    if manager.get(case['job_id'])['status']=='QUEUED':
        run_worker(args.fixture/'data',once=True,job_id=case['job_id'])
    job=manager.get(case['job_id'])
    if job['status'] != ('FAILED' if args.kind=='invalid' else 'COMPLETE'):
        raise RuntimeError((job['status'],job.get('error')))
    dump(args.out/(args.kind+'-worker.json'),{'job':case['job_id'],'status':job['status'],'error':job.get('error')})
    sys.exit()
with api_session(args.fixture,'--resume') as (url,s):
    base='/api/v1/projects/'+baseline['project']
    branch=base+'/branches/'+baseline['branch']
    if args.phase=='submit':
        if receipt.exists():
            raise ValueError('Job already recorded')
        intent=example(args.kind)
        intent.name='Проверка смены модели '+args.kind
        rev=s.get(branch).raise_for_status().json()['revision']
        rev=s.post(branch+'/configure',json={'base_revision':rev,'entity':intent.to_dict()}).raise_for_status().json()['revision']
        budget={'cpu_count':1,'cpu_time_s':42,'rss_bytes':536870912,'wall_time_s':48}
        job=s.post(branch+'/jobs',json={'revision':rev,'operation':'evaluate','object_name':intent.name,
                 'attributes':{'compute_budget':budget}},headers={'Idempotency-Key':'calendar-change-'+args.kind}).raise_for_status().json()
        dump(receipt,{'project':baseline['project'],'branch':baseline['branch'],'revision':rev,'job_id':job['job_id'],'profile':intent.scenario.profile.to_dict()})
    elif args.phase=='catalogue':
        from planner.storage.local_project_store import ProjectStore
        store=ProjectStore(args.fixture/'data')
        project=store.open(baseline['project'])
        report={}
        for kind in ('eop','spectrum','gds','assignment','joint','invalid'):
            case=baseline if kind=='eop' else json.loads((args.out/(kind+'.json')).read_text())
            job=base+'/jobs/'+case['job_id']
            phase=s.get(job).raise_for_status().json()
            row={'job_id':case['job_id'],'status':phase['status'],'revision':case['revision']}
            if phase['status']=='COMPLETE':
                params={'step':'check'} if kind=='eop' else {}
                cal=s.get(job+'/calendar',params=params,timeout=25).raise_for_status().json()
                fields=s.get(job+'/calendar/series',params=params,timeout=25).raise_for_status().json()['fields']
                row.update(actions=len(cal['actions']),origin=cal['solver_origin'],fields=fields)
                manifest=project.get_item(case['job_id'])
                outputs=[]
                for ref in manifest.provenance.get('outputs',[]):
                    ob=project.get_item(ref['name'])
                    if ob.fingerprint()!=ref['fingerprint']:raise ValueError('Changed output')
                    outputs.append({'type':type(ob).__name__,'name':ob.name,'module':ob.provenance.get('module'),
                          'engine':(ob.provenance.get('engine') or {}).get('plugin_id'),
                          'records':len(ob.records) if hasattr(ob,'records') else None})
                    if kind in ('eop','spectrum') and type(ob).__name__=='SyntheticDataset':
                        coordinate,field=('time_s','observed_delay_s') if kind=='eop' else ('start_s','flux_jy')
                        row['measurements']=[[r[coordinate],r[field]] for r in ob.records]
                    if type(ob).__name__=='ScienceEvaluation':
                        row['inference']={'engine':outputs[-1]['engine'],'metrics':ob.metrics}
                row['outputs']=outputs
            else:
                row['error']=phase.get('error')
            report[kind]=row
        dump(args.out/'catalogue.json',report)
    else:
        subprocess.run(['build/tools/node-v26.13.1-linux-x64/bin/node','tests/app/web/calendar-model-change.mjs',
                        url,args.out,baseline['project'],baseline['branch'],args.kind or 'science'],check=True)
