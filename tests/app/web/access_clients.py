"""Compare one project revision across browser sessions, HTTP, planner and an MCP client."""
import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
import subprocess
import sys

import httpx
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from planner.client import RemoteError, RemotePlanner, WorkspaceHandle

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixture_api import api_session, credential


@asynccontextmanager
async def mcp_session(url, token):
    async with httpx2.AsyncClient(headers={'Authorization': 'Bearer ' + token}, trust_env=False) as http:
        async with streamable_http_client(url + '/mcp/', http_client=http) as (reader, writer):
            async with ClientSession(reader, writer, read_timeout_seconds=8) as client:
                await client.initialize()
                yield client


async def compare_readers(url, member, project, revision, workspace, *, full):
    base = '/api/v1/projects/' + project
    branch = 'access-check'
    direct = member.get(base + '/branches/' + branch, params={'revision': revision}).raise_for_status().json()
    expected = direct['project']['items']['receiver']
    if full:
        assert expected['data']=={'duration_s':25, 'band':'X'}
    else:
        assert direct['project']=={'items':{'receiver':{'data':{'duration_s':25}}}}
    with credential(member, project, ['read']) as sdk_token, credential(
            member, project, ['read'], mcp=True) as mcp_token:
        with RemotePlanner(url, project_id=project, token=sdk_token, allow_insecure=True) as remote:
            remote_view=remote.revision(branch, revision=revision)
            assert remote_view['project']==direct['project']
            publication=member.get(base+'/published/'+revision).raise_for_status().json()
            assert remote.published_revision(revision)==publication and publication['project']==direct['project']
            async with mcp_session(url,mcp_token) as mcp:
                current = await mcp.call_tool('get_context', {'branch_id':branch})
                assert not current.is_error
                context = current.structured_content['data']
                assert context['revision'] == revision
                listed = await mcp.call_tool('search', {'ref':context['branch_ref'], 'op':'search.objects.v1',
                    'query':'', 'args':{'revision':revision}})
                assert not listed.is_error, listed.content
                assert listed.structured_content['data']['access']==remote_view['access']
                published=await mcp.call_tool('read', {'ref':context['project_ref'], 'op':'read.snapshot.v1','args':{'revision':revision}})
                assert not published.is_error and json.loads(published.structured_content['data']['content'])==publication
                assert {row['name'] for row in listed.structured_content['data']['objects']}==set(direct['project']['items'])
                obj = await mcp.call_tool('read', {'ref':context['branch_ref'], 'op':'read.object.v1',
                    'args':{'revision':revision, 'object_name':'receiver'}})
                assert not obj.is_error and json.loads(obj.structured_content['data']['content'])==expected
                ref=context.get('workspace_ref') or context['project_ref']+'/workspace/'+workspace
                file = await mcp.call_tool('read', {'ref':ref,'op':'read.file.v1','args':{'path':'notes.py'}})
                if full:
                    assert not file.is_error
                    sdk_file = WorkspaceHandle(remote,workspace,branch).read_file('notes.py')
                    direct_file = member.get(base+'/workspaces/'+workspace+'/file',params={'path':'notes.py'}).raise_for_status().json()
                    assert file.structured_content['data']['content']==sdk_file['text']==direct_file['text']=='# Receiver notes\n'
                    assert remote.inputs()['inputs']==member.get(base+'/inputs').raise_for_status().json()['inputs']
                else:
                    assert file.is_error and '0942_PROJECT_FORBIDDEN' in str(file.content)
                    assert member.get(base+'/inputs').status_code==403
                    try:
                        remote.inputs()
                    except RemoteError as error:
                        assert error.code=='0942_PROJECT_FORBIDDEN'
                    else:
                        raise AssertionError('Full-project file access requires full read')


def verify(directory):
    directory.mkdir(parents=True, exist_ok=False)
    with api_session(directory) as (url,owner), httpx.Client(base_url=url,trust_env=False) as member:
        login=member.post('/api/session/login',json={'username':'route-other','password':'bounded-browser-route-password'})
        member.headers['x-csrf-token']=login.raise_for_status().json()['csrf_token']
        created=owner.post('/api/v1/projects',json={'title':'Измерения приёмника'}).raise_for_status().json()
        project=created['project_id']; base='/api/v1/projects/'+project; branch='access-check'
        member_url=base+'/members/route-other'
        with credential(owner,project,['read','edit','fork']) as token, RemotePlanner(
                url,project_id=project,token=token,allow_insecure=True) as remote:
            remote.fork(created['revision'],branch)
            revision=remote.configure(branch,created['revision'],{'type':'DataProduct','name':'receiver',
                'format_id':'receiver-settings','data':{'duration_s':25,'band':'X'}})['revision']
            source=directory/'calibration.csv'
            source.write_text('frequency_hz,gain\n1000000,1\n')
            remote.upload_file(source, media_type='text/csv')
        owner.put(base+'/visibility',json={'revision':revision,'version':0}).raise_for_status()
        owner.put(member_url,json={'role':'editor'}).raise_for_status()
        with credential(member,project,['read','edit','fork']) as token, RemotePlanner(
                url,project_id=project,token=token,allow_insecure=True) as remote:
            remote.fork(revision,'receiver-notes')
            ws=remote.open_workspace(branch,revision)
            ws.save_files(ws.state()['version'],{'notes.py':'# Receiver notes\n'},request_key='note')
        asyncio.run(compare_readers(url,member,project,revision,ws.workspace_id,full=True))
        with credential(member,project,['read']) as first, credential(member,project,['read'],mcp=True) as second:
            # The browser applies the field grant while another tab has the file list open.
            node=Path('build/tools/node-v26.13.1-linux-x64/bin/node')
            subprocess.run([node,Path(__file__).with_suffix('.mjs'),url,project],check=True)
            for old,address in [(first,base+'/branches/'+branch),(second,'/mcp/')]:
                with httpx.Client(base_url=url,headers={'Authorization':'Bearer '+old},trust_env=False) as previous:
                    assert previous.get(address).status_code==401
        asyncio.run(compare_readers(url,member,project,revision,ws.workspace_id,full=False))
        owner.put(base+'/visibility',json={'revision':None,'version':1}).raise_for_status()
        assert not member.get('/api/v1/public-projects').raise_for_status().json()['projects']
        async def check_unpublished(token):
            async with mcp_session(url,token) as client:
                current=await client.call_tool('get_context',{'branch_id':branch})
                reply=await client.call_tool('read', {'ref':current.structured_content['data']['project_ref'],
                    'op':'read.snapshot.v1','args':{'revision':revision}})
                assert reply.is_error and '0945_PROJECT_NOT_FOUND' in str(reply.content)
        with credential(member,project,['read'],mcp=True) as mcp_token:
            asyncio.run(check_unpublished(mcp_token))
        with credential(member,project,['read']) as old:
            with RemotePlanner(url,project_id=project,token=old,allow_insecure=True) as limited:
                try:
                    limited.published_revision(revision)
                except RemoteError as error:
                    assert error.code=='0945_PROJECT_NOT_FOUND'
                else:
                    raise AssertionError('The selected revision is no longer published')
            owner.delete(member_url).raise_for_status()
            assert member.get(base+'/branches/'+branch).status_code==404
            with RemotePlanner(url,project_id=project,token=old,allow_insecure=True) as revoked:
                try:
                    revoked.revision(branch)
                except RemoteError as error:
                    assert error.details['status_code']==401
                else:
                    raise AssertionError('Membership removal must revoke project credentials')
        print('One immutable revision matched in HTTP, RemotePlanner and MCP; full and partial roles, files and revocation verified.')


if __name__=='__main__':
    verify(Path(sys.argv[1]).resolve())
