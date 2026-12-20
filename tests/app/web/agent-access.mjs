// Browser checks of the APS access panel and explicit handoff to an external client.
import {spawnSync} from 'node:child_process';
import {createHash,randomBytes} from 'node:crypto';
import {mkdir,readFile,writeFile} from 'node:fs/promises';
import {resolve,sep,join} from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {startServer} from './browser-server.mjs';
import {readJson} from './browser-read.mjs';

const [python,executable,output,stage='all']=process.argv.slice(2);
await mkdir(output,{recursive:true});
const issuer='https://aps.example',callback='https://webui.example/oauth/clients/mcp:aps/callback';
const clientSecret=randomBytes(32).toString('hex');
if(stage==='layout')process.env.APS_PUBLIC_URL='https://aps.invalid/'+'p'.repeat(260);
if(stage==='oauth')Object.assign(process.env,{APS_PUBLIC_URL:issuer,APS_OAUTH_CALLBACK:callback,
  APS_OAUTH_CLIENT_ID:'aps',APS_OAUTH_CLIENT_SECRET:clientSecret});
const receipt=join(output,'tutorial-run.json');
const calendar=stage==='gantt'?JSON.parse(await readFile(join(output,'compiled-job.json'),'utf8')):null;
const previous=calendar?{...calendar,project_id:calendar.project,branch_id:calendar.branch}
  :stage==='runs'?JSON.parse(await readFile(receipt,'utf8')):null;
const host=startServer(python,output,previous?['--no-worker','--resume']:['--no-worker']);
const errors=[];
const modes=['Codex Desktop','Claude Code','Open WebUI','Другой MCP-клиент'];
const button=(node,name)=>node.getByRole('button',{name,exact:true});
const prompt='Вызови get_context в APS. Покажи доступные проекты и мои права. Если проект уже выбран, назови его ветвь и ревизию. Ничего не изменяй.';
let browser;
try {
  const url=await host.ready();
  browser=await chromium.launch({args:['--disable-dev-shm-usage']});
  const context=await browser.newContext({viewport:{width:1366,height:768},permissions:['clipboard-read','clipboard-write']});
  const page=await context.newPage();
  const dist=process.env.APS_WEB_DIST;
  if(dist&&new URL(url).hostname==='127.0.0.1')await context.route(url+'/workbench/**',route=>{
    const file=resolve(dist,new URL(route.request().url()).pathname.slice('/workbench/'.length)||'index.html');
    return file.startsWith(resolve(dist)+sep)?route.fulfill({path:file}):route.abort();
  });
  page.on('pageerror',error=>errors.push(error.name));
  page.on('request',req=>{
    if(req.url().includes('/agents/')||new URL(req.url()).port==='11434')errors.push('Unexpected model request');
  });
  page.setDefaultTimeout(7500);
  const home=url+'/workbench/';
  await page.goto(home);
  await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
  await button(page,'Войти').click();
  const quick=button(page,'Codex Desktop');
  const dialog=page.getByRole('dialog',{name:'Codex Desktop'});
  const tab=page.getByRole('tab',{name:'Агент',exact:true});
  const panel=page.getByRole('tabpanel',{name:'Агент',exact:true});
  const select=node=>node.getByLabel('Способ подключения');
  const clipboard=()=>page.evaluate(()=>navigator.clipboard.readText());
  const post=path=>page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith(path));
  const mcp=async(token,params)=>{
    const response=await fetch(url+'/mcp/',{method:'POST',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json',
      Accept:'application/json, text/event-stream','MCP-Protocol-Version':'2025-11-25'},
      body:JSON.stringify({jsonrpc:'2.0',id:1,method:params?'tools/call':'tools/list',params:params||{}})});
    if(!response.ok)return {status:response.status};
    return (await response.json()).result;
  };
  const connection=(node,id)=>node.locator('li').filter({hasText:id});
  const showList=async node=>{
    const summary=node.locator('summary').filter({hasText:'Мои подключения'});
    if(!await button(node,'Обновить список').isVisible())await summary.click();
    await button(node,'Обновить список').click();
  };
  async function revoke(node,id){
    const row=connection(node,id);
    await button(row,'Отозвать доступ').click();
    await expect(row).toHaveCount(0);
  }
  const run=name=>stage==='all'||stage===name;
  if(run('clients')){
    await quick.click();
    await expect(select(dialog).locator('option')).toHaveText(modes);
    await expect(select(dialog)).toHaveValue('codex-desktop');
    await expect(dialog.getByLabel('Действия',{exact:true})).toHaveValue('read');
    await page.keyboard.press('Escape');
    await expect(quick).toBeFocused();
  }
  async function example(){
    await button(page,'Открыть учебный пример').click();
    const creating=post('/api/v1/projects');
    await page.getByRole('dialog').getByRole('button',{name:/^S02\./}).click();
    const result=await (await creating).json();
    await expect(page.locator('.world-node-component').first()).toBeVisible({timeout:17000});
    return result;
  }
  await expect(quick).toBeVisible();
  const {project_id,branch_id,revision}=previous??await example();
  const root='/api/v1/projects/'+project_id;
  if(run('clients')){
    await tab.click();
    await expect(panel.locator('.window-close')).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(select(panel)).toBeFocused();
    await expect(select(panel).locator('option')).toHaveText(modes);
    for(const [index,value] of ['codex-desktop','claude-code','open-webui','other'].entries()){
      await select(panel).selectOption(value);
      await expect(panel.getByLabel('Действия',{exact:true})).toHaveValue('read');
      await expect(panel.getByLabel('Терминал',{exact:true})).toHaveCount(value==='claude-code'?1:0);
      await expect(panel.getByLabel('Вопрос модели')).toHaveCount(0);
      await expect(panel.getByLabel('Модель Ollama')).toHaveCount(0);
      for(const width of [1366,1920]){
        await page.setViewportSize({width,height:width===1366?768:1080});
        await expect(panel).toHaveCSS('width','450px');
        await page.screenshot({path:join(output,value+'-'+width+'.png')});
        expect(await panel.locator('.agent-access').evaluate(el=>el.scrollWidth-el.clientWidth)).toBe(0);
      }
    }
    await page.keyboard.press('Escape');
    await expect(tab).toBeFocused();
  }
  if(stage==='layout'){
    // A long reverse-proxy prefix, a maximum-length name and the closed network diagnostic.
    await context.route('https://aps.invalid/**',route=>route.abort());
    await tab.click();
    const name='Connection'.repeat(8);
    await panel.getByLabel('Имя подключения').fill(name);
    const issue=post('/tokens/mcp');
    await button(panel,'Создать подключение').click();
    const device=await (await issue).json();
    expect(device.name===name).toBe(true);
    await showList(panel);
    await expect(connection(panel,device.id)).toContainText(name);
    const remote=await context.newCDPSession(page);
    for(const mode of ['codex-desktop','claude-code','open-webui','other']){
      await select(panel).selectOption(mode);
      if(mode==='claude-code')await button(panel,'Показать команду').click();
      if(mode==='other')await panel.getByLabel('Действия',{exact:true}).selectOption('custom');
      for(const row of await panel.locator('details').all())if(!await row.evaluate(el=>el.open))await row.locator('summary').click();
      await button(panel,'Проверить адрес MCP').click();
      await expect(panel.getByText('Проверьте сеть и сертификат сервера APS.')).toBeVisible();
      await button(panel,'Скопировать адрес').click();
      expect(await clipboard()).toBe(process.env.APS_PUBLIC_URL+'/mcp/');
      for(const [width,height,ratio] of [[1366,768,1],[1366,768,1.25],[1920,1080,1],[1920,1080,1.25]]){
        await remote.send('Emulation.setDeviceMetricsOverride',{width:Math.ceil(width/ratio),height:Math.ceil(height/ratio),
          deviceScaleFactor:ratio,mobile:false});
        await page.evaluate(async()=>{await document.fonts.ready;await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))});
        const overflow=await panel.evaluate(el=>[el,...el.querySelectorAll('.agent-access,fieldset,label,button,summary,li,details')]
          .filter(v=>v.clientWidth&&v.scrollWidth>v.clientWidth+1).map(v=>v.tagName+'.'+v.className));
        expect(overflow,mode+' '+width+' '+ratio).toEqual([]);
        expect((await page.content()).includes(device.token)).toBe(false);
      }
    }
    await revoke(panel,device.id);
    await page.keyboard.press('Escape');
    await expect(tab).toBeFocused();
  }
  if(run('access')){
    await tab.click();
    await expect(panel.getByLabel('Область доступа')).toBeVisible();
    await expect(panel.getByLabel('Действия',{exact:true})).toHaveValue('read');
    await expect(button(panel,'Создать подключение')).toBeEnabled();
    const issue=async()=>{
      const request=post('/tokens/mcp');
      await button(panel,'Создать подключение').click();
      const response=await request;
      expect(response.status()).toBe(200);
      const key=await response.json();
      await expect(button(panel,'Настроить другое подключение')).toBeVisible();
      expect((await page.content()).includes(key.token)).toBe(false);
      return key;
    };
    const account=await issue();
    expect(account.scopes).toEqual(['read']);
    expect(account.project_id).toBe('');
    expect(account.expires-account.created).toBe(7776000);
    await button(panel,'Скопировать адрес').click();
    expect(await clipboard()).toBe(url+'/mcp/');
    await button(panel,'Скопировать заголовок').click();
    expect(await clipboard()==='Bearer '+account.token).toBe(true);
    await panel.getByText('Вариант с личным config.toml').click();
    await button(panel,'Скопировать настройку').click();
    const configuration=await clipboard();
    expect(configuration.includes(account.token)).toBe(true);
    await button(panel,'Скопировать первый запрос').click();
    expect(await clipboard()).toBe(prompt);
    await panel.getByText('Диагностика',{exact:true}).click();
    await button(panel,'Проверить адрес MCP').click();
    await expect(panel.getByText('Сервер доступен из браузера.')).toBeVisible();
    await showList(panel);
    const desktop=connection(panel,account.id);
    await expect(desktop).toContainText('Обращений пока нет');
    await expect(desktop).not.toContainText('Клиент подключён');
    await select(panel).selectOption('other');
    await expect(panel.getByLabel('Область доступа')).toHaveValue(project_id);
    await panel.getByLabel('Срок',{exact:true}).selectOption('300');
    const other=await issue();
    expect(other.project_id).toBe(project_id);
    expect(other.expires-other.created).toBe(300);
    await button(panel,'Скопировать ключ').click();
    expect(await clipboard()===other.token).toBe(true);
    await button(panel,'Скопировать заголовок').click();
    expect(await clipboard()==='Bearer '+other.token).toBe(true);
    await page.evaluate(()=>navigator.clipboard.writeText(''));
    const tools=await mcp(other.token);
    expect(tools.tools).toHaveLength(11);
    await showList(panel);
    const row=connection(panel,other.id);
    await expect(row).toContainText('Клиент подключён');
    await expect(row).not.toContainText('Получен вызов');
    const details=(await mcp(other.token,{name:'get_context',arguments:{branch_id}})).structuredContent;
    expect(details.data.project_id).toBe(project_id);
    expect(details.data.access.capabilities).not.toContain('edit');
    const denied=await mcp(other.token,{name:'write',arguments:{op:'write.workspace.v1',
      ref:details.data.branch_ref,request_id:'blocked-workspace',args:{revision}}});
    expect(denied.structuredContent.code).toMatch(/TOKEN_SCOPE$/);
    await showList(panel);
    await expect(row).toContainText('Получен вызов get_context');
    await expect(row).toContainText(details.trace_id);
    await expect(desktop).not.toContainText('Получен вызов');
    await revoke(panel,other.id);
    expect((await mcp(other.token)).status).toBe(401);
    const actions=panel.getByLabel('Действия',{exact:true});
    await actions.selectOption('custom');
    await panel.getByLabel('Редактировать',{exact:true}).check();
    const scoped=await issue();
    expect(scoped.scopes.sort()).toEqual(['edit','read']);
    await showList(panel);
    await revoke(panel,scoped.id);
    await actions.selectOption('all');
    await expect(panel.getByText(/Разрешено читать/)).toBeVisible();
    for(const mode of ['open-webui','claude-code']){
      await select(panel).selectOption(mode);
      const temporary=await issue();
      await button(panel,'Скопировать ключ').click();
      expect(await clipboard()===temporary.token).toBe(true);
      if(mode==='claude-code'){
        await button(panel,'Скопировать команду').click();
        const command=await clipboard();
        expect(command.includes(temporary.token)).toBe(false);
        expect(command.includes('APS_MCP_TOKEN')).toBe(true);
      }
      await showList(panel);
      await revoke(panel,temporary.id);
      if(mode==='open-webui'){
        await panel.getByLabel('Установка Open WebUI').selectOption('shared');
        await expect(button(panel,'Создать подключение')).toHaveCount(0);
        await expect(panel.getByText(/должен настроить персональный OAuth/)).toBeVisible();
      }
    }
    await page.evaluate(()=>navigator.clipboard.writeText(''));
    expect(await page.evaluate(token=>JSON.stringify([localStorage,sessionStorage]).includes(token),account.token)).toBe(false);
    await page.goto(home);
    await button(page,'Открыть учебный пример').click();
    const create=post('/api/v1/projects');
    await page.getByRole('dialog').getByRole('button',{name:/^S02\./}).click();
    const second=await (await create).json();
    expect(second.project_id).not.toBe(project_id);
    const result=spawnSync(python,['-I','tests/app/mcp/codex_client.py',resolve(executable)],{
      input:JSON.stringify({desktop:true,token:account.token,configuration,endpoint:url+'/mcp/',projects:[project_id,second.project_id]}),
      timeout:22000,encoding:'utf8'});
    expect(result.status,'Codex app-server with browser configuration').toBe(0);
    expect(result.stdout.includes('reload = True')).toBe(true);
    await tab.click();
    await expect(button(panel,'Скопировать заголовок')).toHaveCount(0);
    await showList(panel);
    await expect(desktop).toContainText('Получен вызов get_context');
    await revoke(panel,account.id);
    await page.evaluate(()=>Object.defineProperty(navigator,'clipboard',{value:undefined,configurable:true}));
    const manual=await issue();
    await button(panel,'Скопировать заголовок').click();
    const fallback=panel.getByLabel('заголовок',{exact:true});
    expect(await fallback.inputValue()==='Bearer '+manual.token).toBe(true);
    await button(panel,'Скрыть заголовок').click();
    await expect(fallback).toHaveCount(0);
    await revoke(panel,manual.id);
    await page.evaluate(()=>Reflect.deleteProperty(navigator,'clipboard'));
    await page.keyboard.press('Escape');
  }
  if(run('selection')){
    await button(page,'IDE').click();
    const editor=page.locator('.cm-content[contenteditable=true]').first();
    await editor.click();
    await page.keyboard.press('Control+a');
    const pending=post('/selection');
    await button(page,'Передать выбранные строки помощнику').click();
    const reply=await pending;
    expect(reply.request().postDataJSON().share).toBe(true);
    expect(reply.ok()).toBe(true);
    await tab.click();
    await panel.getByText('Контекст проекта',{exact:true}).click();
    await expect(panel.getByText('Сохранённое выделение передано.')).toBeVisible();
    await button(panel,'Скопировать контекст').click();
    expect(JSON.parse(await clipboard()).selection_id).toBe((await reply.json()).request_id);
    await page.keyboard.press('Escape');
    await editor.click();
    await page.keyboard.type('# сохраните этот черновик');
    await tab.click();
    await page.keyboard.press('Escape');
    await expect(editor).toContainText('сохраните этот черновик');
  }
  // Run the unmodified S02 tutorial separately, with the tutorial-only worker time budget.
  if(stage==='submit-run'){
    const opening=post('/workspaces');
    await button(page,'IDE').click();
    const workspace=await (await opening).json();
    const launched=post(root+'/workspaces/'+workspace.id+'/jobs');
    await button(page,'Запустить расчёт').click();
    const reply=await launched;
    if(!reply.ok())throw Error('Job submission HTTP '+reply.status());
    const {job_id}=await reply.json();
    await writeFile(receipt,JSON.stringify({project_id,branch_id,revision,workspace_id:workspace.id,job_id}));
  }
  if(previous){
    const {workspace_id,job_id:job}=previous;
    const endpoint=root+'/workspaces/'+workspace_id;
    const state=await readJson(page,root+'/jobs/'+job);
    expect(state.status).toBe('COMPLETE');
    const headers={'X-CSRF-Token':(await readJson(page,'/api/session')).csrf_token};
    const grant=await context.request.post(url+'/api/v1/tokens/mcp',{headers,data:{project_id,
      agent_id:'other',scopes:['read'],ttl_seconds:300}});
    expect(grant.status()).toBe(200);
    const {id,token}=await grant.json();
    const ref='aps://projects/'+project_id+'/job/'+job;
    async function openView(view,args={}){
      const result=(await mcp(token,{name:'display',arguments:{ref,args:{view,...args}}})).structuredContent;
      expect(result.code).toBeUndefined();
      expect(result.data.switched).toBe(false);
      const target=new URL(result.data.url);
      expect(target.origin+target.pathname).toBe(home);
      const params=new URLSearchParams(target.hash.slice(1));
      expect(Object.fromEntries(params)).toMatchObject({project_id,branch_id,revision:state.revision,view,run_id:job});
      console.log(view,result.trace_id);
      await page.goto('about:blank');
      await page.goto(target.href);
    }
    try{
      if(calendar){
        const {outputs}=await readJson(page,root+'/jobs/'+job+'/calendar/outputs');
        const chosen=outputs.find(row=>row.available!==false);
        expect(!!chosen).toBe(true);
        await openView('gantt',{...(chosen.step?{step:chosen.step}:{}),...(chosen.variant?{variant:chosen.variant}:{})});
        await expect(page.getByLabel('Задание ветви')).toHaveValue(job);
        await expect(page.locator('.aps-calendar-figure').first()).toBeVisible({timeout:10000});
      }else{
        await openView('queue');
        await expect(page.getByTestId('job-result')).toBeVisible();
        await openView('table');
        await expect(page.getByTestId('job-result')).toBeVisible();
        const read=page.waitForResponse(r=>r.url().endsWith(endpoint+'/jobs/'+job+'?result=true'));
        await openView('analysis');
        await expect(button(page,'Вывод')).toHaveAttribute('aria-pressed','true');
        expect((await read).ok()).toBe(true);
        await expect(page.locator('.analysis-report')).toBeVisible();
      }
    }finally{
      expect((await context.request.delete(url+'/api/v1/tokens/'+id,{headers})).ok()).toBe(true);
    }
  }
  if(run('display')){
    const target={project_id,branch_id,revision};
    const goto=async values=>{
      await page.goto('about:blank');
      await page.goto(home+'#'+new URLSearchParams({...target,...values}));
    };
    await goto({view:'document',document_id:'docs/planner/TUTORIALS.md'});
    await expect(page.locator('.reference-reader')).toBeVisible();
    await goto({view:'graph'});
    await expect(button(page,'Вычисления')).toHaveAttribute('aria-pressed','true');
    await goto({view:'queue'});
    await expect(page.getByLabel('Задания ветви')).toHaveValue('');
    await goto({view:'graph',revision:'missing'});
    await expect(page.getByRole('alert')).toBeVisible();
    await goto({view:'graph'});
    const opening=post('/workspaces');
    await button(page,'IDE').click();
    const workspace=await (await opening).json();
    const fresh={view:'ide',workspace_id:workspace.id,commit:workspace.head_commit,path:'world.py'};
    let mutations=0;
    page.on('request',req=>{
      if(req.method()!=='GET'&&new URL(req.url()).pathname.startsWith(root+'/workspaces'))mutations++;
    });
    await goto(fresh);
    await expect(page.locator('.cm-content').first()).toBeVisible();
    await goto({...fresh,commit:'missing'});
    await expect(page.getByRole('alert').filter({hasText:'Файл или состояние'})).toBeVisible();
    expect(mutations).toBe(0);
    await goto({view:'unknown'});
    await expect(page.getByRole('alert')).toBeVisible();
    await expect(button(page,'Запустить')).toHaveCount(0);
  }
  if(run('oauth')){
    await page.goto('about:blank');
    await page.goto(home+'#oauth=missing');
    await expect(page.getByRole('heading',{name:'Доступ к APS'})).toBeVisible();
    await expect(page.getByRole('alert')).toBeVisible();
    await expect(button(page,'Разрешить доступ')).toHaveCount(0);
    await page.goto('about:blank');
    await page.goto(home+'#oauth=..');
    await expect(page.getByRole('alert')).toContainText('Ссылка');
  }
  if(stage==='oauth'){
    // Both endpoints are served by the real loopback fixture. Substitute only the external callback recipient.
    let code;
    await page.route(callback+'**',async route=>{
      code=new URL(route.request().url()).searchParams;
      await route.fulfill({status:200,body:'Return to chat',contentType:'text/plain'});
    });
    const secret=()=>randomBytes(32).toString('base64url');
    async function grant(allow,username,scope='read edit'){
      code=undefined;
      const state=secret(),verifier=secret();
      const params={client_id:'aps',redirect_uri:callback,response_type:'code',...(scope?{scope}:{}),resource:issuer+'/mcp/',
        state,code_challenge_method:'S256',code_challenge:createHash('sha256').update(verifier).digest('base64url')};
      const start=await context.request.get(url+'/oauth/authorize',{params,maxRedirects:0});
      expect(start.status()).toBe(303);
      const link=new URL(start.headers().location);
      expect(link.origin+link.pathname).toBe(issuer+'/workbench/');
      if(username)await context.clearCookies();
      await page.goto('about:blank');
      await page.goto(home+link.hash);
      if(username){
        await page.getByLabel('Имя пользователя').fill(username);
        await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
        await button(page,'Войти').click();
      }
      await expect(page.getByText(callback,{exact:true})).toBeVisible();
      await expect(page.getByText(username||'route-owner',{exact:true})).toBeVisible();
      await expect(page.getByLabel('Действия',{exact:true})).toHaveValue('read');
      await page.getByLabel('Действия',{exact:true}).selectOption('custom');
      if(scope)await expect(page.getByRole('checkbox')).toHaveCount(2);
      else await expect(page.getByLabel('Запускать задания',{exact:true})).not.toBeChecked();
      await button(page,allow?'Разрешить доступ':'Отклонить').click();
      await expect(page.getByText('Return to chat')).toBeVisible();
      expect(code.get('state')===state).toBe(true);
      await page.goto(home+link.hash);
      await expect(page.getByRole('alert')).toBeVisible();
      if(!allow){
        expect(code.get('error')).toBe('access_denied');
        expect(code.has('code')).toBe(false);
        return;
      }
      const form={client_id:'aps',client_secret:clientSecret,redirect_uri:callback,grant_type:'authorization_code',
        resource:issuer+'/mcp/',code_verifier:verifier,code:code.get('code')};
      const answer=await context.request.post(url+'/oauth/token',{form});
      expect(answer.status()).toBe(200);
      const token=await answer.json();
      expect(token.scope).toBe('read');
      expect((await context.request.post(url+'/oauth/token',{form})).status()).toBe(400);
      return token.access_token;
    }
    await grant(false);
    const owner=await grant(true,'route-owner','');
    const other=await grant(true,'route-other');
    const available=async token=>(await mcp(token,{name:'get_context',arguments:{}})).structuredContent.data.projects;
    expect((await available(owner)).some(p=>p.project_id===project_id)).toBe(true);
    expect((await available(other)).some(p=>p.project_id===project_id)).toBe(false);
    await page.goto(home);
    await quick.click();
    await select(dialog).selectOption('open-webui');
    await dialog.getByLabel('Установка Open WebUI').selectOption('shared');
    await expect(button(dialog,'Создать подключение')).toHaveCount(0);
    await expect(dialog.getByLabel('адрес возврата',{exact:true})).toHaveValue(callback);
    await showList(dialog);
    await expect(dialog.locator('li')).toHaveCount(1);
    await expect(dialog.locator('li')).toContainText('OAuth');
    await button(dialog,'Отозвать доступ').click();
    await expect(dialog.locator('li')).toHaveCount(0);
    expect((await mcp(other)).status).toBe(401);
    expect((await available(owner)).some(p=>p.project_id===project_id)).toBe(true);
  }
  expect(errors).toEqual([]);
  console.log('APS browser',stage,'OK');
}finally{
  await browser?.close();
  await host.stop();
}
