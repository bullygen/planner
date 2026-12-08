"""Exercise a preserved, real calendar source through the installed app one bounded phase at a time."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixture_api import api_session

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=('edit','worker-check','repair','worker-repair','accept'))
    parser.add_argument('fixture', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('job', help='JSON job receipt including project_id, job_id and revision')
    parser.add_argument('--branch', required=True)
    parser.add_argument('--suffix', action='store_true')
    parser.add_argument('--repair-start', type=float, help='Начало окна в секундах исходной программы')
    args = parser.parse_args()
    start = args.repair_start if args.repair_start is not None else (180. if args.suffix else 40.)
    directory = args.output.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    original = json.loads(Path(args.job).read_text())
    original = original.get('job', original)
    if args.phase.startswith('worker-'):
        from aps_app.jobs.worker import run_worker
        from aps_app.jobs.job_manager import JobManager
        from planner.storage.local_project_store import ProjectStore
        phase = args.phase.split('-')[1]
        job = json.loads((directory/(phase+'-job.json')).read_text())['job_id']
        root = args.fixture.resolve()/'data'
        manager = JobManager(ProjectStore(root))
        if manager.get(job)['status'] == 'QUEUED':
            run_worker(root, once=True, job_id=job)
        status = manager.get(job)
        if status['status'] != 'COMPLETE':
            raise RuntimeError((status['status'],status.get('error')))
        return
    with api_session(args.fixture.resolve(), '--resume') as (url, session):
        base = '/api/v1/projects/' + original['project_id']
        branch = base + '/branches/' + args.branch
        if args.phase == 'edit' and session.get(branch).status_code == 404:
            session.post(base+'/branches', json={'branch_id':args.branch,'revision':original['revision']}).raise_for_status()
        source = session.get(base+'/jobs/'+original['job_id']+'/calendar', params={'step':'check'}).raise_for_status().json()
        scans = sorted(source['actions'], key=lambda action: action['start_s'])
        assert len(scans) == 8 and len({a['id'] for a in scans}) == 8
        landmarks = [{key:a[key] for key in ('id','start_s','duration_s')} for a in (scans[0],scans[1],scans[-1])]
        subprocess.run(['build/tools/node-v26.13.1-linux-x64/bin/node',Path(__file__).with_suffix('.mjs'),
            args.phase,url,directory,original['project_id'],args.branch,original['job_id'],json.dumps(landmarks),str(start),
            *(['--suffix'] if args.suffix else [])],check=True)
        if args.phase == 'accept':
            state = session.get(branch).raise_for_status().json()
            plan = state['project']['items']['calendar-accepted']
            before = source
            first, second, last = [a['id'] for a in landmarks]
            actual = {a['name']:(a['start_s'],a['duration_s'], a['goal_id'], a['resources']) for a in plan['actions']}
            assert plan['status']=='FEASIBLE' and len(actual)==8
            assert next(a['locked'] for a in plan['actions'] if a['name']==last)
            fixed = {first,last} if args.suffix else {a['id'] for a in before['actions'] if a['id'] != first}
            assert all(actual[a['id']]==(a['start_s'],a['duration_s'],a['goal'],a['resources']) for a in before['actions'] if a['id'] in fixed)
            target = second if args.suffix else first
            if not args.suffix:
                gestures = json.loads((directory/'gestures.json').read_bytes())
                assert gestures['source_start_s'] == landmarks[0]['start_s']
            checked = json.loads((directory/'check-job.json').read_text())['job_id']
            repaired = json.loads((directory/'repair-job.json').read_text())['job_id']
            assert plan['provenance']['calendar_overlay']['source']['job']==repaired
            diagnostics = session.get(base+'/jobs/'+checked+'/calendar').raise_for_status().json()
            assert any(v['code']=='1634_WINDOW' and target in v['activity_ids'] for v in diagnostics['violations'])
            report = {'project':original['project_id'],'branch':args.branch,'revision':state['revision'],'source':before['source'],
                      'check':checked,'repair':repaired,'violation':'WINDOW','status':plan['status'],'actions':len(actual),
                      'fixed_others':len(fixed),'repaired_start_s':actual[target][0],
                      'recalculate':plan['provenance']['calendar_overlay'].get('recalculate',[]),
                      'search_window_s':plan['diagnostics'].get('search_window_s'),
                      'source_untouched':True,'target_server':False}
            assert report['search_window_s'] == [start, 1280. if args.suffix else 145.]
            assert {row['step'] for row in report['recalculate']} == {'execute','measure','estimate'}
            (directory/'receipt.json').write_text(json.dumps(report,indent=2))

if __name__ == '__main__':
    main()
