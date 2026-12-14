// Two real windows share a private preview before the user accepts either edit.
import {mkdir,readFile,writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';
import {randomBytes} from 'node:crypto';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {readJson} from './browser-read.mjs';
export async function checkScenarioIDE(root='http://127.0.0.1:8080',scenario='S02',route='editor',local=null){
const evidence=scenario==='S01' && process.env.APS_BROWSER_EVIDENCE_DIRECTORY;
if(!evidence && !['S02','S08'].includes(scenario))throw Error('Для S01 сначала выполните world-files.mjs с каталогом результатов');
if(!['editor','board','publish-field','edge','board-edge','reference','shared','goal'].includes(route))throw Error('Неизвестный маршрут');
const timings={};
const started=()=>performance.now(), elapsed=start=>Math.round(performance.now()-start);
const soon={timeout:8000,intervals:[40]};
if(local && new URL(root).hostname!=='aps.localhost')throw Error('Локальный проверочный сервер использует aps.localhost');
const browser=await chromium.launch({args:['--disable-dev-shm-usage','--host-resolver-rules=MAP *.localhost 127.0.0.1']});
const ctx=await browser.newContext({viewport:{width:1600,height:1000},ignoreHTTPSErrors:!!local,
  storageState:evidence?join(evidence,'S01-session.json'):undefined});
const board=await ctx.newPage(), editor=await ctx.newPage();
const btn=(page,name)=>page.getByRole('button',{name,exact:true});
const events=await ctx.newCDPSession(board);
await events.send('Network.enable');
let lease,diagnose;
try {
  await board.goto(root+'/workbench/');
  let saved;
  if(evidence){
    const receipt=JSON.parse(await readFile(join(evidence,'S01-file-choice.json'),'utf8'));
    saved={project_id:receipt.project,branch_id:receipt.branch,graph:receipt.graph,selected:receipt.selected};
    await board.getByLabel('Рабочая ветвь').fill(saved.branch_id);
    await btn(board.locator('[data-project-id="'+saved.project_id+'"]'),'Открыть рабочую ветвь').click();
  }else if(local){
    saved=JSON.parse(await readFile(local,'utf8'));
    await board.getByLabel('Имя пользователя').fill('route-owner');
    await board.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
    await btn(board,'Войти').click();await board.getByLabel('Рабочая ветвь').fill(saved.branch_id);
    await btn(board.locator('[data-project-id="'+saved.project_id+'"]'),'Открыть рабочую ветвь').click();
  }else{
    await btn(board,'Создать аккаунт').click();
    await board.getByLabel('Имя пользователя').fill('ide-author-'+randomBytes(6).toString('hex'));
    await board.getByLabel('Пароль',{exact:true}).fill(randomBytes(24).toString('base64url'));
    await btn(board,'Зарегистрироваться').click();
    await btn(board,'Загрузить готовый сценарий').click();
    const creating=board.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname==='/api/v1/projects');
    await board.getByRole('dialog').getByRole('button',{name:new RegExp('^'+scenario+'\\.')}).click();saved=await (await creating).json();
  }
  const base='/api/v1/projects/'+saved.project_id+'/branches/'+saved.branch_id;
  await btn(board,'Вычисления').click();
  const branch=await readJson(board,base);
  expect(branch.active_workflow).toBe(saved.graph);
  await editor.goto(root+'/workbench/');await editor.getByLabel('Рабочая ветвь').fill(saved.branch_id);
  await btn(editor.locator('[data-project-id="'+saved.project_id+'"]'),'Открыть рабочую ветвь').click();
  let openCount=0;
  editor.on('request',r=>{if(r.method()==='POST'&&new URL(r.url()).pathname.endsWith('/open'))openCount++;});
  await expect(btn(editor,'IDE')).toBeVisible();
  expect(openCount).toBe(0);
  const creatingWorkspace=editor.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname.endsWith('/workspaces'));
  const opening=editor.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname.endsWith('/open'));
  await btn(editor,'IDE').click();
  const [createdWorkspace,response]=await Promise.all([creatingWorkspace,opening]);
  if(!response.ok())throw Error('Не удалось открыть рабочую область: '+response.status());
  const opened=await response.json();
  const workspace=await createdWorkspace.json();
  const wsPath='/api/v1/projects/'+saved.project_id+'/workspaces/'+workspace.id;
  lease={url:wsPath+'/stop',generation:opened.generation};
  const frame=editor.frameLocator('iframe[title="code-server проекта"]');
  expect(openCount).toBe(1);
  let editedFile,editedText,editedLine;
  diagnose=async()=>{
    const state=await readJson(editor,wsPath);
    const file=editedFile && await readJson(editor,wsPath+'/file',{path:editedFile});
    const notes=await frame.locator('.notification-list-item-message').allTextContents();
    return {file:editedFile,serverHasEdit:typeof editedText==='string'?file?.text===editedText:undefined,workspaceAdvanced:state.version>workspace.version,
      branchAdvanced:state.base_revision!==saved.revision,actualLine:file?.text.split('\n')[editedLine]?.trim().slice(0,160),notices:notes.map(v=>v.slice(0,350))};
  };
  await expect(frame.locator('.monaco-workbench')).toBeVisible({timeout:26000});
  const trust=frame.getByRole('button',{name:/Yes, I trust the authors/});
  if(await trust.isVisible())await trust.click();
  await expect(frame.locator('.statusbar')).toContainText(/Restricted Mode|APS:/,{timeout:18000});
  const restricted=frame.getByRole('button',{name:/Restricted Mode:/});
  if(await restricted.isVisible()){await restricted.click();await frame.getByRole('button',{name:'Trust',exact:true}).click();await editor.keyboard.press('Escape');}
  await expect(frame.locator('.statusbar')).toContainText('APS: '+saved.branch_id,{timeout:local?32000:20000});
  async function file(name){
    await frame.locator('.monaco-workbench').click({position:{x:500,y:100}});
    await editor.keyboard.press('Control+p');
    await frame.locator('.quick-input-widget .input').fill(name);
    await frame.locator('.quick-input-widget').getByRole('option',{name:new RegExp('^'+name.replace('.','\\.')+', file results')}).click();
    await expect(frame.locator('.tabs-container .tab.active .label-name')).toHaveText(name);
  }
  async function position(name,before,oldValue=before){
    const original=(await readJson(editor,wsPath+'/file',{path:name})).text;
    if(original.split(before).length!==2)throw Error('Ожидался один редактируемый участок в '+name);
    editedFile=name;
    const prefix=original.slice(0,original.indexOf(before)+before.indexOf(oldValue)).split('\n');
    editedLine=prefix.length-1;
    const line=prefix.length, column=Array.from(prefix.at(-1)).length+1;
    await file(name);
    await expect(frame.locator('.quick-input-widget')).not.toBeVisible();
    await frame.locator('.monaco-editor .overflow-guard:visible').first().click({position:{x:160,y:30}});
    await editor.keyboard.press('Control+g');
    await frame.locator('.quick-input-widget .input').fill(':'+line+':'+column);
    await editor.keyboard.press('Enter');
    await expect(frame.locator('.quick-input-widget')).not.toBeVisible();
    return original;
  }
  if(evidence){
    const call="world.input_file('"+saved.selected+"')";
    await position('world.py',call);
    await expect(frame.locator('.view-line').filter({hasText:call})).toBeVisible();
    console.log(JSON.stringify({scenario,file:'world.py',selected:saved.selected,editor:'Monaco'}));
    return;
  }
  async function edit(name,before,after,oldValue=before,newValue=after){
    const original=await position(name,before,oldValue);
    editedText=original.replace(before,after);
    await editor.keyboard.down('Shift');
    for(const char of oldValue)await editor.keyboard.press('ArrowRight');
    await editor.keyboard.up('Shift');
    await editor.keyboard.insertText(newValue);
    return started();
  }
  async function command(name,search=name){
    await expect(frame.locator('.statusbar')).not.toContainText('команда…');
    await editor.keyboard.press('F1');await frame.locator('.quick-input-widget .input').fill('>'+search);
    const selectedAt=performance.now();
    await frame.locator('.quick-input-widget').getByText(name,{exact:true}).click();
    return selectedAt;
  }
  const accepted=branch.revision;
  const source=(path)=>readJson(editor,wsPath+'/file',{path}).then(entry=>entry.text);
  const state=()=>readJson(editor,wsPath);
  const privateHead=(await state()).head_commit;
  const bindings=(await readJson(board,base+'/workflow-bindings',{object_name:saved.graph})).bindings;
  const boardItems=(await readJson(board,base)).project.items;
  const inspector=board.locator('#edge-inspector');
  const sefd=inspector.getByLabel('SEFD (Jy)',{exact:true});
  async function selectModel(role='world'){
    await btn(board,'Мир и модели').click();
    const objects=board.getByRole('tab',{name:'Объекты',exact:true});
    if(role!=='world' || scenario==='S08'){
      if(await objects.getAttribute('aria-selected')!=='true')await objects.click();
      await board.getByLabel('Сохранённый состав',{exact:true}).selectOption(bindings[role]);
    }
    if(await objects.getAttribute('aria-selected')==='true')await objects.click();
    const model=boardItems[bindings[role]].data.model_bindings.find(r=>r.object_id==='instrument:radiometer').input_ref;
    await board.locator('.world-canvas .react-flow__node[data-id="model:'+model+'"]').click();
    return model;
  }
  async function details(){
    const section=inspector.locator('details').filter({has:board.getByText('Численные параметры модели',{exact:true})});
    if(!await section.evaluate(el=>el.open))await section.locator('summary').click();
  }
  async function scientificValue(number){
    await expect.poll(async()=>Math.abs(Number(await sefd.inputValue())-number),soon).toBeLessThan(1e-8);
  }
  async function checkUnpublished(){
    expect((await readJson(board,base)).revision).toBe(accepted);
    expect((await state()).head_commit).toBe(privateHead);
  }
  const lines=frame.locator('.monaco-editor .view-lines:visible');
  async function asText(){
    return await lines.first().evaluate(view=>{
      const visible=[view.innerText];
      for(const token of view.querySelectorAll('span[class]')){
        if(!token.getClientRects().length)continue;
        for(const side of ['::before','::after']){
          const css=getComputedStyle(token,side);
          if(css.display==='none' || css.visibility==='hidden' || css.opacity==='0')continue;
          if(css.content.startsWith('"'))visible.push(css.content.slice(1,-1));
        }
      }
      return visible.join('\n').replaceAll('\u00a0',' ');
    });
  }
  async function capturePreview(suffix=''){
    const directory=process.env.APS_PREVIEW_SCREENSHOT_DIRECTORY;
    if(!directory)return;
    await mkdir(directory,{recursive:true});
    await frame.locator('.monaco-workbench').screenshot({path:join(directory,scenario+'-'+route+suffix+'.png')});
  }
  async function reverseField(){
    await position('world.py','1000.0 * u.Jy');
    const original=await source('world.py');
    await selectModel();await btn(inspector,'Изменить модель').click();
    const field=board.locator('#edge-palette').getByLabel('SEFD (Jy)',{exact:true});
    await field.fill('1650');
    const from=started();
    await expect.poll(asText,soon).toMatch(/1650(?:\.0)? ?\* ?u\.Jy/);
    timings.boardFieldToMonacoMs=elapsed(from);
    const displayedAsText=/1650(?:\.0)? ?\* ?u\.Jy/.test((await lines.first().innerText()).replaceAll('\u00a0',' '));
    timings.display=displayedAsText?'source':'inline';
    await capturePreview();
    await checkUnpublished();expect(await source('world.py')).toBe(original);
    if(route==='publish-field'){
      const save=async(name)=>{
        const reply=board.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname===base+'/configure');
        await btn(name==='Сохранить мир'?board.locator('.board-modes'):board,name).click();
        const response=await reply;
        if(!response.ok())throw Error('Не сохранено: '+name+' ('+response.status()+')');
        return response.request().postDataJSON();
      };
      await save('Сохранить конфигурацию');
      const {entity:savedWorld}=await save('Сохранить мир');
      await btn(board,'Вычисления').click();
      const acceptedAt=started();
      const {entity:nextGraph,bindings:submitted}=await save('Сохранить вычисления');
      const nextName=nextGraph.name;
      expect(submitted.world).toBe(savedWorld.name);
      expect(nextName).toBe(saved.graph);
      expect((await readJson(board,base)).active_workflow).toBe(nextName);
      const acceptedBindings=(await readJson(board,base+'/workflow-bindings',{object_name:nextName})).bindings;
      const items=(await readJson(board,base)).project.items;
      const sefdOf=world=>items[items[world].data.model_bindings.find(r=>r.object_id==='instrument:radiometer').input_ref]
        .scenario.config.science.radiometer.parameter_registry.parameters.find(r=>r.parameter_id==='sefd').value;
      expect(sefdOf(acceptedBindings.world)).toBe(1650);
      expect(sefdOf(bindings.world)).toBe(1000);
      await expect.poll(()=>source('world.py'),{timeout:17000}).toMatch(/1650(?:\.0)? ?\* ?u\.Jy/);
      await expect.poll(async()=>(await lines.first().innerText()).replaceAll('\u00a0',' '),soon).toMatch(/1650(?:\.0)? ?\* ?u\.Jy/);
      timings.boardPublishToSavedFileMs=elapsed(acceptedAt);
      await capturePreview('-accepted');
      const sourceDirectory=process.env.APS_PREVIEW_LOCAL_INPUT_DIRECTORY||process.env.APS_PREVIEW_QUEUE_DIRECTORY;
      if(sourceDirectory){
        const zip=await editor.evaluate(async path=>{
          const response=await fetch(path,{credentials:'same-origin'});
          if(!response.ok)throw Error('Не удалось получить файлы проекта: '+response.status);
          return Array.from(new Uint8Array(await response.arrayBuffer()));
        },wsPath+'/archive');
        await mkdir(sourceDirectory,{recursive:true,mode:0o700});
        await writeFile(join(sourceDirectory,'workspace.zip'),Buffer.from(zip),{mode:0o600});
      }
      const directory=process.env.APS_PREVIEW_QUEUE_DIRECTORY;
      if(!local && directory){
        const queued=board.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname.endsWith('/jobs'));
        await btn(board,'Запустить').click();
        const response=await queued;
        if(!response.ok())throw Error('Не удалось запустить сохранённый граф: '+response.status());
        const {job_id:job}=await response.json();
        await mkdir(directory,{recursive:true,mode:0o700});
        await writeFile(join(directory,'published-field.json'),JSON.stringify({
          project:saved.project_id,branch:saved.branch_id,graph:nextName,world:acceptedBindings.world,job,sefd:1650,
          session:await ctx.storageState(),
        }),{mode:0o600});
      }
      return;
    }
    // An independent edit in that document must survive the next board change.
    await editor.keyboard.press('End');
    await editor.keyboard.insertText(' # локальная заметка о шуме');
    await field.fill('1700');
    await expect(frame.getByText('Сравнить',{exact:true}).first()).toBeVisible({timeout:8000});
    await expect.poll(asText,soon).toContain('локальная заметка о шуме');
    expect(await asText()).not.toMatch(/1700(?:\.0)? ?\* ?u\.Jy/);
    await expect(field).toHaveValue('1700');
    const mine=btn(board,'Моя доска'), preview=btn(board,'Предпросмотр из IDE');
    await expect(mine).toHaveAttribute('aria-pressed','true',soon);
    await preview.click();
    await selectModel();await details();await scientificValue(displayedAsText?1650:1000);
    await mine.click();
    const objects=board.getByRole('tab',{name:'Объекты',exact:true});
    if(await objects.getAttribute('aria-selected')!=='true')await objects.click();
    await expect(field).toHaveValue('1700');
    await checkUnpublished();
  }
  async function projectedLink(){
    await btn(board,'Вычисления').click();
    const graph=boardItems[saved.graph];
    const byOperation=op=>Object.entries(graph.steps).find(([,step])=>step.operation===op)[0];
    const execute=byOperation('simulate'),checked=byOperation('check'),schedule=byOperation('schedule');
    const edge=(a,b)=>board.locator('.react-flow__edge[data-id="data:'+a+':'+b+'"]');
    await expect(edge(checked,execute)).toHaveCount(1);
    const oldCall='planner.simulate(checked, seed=42)',newCall='planner.simulate(schedule, seed=42)';
    if(route==='edge'){
      const from=await edit('main.py',oldCall,newCall,'checked','schedule');
      await expect(edge(schedule,execute)).toHaveCount(1,soon);
      await expect(edge(checked,execute)).toHaveCount(0,soon);
      timings.typedConnectionToEdgeMs=elapsed(from);
      await checkUnpublished();
      await editor.keyboard.press('Control+z');
      await expect(edge(checked,execute)).toHaveCount(1,soon);
    }else{
      await position('main.py',oldCall,'checked');
      await board.locator('.react-flow__node[data-id="'+execute+'"]').click();
      await inspector.getByLabel('Источник объекта').selectOption(schedule);
      await btn(inspector,'Проверить и связать').click();
      const unknown=btn(inspector,'Оставить непроверенную связь в черновике');
      if(await unknown.isVisible())await unknown.click();
      const from=started();
      await expect(edge(schedule,execute)).toHaveCount(1,soon);
      await expect.poll(asText,soon).toContain(newCall);
      timings.boardConnectionToMonacoMs=elapsed(from);
      await capturePreview();
      await checkUnpublished();
      await btn(board,'Сохранить вычисления').click();
      await expect.poll(async()=>await source('main.py'),{timeout:17000}).toContain(newCall);
      await expect.poll(async()=>(await lines.first().innerText()).replaceAll('\u00a0',' '),soon).toContain(newCall);
      await capturePreview('-accepted');
      expect((await readJson(board,base)).revision).not.toBe(accepted);
    }
  }
  const goals=board.getByRole('dialog',{name:'Программа действий'});
  const exposure=goals.getByLabel(/Длительность наблюдения/);
  async function openGoal(){
    await btn(board,'Программа действий').click();
    await btn(goals,'Открыть цель point-0').click();
    await expect(exposure).toBeVisible();
  }
  if(route==='board'||route==='publish-field')await reverseField();
  else if(route==='edge' || route==='board-edge')await projectedLink();
  else {
    let charAt,rendered;
    const role=route==='reference'?'reference':'world';
    if(route!=='goal')await selectModel(role);
    if(route==='goal'){
      await btn(board,'Мир и модели').click();
      await openGoal();
      await expect(exposure).toHaveValue('4');
      const entry="'name': 'point-0',";
      const extra="'exposure': 5000 * u.ms,";
      charAt=await edit('world.py',entry,entry+'\n                '+extra,',',',\n'+extra);
      await expect(exposure).toHaveValue('5',soon);rendered=started();
      await btn(goals,'Закрыть таблицу целей').click();
    }else if(scenario==='S02'){
      await details();await scientificValue(1000);
      charAt=await edit('world.py','1000.0 * u.Jy','1.8 * u.kJy');
      await scientificValue(1800);rendered=started();
      await editor.keyboard.insertText('(');
      await expect(board.locator('.live-preview-controls [role=status]')).toBeVisible(soon);
      await scientificValue(1800);
      await editor.keyboard.press('Backspace');
      await expect(board.locator('.live-preview-controls [role=status]')).toHaveCount(0,soon);
    }else if(route==='shared'){
      await details();
      await inspector.getByLabel('Параметры модели').selectOption({label:'Размеры секций экрана'});
      charAt=await edit('telescope.py',"'width_m': 1.6","'width_m': 1.75",'1.6','1.75');
      await expect(inspector.getByLabel('Ширина секции (м)')).toHaveValue('1.75',soon);
      rendered=started();
      await selectModel('reference');await details();
      await inspector.getByLabel('Параметры модели').selectOption({label:'Размеры секций экрана'});
      await expect(inspector.getByLabel('Ширина секции (м)')).toHaveValue('1.75',soon);
    }else{
      const original=role==='reference'?'2.0':'4.0';
      const target=role==='reference'?'2.5':'3.5';
      const surface=inspector.getByRole('region',{name:'Геометрия SOAP',exact:true});
      await surface.getByRole('combobox').selectOption('polygons/1');
      charAt=await edit(role==='reference'?'reference_world.py':'world.py',
        '[-1.025, '+original+', 0.0]','[-1.025, '+target+', 0.0]',original,target);
      await expect(surface).toContainText('-1.025, '+target+', 0',soon);
      rendered=started();
    }
    timings.typedToPhysicalCardMs=Math.round(rendered-charAt);
    await checkUnpublished();
    expect(await source(editedFile)).not.toBe(editedText);
    const saving=started();await editor.keyboard.press('Control+s');
    await expect(frame.locator('.tabs-container .tab.active')).not.toHaveClass(/\bdirty\b/,soon);
    timings.ctrlSToCleanBufferMs=elapsed(saving);
    await checkUnpublished();
    const privateAt=await command('APS: Сохранить файл на сервере');
    await expect.poll(()=>source(editedFile),{timeout:14000}).toBe(editedText);
    timings.privateGitSaveMs=elapsed(privateAt);
    expect((await readJson(board,base)).revision).toBe(accepted);
    let publishedEventAt;
    events.on('Network.eventSourceMessageReceived',event=>{
      if(event.eventName!=='graph.changed')return;
      const change=JSON.parse(event.data);
      if(change.branch_id===saved.branch_id && change.payload.previous_graph===saved.graph)publishedEventAt??=performance.now();
    });
    const appliedAt=await command(/^APS: Применить (?:вычисления|граф)$/,'APS: Применить');
    await expect.poll(async()=>(await readJson(board,base)).revision,{timeout:local?15000:23000,intervals:[50]}).not.toBe(accepted);
    const changed=await readJson(board,base);
    expect(changed.active_workflow).toBe(saved.graph);
    const physical=await board.evaluate(async ({base,name,revision,scenario,route})=>{
      const {bindings}=await (await fetch(base+'/workflow-bindings?'+new URLSearchParams({object_name:name,revision}))).json();
      const items=(await (await fetch(base+'?'+new URLSearchParams({revision}))).json()).project.items;
      const world=items[bindings[route==='reference'?'reference':'world']];
      const detector=world.data.model_bindings.find(row=>row.object_id==='instrument:radiometer');
      const config=items[detector.input_ref].scenario.config;
      if(route==='goal')return {model:detector.input_ref,
        value:world.data.observations.find(row=>row.id==='point-0').duration_s,
        native:items[detector.input_ref].goals.items['point-0'].duration_s,
        sibling:items[detector.input_ref].goals.items['point-1'].duration_s};
      if(scenario==='S02')return {model:detector.input_ref,value:config.science.radiometer.parameter_registry.parameters.find(row=>row.parameter_id==='sefd').value};
      return {value:route==='shared'?items[detector.input_ref].provenance.screen.width_m:config.soap_payload.geometry.polygons.parameters[1].position[1],
        bound:world.data.optimization?.variables?.[0]?.targets?.[0]?.input_ref===detector.input_ref,
        reference:bindings.reference,model:detector.input_ref};
    },{base,name:saved.graph,revision:changed.revision,scenario,route});
    await btn(board,'Мир и модели').click();
    await expect(board.locator('.world-canvas .react-flow__node[data-id='+JSON.stringify('model:'+physical.model)+']')).toBeVisible({timeout:15000});
    const visibleAt=performance.now(),boardUpdateMs=Math.round(visibleAt-appliedAt);
    if(route==='goal'){
      expect([physical.value,physical.native,physical.sibling]).toEqual([5,5,4]);
      await openGoal();
      await expect(exposure).toHaveValue('5');
      await exposure.fill('6');
      const start=started();
      await expect.poll(asText,soon).toContain("'exposure': 6.0 * u.s");
      timings.boardGoalToMonacoMs=elapsed(start);
      expect((await readJson(board,base)).revision).toBe(changed.revision);
    }else if(scenario==='S02'){
      expect(Math.abs(physical.value-1800)).toBeLessThan(1e-9);
      await btn(board,'Python мира').click();
      const python=board.getByLabel('Код мира на Python');
      await expect.poll(async()=>{
        const code=await python.inputValue();
        return [...code.matchAll(/([\d.]+(?:e[+-]?\d+)?)\s*\*\s*u\.Jy\b/gi)].some(m=>Math.abs(Number(m[1])-1800)<1e-9);
      },{timeout:15000}).toBe(true);
    }else if(route==='shared' || route==='reference'){
      expect(physical.value).toBe(route==='shared'?1.75:2.5);
    }else{
      expect(physical.value).toBe(3.5);expect(physical.bound).toBe(true);
      expect(physical.reference).toBe('screen-reference');
      await board.locator('.world-canvas .react-flow__node[data-id^="model:telescope-trial"]').click();
      const surface=board.getByRole('region',{name:'Геометрия SOAP',exact:true});
      await surface.getByRole('combobox').selectOption('polygons/1');await expect(surface).toContainText('-1.025, 3.5, 0');
    }
    Object.assign(timings,{file:editedFile,acceptedValue:physical.value,
      applyInCodeServerToOpenBoardMs:boardUpdateMs,...(publishedEventAt?{
        commandToGraphEventMs:Math.round(publishedEventAt-appliedAt),graphEventToVisibleBoardMs:Math.round(visibleAt-publishedEventAt),
      }:{})});
  }
  console.log(JSON.stringify({scenario,route,...timings}));
} catch(error){
  console.error(error.message.slice(0,420));
  if(diagnose)try{console.error(await diagnose());}catch{}

  throw error;
} finally {
  try {
    if(lease && !local)await editor.evaluate(async ({url,generation})=>{
      const session=await (await fetch('/api/session')).json();
      const stopped=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':session.csrf_token},body:JSON.stringify({generation})});
      if(!stopped.ok)throw Error('Не удалось закрыть тестовый редактор: '+stopped.status);
    },lease);
  } finally {await browser.close();}
}
}
if(import.meta.url===pathToFileURL(process.argv[1]).href)await checkScenarioIDE(...process.argv.slice(2));
