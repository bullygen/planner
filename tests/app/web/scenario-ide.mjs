// Two real windows share a private preview before the user accepts either edit.
import {mkdir,readFile,writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';
import {randomBytes} from 'node:crypto';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {goToPython} from './edit-sketch.mjs';
import {readJson} from './browser-read.mjs';
export async function checkScenarioIDE(root='http://127.0.0.1:8080',scenario='S02',route='editor',local=null){
const evidence=scenario==='S01' && process.env.APS_BROWSER_EVIDENCE_DIRECTORY;
if(!evidence && !['S02','S08'].includes(scenario))throw Error('Для S01 сначала выполните world-files.mjs с каталогом результатов');
if(!['editor','board','board-save','publish-field','edge','board-edge','width','tilt','goal'].includes(route))throw Error('Неизвестный маршрут');
const timings={};
const started=()=>performance.now(), elapsed=start=>Math.round(performance.now()-start);
const soon={timeout:8000,intervals:[40]};
if(local && !['127.0.0.1','localhost','aps.localhost'].includes(new URL(root).hostname))throw Error('Нужен локальный проверочный сервер');
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const ctx=await browser.newContext({viewport:{width:1920,height:1080},
  storageState:evidence?join(evidence,'S01-session.json'):undefined});
const board=await ctx.newPage(), editor=await ctx.newPage();
const btn=(page,name)=>page.getByRole('button',{name,exact:true});
if(process.env.APS_IDE_DIST){
  const {resolve,sep}=await import('node:path');
  const dist=resolve(process.env.APS_IDE_DIST);
  await ctx.route(root+'/workbench/**',route=>{
    const file=resolve(dist,new URL(route.request().url()).pathname.slice('/workbench/'.length)||'index.html');
    return file.startsWith(dist+sep)?route.fulfill({path:file}):route.abort();
  });
}
const events=await ctx.newCDPSession(board);
await events.send('Network.enable');
let diagnose;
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
  const creatingWorkspace=editor.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname.endsWith('/workspaces'));
  await btn(editor,'IDE').click();
  const response=await creatingWorkspace;
  if(!response.ok())throw Error('Не удалось открыть рабочую область: '+response.status());
  const workspace=await response.json();
  if(!local)expect(Object.keys(workspace.files).sort()).toEqual(['main.py','world.py']);
  const wsPath='/api/v1/projects/'+saved.project_id+'/workspaces/'+workspace.id;
  const ide=editor.locator('.hosted-ide'), lines=ide.locator('.cm-content');
  await expect(lines).toBeVisible(soon);
  const asText=()=>lines.innerText().then(text=>text.replaceAll('\u00a0',' '));
  let editedFile,editedText,editedLine;
  diagnose=async()=>{
    const state=await readJson(editor,wsPath);
    const file=editedFile && await readJson(editor,wsPath+'/file',{path:editedFile});
    const notes=await ide.locator('[role=status],[role=alert]').allTextContents();
    return {file:editedFile,serverHasEdit:typeof editedText==='string'?file?.text===editedText:undefined,workspaceAdvanced:state.version>workspace.version,
      branchAdvanced:state.base_revision!==saved.revision,actualLine:file?.text.split('\n')[editedLine]?.trim().slice(0,160),notices:notes.map(v=>v.slice(0,350))};
  };
  async function position(name,before,oldValue=before){
    const original=(await readJson(editor,wsPath+'/file',{path:name})).text;
    if(original.split(before).length!==2)throw Error('Ожидался один редактируемый участок в '+name);
    editedFile=name;
    const prefix=original.slice(0,original.indexOf(before)+before.indexOf(oldValue)).split('\n');
    editedLine=prefix.length-1;
    await goToPython(editor,name,prefix.length,prefix.at(-1).length);
    await expect.poll(asText,soon).toContain(before);
    return original;
  }
  if(evidence){
    const call="world.input_file('"+saved.selected+"')";
    await position('world.py',call);
    console.log(JSON.stringify({scenario,file:'world.py',selected:saved.selected,editor:'CodeMirror'}));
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
  const accepted=branch.revision;
  const source=(path)=>readJson(editor,wsPath+'/file',{path}).then(entry=>entry.text);
  const state=()=>readJson(editor,wsPath);
  const privateHead=(await state()).head_commit;
  const bindings=(await readJson(board,base+'/workflow-bindings',{object_name:saved.graph})).bindings;
  const boardItems=(await readJson(board,base)).project.items;
  const inspector=board.locator('#edge-inspector');
  const sefd=inspector.getByLabel('SEFD (Jy)',{exact:true});
  async function selectModel(){
    await btn(board,'Мир и модели').click();
    const objects=board.getByRole('tab',{name:'Объекты',exact:true});
    if(scenario==='S08'){
      if(await objects.getAttribute('aria-selected')!=='true')await objects.click();
      await board.getByLabel('Мир проекта',{exact:true}).selectOption(bindings.world);
    }
    if(await objects.getAttribute('aria-selected')==='true')await objects.click();
    const model=boardItems[bindings.world].data.model_bindings.find(r=>r.object_id==='instrument:radiometer').input_ref;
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
  async function capturePreview(suffix=''){
    const directory=process.env.APS_PREVIEW_SCREENSHOT_DIRECTORY;
    if(!directory)return;
    await mkdir(directory,{recursive:true});
    await ide.screenshot({path:join(directory,scenario+'-'+route+suffix+'.png')});
  }
  async function visitProposal(){
    await expect(ide.locator('.editor-proposal')).toContainText(editedFile,soon);
    await expect(btn(ide,'Сохранить файлы')).toBeEnabled(soon);
    await goToPython(editor,editedFile,editedLine+1);
  }
  async function reverseField(){
    await position('world.py','1000.0 * u.Jy');
    const original=await source('world.py');
    await selectModel();await btn(inspector,'Изменить модель').click();
    const field=board.locator('#edge-palette').getByLabel('SEFD (Jy)',{exact:true});
    await field.fill('1650');
    const from=started();
    await visitProposal();
    await expect.poll(asText,soon).toMatch(/1650(?:\.0)? ?\* ?u\.Jy/);
    timings.boardFieldToEditorMs=elapsed(from);
    await capturePreview();
    await checkUnpublished();expect(await source('world.py')).toBe(original);
    if(route==='board-save'){
      await editor.keyboard.press('Control+s');
      await expect.poll(()=>source('world.py'),{timeout:14000}).toMatch(/1650(?:\.0)? ?\* ?u\.Jy/);
      expect((await state()).head_commit).not.toBe(privateHead);
      expect((await readJson(board,base)).revision).toBe(accepted);
      return;
    }
    if(route==='publish-field'){
      const save=async(name)=>{
        const reply=board.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname===base+'/configure');
        if(name)await btn(name==='Сохранить мир'?board.locator('.board-tools'):board,name).click();
        const response=await reply;
        if(!response.ok())throw Error('Не сохранено: '+name+' ('+response.status()+')');
        return response.request().postDataJSON();
      };
      await save('Сохранить конфигурацию');
      const {entity:savedWorld}=await save('Сохранить мир');
      await btn(board,'Вычисления').click();
      const acceptedAt=started();
      const {entity:nextGraph,bindings:submitted}=await save();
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
      await expect(ide.locator('.editor-merge')).toHaveCount(0,soon);
      await expect(ide.locator('.editor-proposal')).toHaveCount(0,soon);
      await goToPython(editor,'world.py',editedLine+1);
      await expect.poll(asText,soon).toMatch(/1650(?:\.0)? ?\* ?u\.Jy/);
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
    await goToPython(editor,'world.py',editedLine+1);
    await editor.keyboard.press('End');
    await editor.keyboard.insertText(' # локальная заметка');
    await expect(lines).toBeFocused();
    await editor.keyboard.insertText(' о шуме');
    await field.fill('1700');
    await expect(ide.locator('.editor-proposal')).toContainText('Сохраните местные изменения',soon);
    await expect.poll(asText,soon).toContain('локальная заметка о шуме');
    expect(await asText()).not.toMatch(/1700(?:\.0)? ?\* ?u\.Jy/);
    await expect(field).toHaveValue('1700');
    const mine=btn(board,'Моя доска'), preview=btn(board,'Предпросмотр из IDE');
    await expect(mine).toHaveAttribute('aria-pressed','true',soon);
    await preview.click();
    await selectModel();await details();await scientificValue(1650);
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
    const oldCall=`planner.simulate(${checked}, seed=42)`,newCall=`planner.simulate(${schedule}, seed=42)`;
    if(route==='edge'){
      const from=await edit('main.py',oldCall,newCall,checked,schedule);
      await expect(edge(schedule,execute)).toHaveCount(1,soon);
      await expect(edge(checked,execute)).toHaveCount(0,soon);
      timings.typedConnectionToEdgeMs=elapsed(from);
      await checkUnpublished();
      await editor.keyboard.press('Control+z');
      await expect(edge(checked,execute)).toHaveCount(1,soon);
    }else{
      await position('main.py',oldCall,checked);
      await board.locator('.react-flow__node[data-id="'+execute+'"]').click();
      await inspector.getByLabel('Данные для операции').selectOption(schedule);
      await btn(inspector,'Подключить данные').click();
      const unknown=btn(inspector,'Оставить непроверенную связь в черновике');
      if(await unknown.isVisible())await unknown.click();
      const from=started();
      await expect(edge(schedule,execute)).toHaveCount(1,soon);
      await visitProposal();
      await expect.poll(asText,soon).toContain(newCall);
      timings.boardConnectionToEditorMs=elapsed(from);
      await capturePreview();
      await expect.poll(async()=>await source('main.py'),{timeout:17000}).toContain(newCall);
      await goToPython(editor,'main.py',editedLine+1);
      await expect.poll(asText,soon).toContain(newCall);
      await capturePreview('-accepted');
      expect((await readJson(board,base)).revision).not.toBe(accepted);
    }
  }
  const goals=board.getByRole('region',{name:'Список целей'});
  const exposure=goals.getByLabel(/Длительность наблюдения/);
  async function openGoal(){
    await btn(board,'Цели').click();
    await btn(goals,'Открыть цель point-0').click();
    await expect(exposure).toBeVisible();
  }
  if(['board','board-save','publish-field'].includes(route))await reverseField();
  else if(route==='edge' || route==='board-edge')await projectedLink();
  else {
    let charAt,rendered;
    const angle=Math.PI/12,normal=[-Math.cos(angle),0,Math.sin(angle)];
    if(route!=='goal')await selectModel();
    if(route==='goal'){
      await btn(board,'Мир и модели').click();
      await openGoal();
      await expect(exposure).toHaveValue('4');
      const entry="'name': 'point-0',";
      const extra="'exposure': 5000 * u.ms,";
      charAt=await edit('world.py',entry,entry+'\n                '+extra,',',',\n                '+extra);
      await expect(exposure).toHaveValue('5',soon);rendered=started();
      await btn(board,'Мир и модели').click();
    }else if(scenario==='S02'){
      await details();await scientificValue(1000);
      charAt=await edit('world.py','1000.0 * u.Jy','1.8 * u.kJy');
      await scientificValue(1800);rendered=started();
      await editor.keyboard.insertText('(');
      await expect(board.locator('.live-preview-controls [role=status]')).toBeVisible(soon);
      await scientificValue(1800);
      await editor.keyboard.press('Backspace');
      await expect(board.locator('.live-preview-controls [role=status]')).toHaveCount(0,soon);
    }else if(route==='width'){
      await details();
      await inspector.getByLabel('Параметры модели').selectOption({label:'Размеры секций экрана'});
      charAt=await edit('world.py',"'width_m': 1.6","'width_m': 1.75",'1.6','1.75');
      await expect(inspector.getByRole('region',{name:'Геометрия SOAP',exact:true})).toContainText('3.5',soon);
      rendered=started();
      await details();
      await inspector.getByLabel('Параметры модели').selectOption({label:'Размеры секций экрана'});
      await expect(inspector.getByLabel('Ширина секции (м)')).toHaveValue('1.75',soon);
    }else{
      const original='4.0',target='3.5';
      const surface=inspector.getByRole('region',{name:'Геометрия SOAP',exact:true});
      await surface.getByRole('combobox').selectOption('polygons/1');
      if(route==='tilt'){
        const before=(await source('world.py')).match(/\[-1[.]0, 0[.]0, 0[.]0\],\s+'position': \[-1[.]025, 4[.]0, 0[.]0\]/)[0];
        const from='[-1.0, 0.0, 0.0]',to=JSON.stringify(normal);
        charAt=await edit('world.py',before,before.replace(from,to),from,to);
        await expect(surface).toContainText(normal.join(', '),soon);
      }else{
        charAt=await edit('world.py','[-1.025, '+original+', 0.0]','[-1.025, '+target+', 0.0]',original,target);
        await expect(surface).toContainText('-1.025, '+target+', 0',soon);
      }
      rendered=started();
    }
    timings.typedToPhysicalCardMs=Math.round(rendered-charAt);
    await checkUnpublished();
    expect(await source(editedFile)).not.toBe(editedText);
    const privateAt=started();
    await expect(btn(ide,'Сохранить файлы')).toBeEnabled();
    await editor.keyboard.press('Control+s');
    await expect.poll(()=>source(editedFile),{timeout:14000}).toBe(editedText);
    timings.privateGitSaveMs=elapsed(privateAt);
    expect((await state()).head_commit).not.toBe(privateHead);
    await btn(ide,'Проверить код').click();
    await expect(ide.getByRole('status')).toContainText('Проверка пройдена',soon);
    expect((await readJson(board,base)).revision).toBe(accepted);
    let publishedEventAt;
    events.on('Network.eventSourceMessageReceived',event=>{
      if(event.eventName!=='graph.changed')return;
      const change=JSON.parse(event.data);
      if(change.branch_id===saved.branch_id && change.payload.previous_graph===saved.graph)publishedEventAt??=performance.now();
    });
    const appliedAt=started();
    await btn(ide,'Применить вычисления').click();
    await expect.poll(async()=>(await readJson(board,base)).revision,{timeout:local?15000:23000,intervals:[50]}).not.toBe(accepted);
    const changed=await readJson(board,base);
    expect(changed.active_workflow).toBe(saved.graph);
    const physical=await board.evaluate(async ({base,name,revision,scenario,route})=>{
      const {bindings}=await (await fetch(base+'/workflow-bindings?'+new URLSearchParams({object_name:name,revision}))).json();
      const items=(await (await fetch(base+'?'+new URLSearchParams({revision}))).json()).project.items;
      const world=items[bindings.world];
      const detector=world.data.model_bindings.find(row=>row.object_id==='instrument:radiometer');
      const config=items[detector.input_ref].scenario.config;
      if(route==='goal')return {model:detector.input_ref,
        value:world.data.observations.find(row=>row.id==='point-0').duration_s,
        native:items[detector.input_ref].goals.items['point-0'].duration_s,
        sibling:items[detector.input_ref].goals.items['point-1'].duration_s};
      if(scenario==='S02')return {model:detector.input_ref,value:config.science.radiometer.parameter_registry.parameters.find(row=>row.parameter_id==='sefd').value};
      return {value:route==='width'?items[detector.input_ref].provenance.screen.width_m:config.soap_payload.geometry.polygons.parameters[1].position[1],
        bound:world.data.optimization?.variables?.[0]?.targets?.[0]?.input_ref===detector.input_ref,
        normal:config.soap_payload.geometry.polygons.parameters[1].normal,bindings:Object.keys(bindings),model:detector.input_ref};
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
      await visitProposal();
      await expect.poll(asText,soon).toContain("'exposure': 6.0 * u.s");
      timings.boardGoalToEditorMs=elapsed(start);
      expect((await readJson(board,base)).revision).toBe(changed.revision);
    }else if(scenario==='S02'){
      expect(Math.abs(physical.value-1800)).toBeLessThan(1e-9);
      await btn(board,'Python мира').click();
      const python=board.getByLabel('Код мира на Python');
      await expect.poll(async()=>{
        const code=await python.inputValue();
        return [...code.matchAll(/([\d.]+(?:e[+-]?\d+)?)\s*\*\s*u\.Jy\b/gi)].some(m=>Math.abs(Number(m[1])-1800)<1e-9);
      },{timeout:15000}).toBe(true);
    }else if(route==='width'){
      expect(physical.value).toBe(1.75);
    }else{
      expect(physical.value).toBe(route==='tilt'?4:3.5);
      expect(physical.normal).toEqual(route==='tilt'?normal:[-1,0,0]);
      expect(physical.bound).toBe(true);
      expect(physical.bindings).toEqual(['world']);
      await board.locator('.world-canvas .react-flow__node[data-id^="model:telescope-trial"]').click();
      const surface=board.getByRole('region',{name:'Геометрия SOAP',exact:true});
      await surface.getByRole('combobox').selectOption('polygons/1');await expect(surface).toContainText('-1.025, '+physical.value+', 0');
      await expect(surface).toContainText(physical.normal.join(', '));
    }
    Object.assign(timings,{file:editedFile,acceptedValue:physical.value,
      applyInEditorToOpenBoardMs:boardUpdateMs,...(publishedEventAt?{
        commandToGraphEventMs:Math.round(publishedEventAt-appliedAt),graphEventToVisibleBoardMs:Math.round(visibleAt-publishedEventAt),
      }:{})});
  }
  console.log(JSON.stringify({scenario,route,...timings}));
} catch(error){
  console.error(error.message.slice(0,420));
  if(diagnose)try{console.error(await diagnose());}catch{}

  throw error;
} finally {
  await browser.close();
}
}
if(import.meta.url===pathToFileURL(process.argv[1]).href)await checkScenarioIDE(...process.argv.slice(2));
