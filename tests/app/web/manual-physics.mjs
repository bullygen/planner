// An empty project, individual library components and ordinary, typed browser controls.
import assert from 'node:assert/strict';
import {randomBytes} from 'node:crypto';
import {execFileSync} from 'node:child_process';
import {mkdir,writeFile,chmod,rename} from 'node:fs/promises';
import {join} from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {readJson} from './browser-read.mjs';
import {screenshots,showCode} from './ide-code.mjs';
import {enterOperation} from './manual-arguments.mjs';
import {resolve,sep} from 'node:path';
const buildOnly=process.env.APS_BUILD_ONLY==='1';
const continueInEditor=process.env.APS_EDIT_SKETCH==='1';
const [profile,root='http://127.0.0.1:8080',width='1366']=process.argv.slice(2);
const scenario=profile.split('-')[0];
const variant=profile!==scenario;
assert.ok(['1366','1920'].includes(width));
assert.match(scenario,/^S0[1-9]$/);
const recipe=JSON.parse(execFileSync('python3',['tests/app/web/manual-physics-recipe.py',profile],{encoding:'utf8'}));
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({deviceScaleFactor:screenshots?2:1,viewport:width==='1366'?{width:1366,height:768}:{width:1920,height:1080}});
page.setDefaultTimeout(7500);
if(buildOnly){
  assert.ok(!continueInEditor,'Передача изменённого эскиза проверяется отдельно');
  await page.route('**/jobs',route=>route.abort());
  const dist=process.env.APS_BOARD_DIST;
  if(dist && new URL(root).hostname==='127.0.0.1')await page.route(root+'/workbench/**',route=>{
    const file=resolve(dist,new URL(route.request().url()).pathname.slice('/workbench/'.length)||'index.html');
    return file.startsWith(resolve(dist)+sep)?route.fulfill({path:file}):route.abort();
  });
}
const btn=name=>page.getByRole('button',{name,exact:true});
const palette=page.locator('#edge-palette'), inspect=page.locator('#edge-inspector');
const lib=palette.locator('.authoring-library');
const metrics={scenario,profile,width,models:0,components:0,worldRows:0,steps:0,links:0,settings:0};
const blocked=[];let action='';
page.on('request',req=>{
  if(buildOnly && req.method()==='POST' && new URL(req.url()).pathname.endsWith('/jobs'))blocked.push('постановка в очередь');
  if(req.method()==='POST' && new URL(req.url()).pathname==='/api/v1/projects' && req.postDataJSON()?.scenario)blocked.push('готовый проект');
});
await page.addInitScript(()=>{window.jsonEdits=[];window.numericEdits=0;window.authoringClicks=0;window.choices=0;window.textFields=0;
document.addEventListener('change',event=>{if(event.target instanceof HTMLSelectElement)window.choices++;},true);document.addEventListener('click',()=>window.authoringClicks++,true);document.addEventListener('input',event=>{
  if(event.target instanceof HTMLInputElement && event.target.type==='number')window.numericEdits++;
  if(event.target instanceof HTMLInputElement && event.target.type==='text')window.textFields++;
  if(event.target instanceof HTMLTextAreaElement && !event.target.labels?.[0]?.textContent.startsWith('Алгоритм Python'))window.jsonEdits.push(event.target.id||event.target.getAttribute('aria-label'));
},true);});
async function openPalette(){
  const tab=page.getByRole('tab',{name:'Объекты',exact:true});if(await tab.getAttribute('aria-selected')!=='true')await tab.click();
}
async function expand(container){
  if(await container.getAttribute('open')===null)await container.locator(':scope > summary').click();
}
const key=(world,kind,name)=>JSON.stringify([world,kind,name]);
async function choose(kind,name,world=''){
  action=[kind,name,world].join(' ');
  await openPalette();await expand(lib);
  const collection=lib.getByLabel('Коллекция');
  if(await collection.inputValue()!==profile)await collection.selectOption(profile);
  await lib.getByLabel('Что внести').selectOption(kind);
  await lib.getByLabel('Запись библиотеки').selectOption(key(world,kind,name));
}
async function clickSaved(name){
  const done=page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname.endsWith('/configure'),{timeout:20000});
  if(name)await btn(name).click();const r=await done;assert.ok(r.ok(),await r.text());
}
const changed=[];
try {
  await page.goto(root+'/workbench/');await btn('Создать аккаунт').click();
  const nonce=randomBytes(6).toString('hex');
  const account={origin:new URL(page.url()).origin,username:'physical-'+nonce,password:randomBytes(22).toString('base64url')};
  await page.getByLabel('Имя пользователя').fill(account.username);
  await page.getByLabel('Пароль',{exact:true}).fill(account.password);
  await btn('Зарегистрироваться').click();
  const title='Постановка '+scenario+(variant?' — '+({'S05-three':'три цикла','S09-separate':'раздельные станции','S09-shared':'общая станция'})[profile]:'');
  await page.getByLabel('Название проекта').fill(title);
  const create=page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname==='/api/v1/projects');
  await btn('Создать проект').click();const project=(await (await create).json()).project_id;
  const item=page.locator('.project-list li').filter({hasText:title});
  const fork=page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname.endsWith('/branches'));
  await item.getByRole('button',{name:'Создать мой вариант'}).click();const branch=(await (await fork).json()).branch_id;
  const base=root+'/api/v1/projects/'+project+'/branches/'+branch;
  const get=url=>readJson(page,url);
  const started=performance.now();await page.evaluate(()=>{window.authoringClicks=0;window.choices=0;window.textFields=0;});
  const initial=await get(base);assert.deepEqual(Object.keys(initial.project.items),['metadata']);
  assert.equal(initial.active_workflow,null);
  await expect(page.getByRole('tab',{name:'Объекты',exact:true})).toBeVisible();
  const primary=recipe.ports.world;
  const sketchGroups=['components','mounts','connections'];
  async function ports(value){
    for(const port of await lib.locator('select[data-port]').all())
      await port.selectOption(value[await port.getAttribute('data-port')]);
  }
  async function sketchWorld(world,data){
    await openPalette();await btn('Создать мир').click();
    for(const kind of sketchGroups){
      for(const [index,value] of (data[kind]??[]).entries()){
        await choose(kind,value.id??String(index),world);await ports(value);
        await lib.getByRole('button',{name:kind==='components'?'Добавить в мир':'Разместить связь'}).click();
      }
    }
  }
  await sketchWorld(primary,recipe.worlds[primary]);
  await btn('Вычисления').click();await expect(page.locator('.canvas .react-flow__node')).toHaveCount(0);
  const names={};
  for(const alias of Object.keys(recipe.ports)){await openPalette();if(!await palette.locator('#input-object').isVisible())await palette.getByText('Настроить вход вручную',{exact:true}).click();await palette.getByLabel('Имя входа').fill(alias);await btn('Добавить вход').click();names[alias]=alias;}
  const catalogue=Object.values((await get(root+'/api/catalogue')).public_operations);
  for(const [index,row] of recipe.steps.entries()){
    await openPalette();
    const op=catalogue.find(op=>op.operation===row.op && (op.task??null)===row.task);assert.ok(op,row.id);
    await palette.getByLabel("Поиск операции").fill(op.id);
    await palette.locator('[data-operation="'+op.id+'"]').click();metrics.steps++;
    const step='step_'+(index+1),from=names[row.obj],source=inspect.locator('#step-source');
    if(await source.inputValue()!==from){
      await source.selectOption(from);
      const checked=Object.hasOwn(recipe.ports,from)?null:page.waitForResponse(r=>r.url().endsWith('/connections/check'));
      await btn('Подключить данные').click();
      if(checked){const review=await (await checked).json();if(review.status==='UNKNOWN')await btn('Оставить непроверенную связь в черновике').click();else assert.equal(review.status,'COMPATIBLE');}
    }
    await expect(page.locator('[data-id="data:'+from+':'+step+'"]')).toHaveCount(1);metrics.links++;
    for(const [field,other] of Object.entries(row.links)){
      await expand(inspect.locator('details').filter({has:page.getByText('Связать параметр с результатом',{exact:true})}));
      await inspect.getByLabel('Параметр операции').fill(field);await inspect.getByLabel('Вход или результат').selectOption(names[other]);
      await btn('Связать параметр').click();await expect(page.locator('[data-id="data:'+names[other]+':'+step+'"]')).toHaveCount(1);metrics.links++;
    }
    if(buildOnly && Object.keys(row.params).length){
      action='Ввод аргументов '+row.id;
      await enterOperation(inspect,row);metrics.settings++;
    }
    names[row.id]=step;
  }
  const elapsedSketch=(performance.now()-started)/1000;
  const sketch=await page.evaluate(()=>({clicks:window.authoringClicks,choices:window.choices,textFields:window.textFields,numericInputs:window.numericEdits}));
  if(!buildOnly)assert.equal(sketch.numericInputs,0);
  assert.deepEqual(Object.keys((await get(base)).project.items),['metadata']);
  await expect(btn('Сохранить вычисления')).toHaveCount(0);
  await expect(btn('Запустить')).toBeDisabled();
  let sketchName;
  if(!buildOnly){
    await btn('IDE').click();await expect(page.locator('.source-view')).toBeVisible();
    const drawn=page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname.endsWith('/sketch'));
    await btn('Передать эскиз в IDE').click();const snapshot=await drawn;assert.ok(snapshot.ok(),await snapshot.text());
    const sketchUrl=snapshot.url(), workspace=sketchUrl.slice(0,-'/sketch'.length);
    const files=(await get(workspace)).files;assert.ok(files['sketch/main.py'] && files['sketch/world.py']);
    const worldText=(await get(workspace+'/file?path=sketch/world.py')).text;
    assert.ok(worldText.includes('world.mount('));
    assert.ok(!worldText.includes('position_m='),'Эскиз содержит концы креплений без координат');
    const graphText=(await get(workspace+'/file?path=sketch/main.py')).text;
    assert.ok(files['sketch/board.py'] && Object.keys(files).every(name=>name.endsWith('.py')));
    assert.match(graphText,/def run_experiment\(/);
    assert.doesNotMatch(graphText,/PROJECT_CODE|# aps:/);
    assert.equal((graphText.match(/^\s*\w+\s*=\s*planner\.\w+\(/gm)??[]).length,recipe.steps.length);
    if(continueInEditor){
      const {editSketch}=await import('./edit-sketch.mjs');
      await editSketch(page,workspace,worldText,recipe.worlds[primary].horizon_s);
    }
    const returned=page.waitForResponse(r=>r.request().method()==='GET' && r.url()===sketchUrl);
    await btn('Вернуть эскиз из IDE').click();const restored=await returned;assert.ok(restored.ok(),await restored.text());
    const restoredSketch=await restored.json();
    if(continueInEditor)assert.equal(restoredSketch.world.data.horizon_s,recipe.worlds[primary].horizon_s);
    await expect(btn('Мир и модели')).toBeVisible();
    await btn('Вычисления').click();
    for(const row of recipe.steps)await expect(page.locator('.canvas .react-flow__node[data-id="'+names[row.id]+'"]')).toHaveCount(1);
    sketchName=restoredSketch.graph.name;
  }
  await btn('Мир и модели').click();
  for(const row of recipe.worlds[primary].components)await expect(page.locator('.world-canvas .react-flow__node[data-id="component:'+row.id+'"]')).toHaveCount(1);
  const resumed=performance.now();
  for(const name of recipe.inputs){
    await choose('input',name);
    if(!buildOnly && !variant && !changed.length){
      const params=lib.getByLabel('Параметры модели');
      if(await params.count()){
        const choices=await params.locator('option').allTextContents();
        const section=scenario==='S08'?'Геометрия SOAP':choices.includes('Радиометрия')?'Радиометрия':choices.find(k=>k.startsWith('Станция '))??choices[0];
        await params.selectOption(section);
        const field=lib.locator('input[type=number]:visible').first();
        if(await field.count()){
          const before=Number(await field.inputValue()),after=Number((before+(scenario==='S08'?0.001:Math.max(Math.abs(before)*1e-8,0.001))).toPrecision(14));
          const label=await field.evaluate(el=>el.closest('label').textContent);await field.fill(String(after));
          const path=JSON.parse(await field.getAttribute('data-model-path'));changed.push({name,field:label,path,before,after});
        }
      }
    }
    if(!buildOnly && scenario==='S02'){
      await lib.getByLabel('Параметры модели').selectOption({label:'Скан point-0'});
      await lib.getByLabel('Экспозиция, с',{exact:true}).fill('3');
    }
    if(!buildOnly && scenario==='S08' && name==='telescope-trial'){
      await lib.getByLabel('Параметры модели').selectOption('Размеры секций экрана');
      const width=lib.getByLabel('Ширина секции (м)',{exact:true});
      await expect(width).toHaveValue('1.6');await width.fill('1.75');
      changed.push({name,field:'Ширина секции (м)',path:JSON.parse(await width.getAttribute('data-model-path')),before:1.6,after:1.75});
    }
    await clickSaved('Сохранить вход в проекте');metrics.models++;
  }
  const inputsDone=performance.now();
  const createdWorlds={};
  const ordered=[primary,...Object.keys(recipe.worlds).filter(name=>name!==primary)];
  for(const world of ordered){
    const data=recipe.worlds[world];
    if(world!==primary)await sketchWorld(world,data);
    for(const kind of ['components','mounts','connections','model_bindings','observations','transfers','state_conditions','constraints']){
      for(const [index,value] of (data[kind]??[]).entries()){
        if(kind==='components'){metrics.worldRows++;metrics.components++;continue;}
        const id=value.id??String(index);
        await choose(kind,id,world);
        if(profile==='S05-three' && kind==='observations' && id==='record-signal-2'){
          await expand(lib.locator('details.physical-values').first());
          const field=lib.locator('[data-field="/id"]');
          await field.fill('record-signal');
          await field.pressSequentially('-2');
          await expect(field).toHaveValue(id);
          await expect(field).toBeFocused();
        }
        if(!buildOnly && scenario==='S02' && kind==='observations' && id==='point-0'){
          const values=lib.locator('details.physical-values').first();
          await expand(values);
          const exposure=values.getByLabel('Экспозиция, с',{exact:true});
          await expect(exposure).toHaveValue('3');
          await exposure.fill('5');value.duration_s=5;
        }
        await ports(value);
        const sketched=sketchGroups.includes(kind);
        await lib.getByRole('button',{name:sketched?'Заполнить связь':'Добавить в мир'}).click();
        await expect(lib.getByRole('status')).toContainText(sketched?'заполнена':'Добавлено');
        metrics.worldRows++;if(kind==='components')metrics.components++;
      }
    }
    for(const [name,value] of Object.entries(data)){
      if(['schema_version','components','mounts','connections','model_bindings','observations','transfers','state_conditions','constraints'].includes(name))continue;
      if(continueInEditor && name==='horizon_s' && world===primary)continue;
      await choose('settings',name,world);
      if(name==='horizon_s'){
        const field=lib.locator('input[data-field=""]');
        await field.fill(String(value));
      }
      await lib.getByRole('button',{name:'Добавить в мир'}).click();await expect(lib.getByRole('status')).toContainText('Добавлено');
    }
    const saved=page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname.endsWith('/configure'));
    await page.locator('.board-tools').getByRole('button',{name:'Сохранить мир'}).click();
    const response=await saved;assert.ok(response.ok(),await response.text());
    createdWorlds[world]=response.request().postDataJSON().entity.name;
  }
  const worldsDone=performance.now();
  await btn('Вычисления').click();
  if(!buildOnly)for(const row of recipe.steps){
    if(!Object.keys(row.params).length)continue;
    const active=page.locator('.activity-tab[aria-selected=true]');
    if(await active.count())await active.click();
    await page.locator('.canvas .react-flow__node[data-id="'+names[row.id]+'"]').click();
      const settings=inspect.locator('.authoring-library');await expand(settings);
      await settings.getByLabel('Коллекция').selectOption(scenario);
      await settings.getByLabel('Запись библиотеки').selectOption(key('','operation',row.id));
      await settings.getByRole('button',{name:'Применить к шагу'}).click();metrics.settings++;
  }
  for(const [alias,name] of Object.entries(recipe.ports)){
    await openPalette();if(!await palette.locator('#input-object').isVisible())await palette.getByText('Настроить вход вручную',{exact:true}).click();await palette.getByLabel('Имя входа').fill(alias);await palette.locator('#input-object').selectOption(createdWorlds[name]??name);
    await btn('Изменить вход').click();
  }
  await clickSaved();
  const graphDone=performance.now();
  const accepted=await get(base), graph=accepted.active_workflow, current=accepted.project.items;
  if(!buildOnly)assert.equal(graph,sketchName);
  assert.deepEqual(Object.values(current).filter(item=>item.type==='PipelineDefinition').map(item=>item.name),[graph]);
  if(!buildOnly && !variant)assert.ok(changed.length,'Физическое значение введено самостоятельно');
  for(const field of changed)assert.equal(field.path.reduce((row,key)=>row[key],current[field.name]),field.after,field.field);
  if(!buildOnly && scenario==='S08'){
    const areas=name=>current[name].scenario.config.soap_payload.geometry.polygons.parameters.slice(0,2).map(row=>row.area);
    assert.deepEqual(areas('telescope-trial'),[3.5,3.5]);
    assert.equal(Object.keys(createdWorlds).length,1);
  }
  for(const [old,name] of Object.entries(createdWorlds)){
    assert.equal(current[name].data.horizon_s,recipe.worlds[old].horizon_s);
    if(variant){
      for(const field of ['planning','joint_science','optimization','objectives'])
        assert.deepEqual(current[name].data[field],recipe.worlds[old][field],old+' '+field);
    }
    for(const group of ['components','observations','mounts','connections','transfers','model_bindings','constraints','state_conditions'])
      if(!buildOnly && scenario==='S02' && group==='model_bindings'){
        const receiver=current[name].data.model_bindings.find(row=>row.object_id==='instrument:radiometer');
        assert.notEqual(receiver.input_ref,'spacecraft-demo');
        assert.deepEqual(current[name].data[group],recipe.worlds[old][group].map(row=>({...row,input_ref:receiver.input_ref})));
      }else assert.deepEqual(current[name].data[group]??[],recipe.worlds[old][group]??[],old+' '+group);
  }
  if(!buildOnly && scenario==='S02'){
    const world=current[Object.values(createdWorlds)[0]];
    const receiver=world.data.model_bindings.find(row=>row.object_id==='instrument:radiometer');
    assert.equal(current[receiver.input_ref].goals.items['point-0'].duration_s,5);
    assert.equal(current[receiver.input_ref].goals.items['point-1'].duration_s,4);
  }
  for(const row of recipe.steps){
    const step=current[graph].steps[names[row.id]];assert.equal(step.operation,row.op);assert.equal(step.obj,'@'+names[row.obj]);
    const inline=Object.fromEntries(Object.entries(step).filter(([key])=>!['operation','obj','attributes','after'].includes(key)));
    const expected={...row.params,...Object.fromEntries(Object.entries(row.links).map(([field,id])=>[field,'@'+names[id]]))};
    if(row.task!==null)expected.task=row.task;
    assert.deepEqual({...step.attributes,...inline},expected,row.id);
  }
  const {bindings}=await readJson(page,base+'/workflow-bindings',{object_name:graph,revision:accepted.revision});
  assert.deepEqual(bindings,Object.fromEntries(Object.entries(recipe.ports).map(([alias,name])=>[alias,createdWorlds[name]??name])));
  const directory=process.env.APS_BROWSER_EVIDENCE_DIRECTORY;
  let job=null;
  if(buildOnly){
    action='Сверка принятой версии';
    assert.deepEqual(changed,[]);
    const source=await readJson(page,base+'/workflow',{object_name:graph,revision:accepted.revision});
    if(directory){
      await mkdir(directory,{recursive:true,mode:0o700});
      for(const [suffix,record] of Object.entries({source,accepted}))
        await writeFile(join(directory,profile+'-'+suffix+'.json'),JSON.stringify(record),{mode:0o600});
    }
    assert.deepEqual(Object.keys(source.files).sort(),['main.py','world.py']);
    for(const text of Object.values(source.files)){
      assert.doesNotMatch(text,/PROJECT_CODE|# aps:/);
    }
    assert.equal(source.source_text,source.files['main.py']);
    const actual=JSON.parse(execFileSync('python3',['tests/app/web/manual-physics-recipe.py','-'],{input:JSON.stringify(source.files),encoding:'utf8'}));
    assert.deepEqual(actual.ports,bindings);
    assert.deepEqual(actual.outputs,Array.isArray(recipe.outputs)?recipe.outputs.map(key=>names[key]):names[recipe.outputs]);
    assert.deepEqual(current[graph].provenance.python_return,actual.outputs);
    assert.deepEqual(actual.steps,recipe.steps.map(row=>({...row,id:names[row.id],obj:names[row.obj],
      links:Object.fromEntries(Object.entries(row.links).map(([field,id])=>[field,names[id]]))})));
    assert.equal(current[graph].provenance?.l1_search,undefined);
    if(screenshots){
      const open=page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/workspaces'));
      await btn('IDE').click();
      const workspace=await open;
      assert.ok(workspace.ok(),await workspace.text());
      const files=workspace.url()+'/'+(await workspace.json()).id+'/file';
      for(const path of Object.keys(source.files))
        assert.equal((await readJson(page,files,{path})).text,source.files[path]);
      await showCode(page,profile,'board',source.files);
    }
    for(const [name,model] of Object.entries(recipe.models))assert.deepEqual(current[name],model,name);
    for(const [old,name] of Object.entries(createdWorlds))assert.deepEqual(current[name].data,recipe.worlds[old],old);
  }else{
    const queued=page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname.endsWith('/jobs'));
    await btn('Запустить').click();const submission=await queued;
    assert.ok(submission.ok(),await submission.text());job=(await submission.json()).job_id;
  }
  assert.deepEqual(blocked,[]);assert.deepEqual(await page.evaluate(()=>window.jsonEdits),[]);
  const clicks=await page.evaluate(()=>window.authoringClicks);
  const seconds=(a,b)=>Math.round((b-a)/100)/10;
  const receipt={...metrics,buildOnly,revision:accepted.revision,clicks,continueInEditor,sketch:{...sketch,seconds:Number(elapsedSketch.toFixed(2))},seconds:{inputs:seconds(resumed,inputsDone),worlds:seconds(inputsDone,worldsDone),
    graph:seconds(worldsDone,graphDone),submit:seconds(graphDone,performance.now())},changed,project,branch,graph,job,worlds:createdWorlds,stepNames:names};
  if(directory){
    await mkdir(directory,{recursive:true,mode:0o700});
    if(!buildOnly){
      const temporary=join(directory,'.login-'+nonce);
      await writeFile(temporary,JSON.stringify(account),{flag:'wx',mode:0o600});
      await rename(temporary,join(directory,scenario+'-login.json'));
      const sessionPath=join(directory,scenario+'-session.json');
      await writeFile(sessionPath,JSON.stringify(await page.context().storageState()),{mode:0o600});
      await chmod(sessionPath,0o600);
    }
    await writeFile(join(directory,(buildOnly?profile:scenario)+'-project.json'),JSON.stringify(receipt,null,2),{mode:0o600});
  }
  console.log(JSON.stringify(receipt));
}catch(error){
  console.error(action,await page.getByRole('status').allTextContents(),await page.getByRole('alert').allTextContents());
  if(buildOnly && await inspect.isVisible())console.error((await inspect.innerText()).slice(0,1200));
  throw error;
}finally{await browser.close();}
