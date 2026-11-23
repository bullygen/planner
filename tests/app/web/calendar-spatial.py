"""Capture published Earth-fixed map and orbital views in the installed app."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from fixture_api import api_session
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('layer',choices=('map','orbit'))
parser.add_argument('fixture',type=Path)
parser.add_argument('job',type=Path)
parser.add_argument('out',type=Path)
a=parser.parse_args()
case=json.loads(a.job.read_text())
a.out.mkdir(exist_ok=True,parents=True)
with api_session(a.fixture,'--resume') as (url,s):
    api=f"/api/v1/projects/{case['project']}/jobs/{case['job_id']}/calendar"
    params={'step':'check'} if a.layer=='map' else {}
    selection = {}
    moment = 3.
    if a.layer=='map':
        calendar = s.get(api,params=params,timeout=20).raise_for_status().json()
        scans = sorted(calendar['actions'],key=lambda row:row['start_s'])
        assert len(scans)==8
        moment = scans[0]['start_s'] + scans[0]['duration_s']/2
        selection = {'id':scans[5]['id'],'time':scans[5]['start_s']}
    data=s.get(api+'/spatial',params={**params,'layer':a.layer,'time_s':moment},timeout=20).raise_for_status().json()
    if a.layer=='map':
        assert len(data['stations'])==3 and all(st['active']==[scans[0]['id']] for st in data['stations'])
    else:
        track,=data['tracks']
        assert track['source_frame']=='GCRF' and track['unit']=='m' and track['cursor_sample_s']==3
        times=[row['t'] for row in track['samples']]
        assert len(times)>=6 and times==list(range(len(times)))
    (a.out/(a.layer+'-api.json')).write_text(json.dumps(data,indent=2,ensure_ascii=False)+'\n')
    subprocess.run(['build/tools/node-v26.13.1-linux-x64/bin/node',Path(__file__).with_suffix('.mjs'),url,a.layer,a.job,a.out,json.dumps(selection)],check=True)
