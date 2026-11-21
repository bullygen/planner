"""Read and edit a real published plan with the native Codex client and installed SDK."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE),str(HERE.parent/'web')]
from codex_client import native_client
from fixture_api import api_session, credential
from planner.client import RemotePlanner


async def execute(url, token, client_path, branch, base, job):
    async with native_client(client_path, url+'/mcp/', token) as (_, client):
        async def call(name, **payload):
            row=await client({'method':'tools/call','name':name,'arguments':payload})
            if row.get('isError'):
                raise RuntimeError(str(row['content']))
            return row['structuredContent']
        outputs=await call('get_run',job_id=job,calendar='outputs')
        assert any(row['step']=='check' for row in outputs['outputs'])
        page=await call('get_run',job_id=job,calendar='window',step='check',start_s=0,end_s=100,limit=1)
        assert [a['id'] for a in page['actions']]==['scan-a']
        source=page['source']
        result=await call('propose_patch',branch_id=branch,base_revision=base,request_key='verified-calendar',
                          entity={'type':'ScheduleCandidate','name':'agent-placement','from_run':source,
                                  'changes':[{'action_id':'scan-a','patch':{'start_s':60.}}]})
        assert result['status']=='accepted'
        return source,result


def main(args):
    case=json.loads(args.source.read_text());original=case['source']; project=case['project']
    with api_session(args.fixture,'--resume') as (url,session):
        with credential(session,project,['read','fork','edit']) as sdk:
            with RemotePlanner(url,project_id=project,token=sdk,allow_insecure=True) as remote:
                remote.fork(original['revision'],args.branch,request_key='calendar-agent-branch')
                handle=remote.job(original['job'])
                assert handle.calendar_outputs()['revision']==original['revision']
                page=handle.calendar(step='check',start_s=0,end_s=100,limit=1)
                assert page['source']==original
        with credential(session,project,['read','edit'],audience='aps-mcp-v1',agent_id='codex-calendar') as token:
            source,changed=asyncio.run(execute(url,token,args.client,args.branch,original['revision'],original['job']))
        with credential(session,project,['read','edit']) as sdk:
            with RemotePlanner(url,project_id=project,token=sdk,allow_insecure=True) as remote:
                state=remote.revision(args.branch)['project']['items']['agent-placement']
                assert state['status']=='DRAFT' and state['actions'][0]['start_s']==60
                nextver=remote.revise_calendar(args.branch,changed['revision'],original['job'],'sdk-placement',
                    [{'action_id':'scan-a','patch':{'start_s':65.}}],step='check',request_key='sdk-calendar-version')
                assert nextver['status']=='accepted'
                assert remote.revision(args.branch)['project']['items']['sdk-placement']['actions'][0]['start_s']==65
        args.output.write_text(json.dumps({'source':source,'mcp_revision':changed['revision'],'sdk_revision':nextver['revision'],
                'same_source_projection':True,'observed_start_s':[60,65],'native_mcp_client':True,'target_server':False},indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('fixture','source','output','client'):
        parser.add_argument('--'+key,type=Path,required=True)
    parser.add_argument('--branch',required=True)
    main(parser.parse_args())
