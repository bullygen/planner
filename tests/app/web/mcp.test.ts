import test from 'node:test';
import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {mkdtempSync,writeFileSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import * as mcp from '../../../src/app/web/src/knowledge/mcp.ts';

const url="https://aps.example.org:8443/group/it's-aps/mcp/";
const token='only-a-test-string';

test('Desktop uses the server address including its reverse proxy prefix and a single Authorization header',()=>{
  Object.assign(globalThis,{window:{location:{origin:'https://aps.example.org:8443'}}});
  try {
    const settings=mcp.desktopSettings(token,url);
    assert.equal(settings.url,url);
    assert.equal(settings.header,'Bearer '+token);
    assert.equal(settings.config,'[mcp_servers.aps]\nurl = '+JSON.stringify(url)+'\nhttp_headers = { Authorization = "Bearer '+token+'" }\n');
  } finally {Reflect.deleteProperty(globalThis,'window');}
});

test('All four clients start with one read-only prompt',()=>{
  assert.equal(mcp.firstPrompt,'Вызови get_context в APS. Покажи доступные проекты и мои права. Если проект уже выбран, назови его ветвь и ревизию. Ничего не изменяй.');
});

test('Claude receives the actual token only in its environment, including with a quote in the public URL',()=>{
  const shell=mcp.claudeCommand(url,'bash');
  const dir=mkdtempSync(join(tmpdir(),'aps-command-'));
  try{
    const invoke=()=>spawnSync('/bin/bash',['-c',shell],{input:token+'\n',encoding:'utf8',env:{PATH:dir+':/bin'},cwd:dir});
    const missing=invoke();
    assert.equal(missing.status,127);
    assert.match(missing.stderr,/claude/);
    writeFileSync(join(dir,'claude'),'#!/bin/sh\n[ "$APS_MCP_TOKEN" = "'+token+'" ] && [ "$1" = "--mcp-config" ] && [ "$#" = "2" ] || exit 7\nprintf %s "$2"\n',{mode:0o700});
    const result=invoke();
    assert.equal(result.status,0,result.stderr);
    assert.ok(!result.stdout.includes(token));
    assert.deepEqual(JSON.parse(result.stdout),{mcpServers:{aps:{type:'http',url,headers:{Authorization:'Bearer ${APS_MCP_TOKEN}'}}}});
    const pwsh=mcp.claudeCommand(url,'powershell');
    assert.match(pwsh,/it''s-aps/);
    assert.match(pwsh,/Get-Command claude/);
    assert.match(pwsh,/Read-Host .*?-AsSecureString/);
    assert.ok(pwsh.includes('Bearer ${APS_MCP_TOKEN}'));
    assert.match(pwsh,/finally.*\$env:APS_MCP_TOKEN=\$previous/);
    for(const cmd of [shell,pwsh])assert.ok(!cmd.includes(token)&&!cmd.includes('.mcp.json'));
  }finally{rmSync(dir,{recursive:true,force:true});}
});

test('Browser reachability is only the unauthenticated Bearer challenge', async t=>{
  const fetch=t.mock.method(globalThis,'fetch',async()=>new Response(null,{status:401,headers:{'WWW-Authenticate':'Bearer resource_metadata="https://aps.example.org/.well-known/oauth-protected-resource"'}}));
  await mcp.checkRoute(url);
  assert.equal(fetch.mock.callCount(),1);
  const [address,options]=fetch.mock.calls[0].arguments;
  assert.equal(address,url);
  assert.equal(options.credentials,'omit');
  assert.equal(options.redirect,'error');
  assert.equal(options.method,'POST');
  assert.ok(!options.body&&!options.headers);
  for (const status of [200,401,403]) {
    fetch.mock.mockImplementation(async()=>new Response(null,{status}));
    await assert.rejects(mcp.checkRoute(url));
  }
});
test('Display links require an unambiguous APS object and never accept a host path or another destination',()=>{
  const link='project_id=aps_test&branch_id=work&revision=abc&view=';
  for(const entry of ['graph','ide&workspace_id=w&path=world.py&commit=c','document&document_id=docs%2Fplanner%2FTUTORIALS.md',
    'document&path=note.md&commit=c','gantt&run_id=r&step=run&variant=2','queue','queue&run_id=r','table&run_id=r','analysis&run_id=r&workspace_id=w']){
    const result=mcp.displayTarget('#'+link+entry);
    assert.deepEqual(result,Object.fromEntries(new URLSearchParams(link+entry)));
  }
  for(const invalid of ['graph&extra=1','https://example.com','document&path=..%2Ffile&commit=f','ide&workspace_id=..',
    'graph&project_id=other','table','table&run_id=r&step=a','queue&run_id=..%2Fother','document&document_id=file&path=anything&commit=c','gantt&run_id=..']){
    assert.equal(mcp.displayTarget('#'+link+invalid),null);
  }
  assert.equal(mcp.displayTarget('#oauth=stay'),undefined);
  assert.equal(mcp.displayTarget(''),undefined);
});
