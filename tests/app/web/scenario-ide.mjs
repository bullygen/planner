// Edit a scientific step in the installed code-server and observe the accepted change in another board tab.
import {randomBytes} from 'node:crypto';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
const root=process.argv[2] ?? 'http://127.0.0.1:8080';
const scenario=process.argv[3]??'S02';if(!['S02','S08'].includes(scenario))throw Error('Выберите S02 или S08');
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const ctx=await browser.newContext({viewport:{width:1600,height:1000}});
const board=await ctx.newPage(), editor=await ctx.newPage();
const btn=(page,name)=>page.getByRole('button',{name,exact:true});
let lease;
try {
  await board.goto(root+'/workbench/');
  await btn(board,'Создать аккаунт').click();
  await board.getByLabel('Имя пользователя').fill('ide-author-'+randomBytes(6).toString('hex'));
  await board.getByLabel('Пароль',{exact:true}).fill(randomBytes(24).toString('base64url'));
  await btn(board,'Зарегистрироваться').click();
  await btn(board,'Загрузить готовый сценарий').click();
  const creating=board.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname==='/api/v1/projects');
  await board.getByRole('dialog').getByRole('button',{name:new RegExp('^'+scenario+'\\.')}).click();const saved=await (await creating).json();
  await expect(board.getByLabel('Название графа')).toHaveValue(saved.graph,{timeout:15000});
  await btn(board,'Вычисления').click();
  await editor.goto(root+'/workbench/');await editor.getByLabel('Рабочая ветвь').fill(saved.branch_id);
  await btn(editor.locator('[data-project-id="'+saved.project_id+'"]'),'Открыть рабочую ветвь').click();
  await expect(editor.getByLabel('Название графа')).toHaveValue(saved.graph,{timeout:15000});
  await btn(editor,'IDE').click();
  const creatingWorkspace=editor.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname.endsWith('/workspaces'));
  const opening=editor.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname.endsWith('/open'));
  await btn(editor,'Открыть code-server').click();
  const response=await opening;
  if(!response.ok())throw Error('Не удалось открыть рабочую область: '+response.status());
  const opened=await response.json();
  const workspace=await (await creatingWorkspace).json();
  const wsPath='/api/v1/projects/'+saved.project_id+'/workspaces/'+workspace.id;
  lease={url:wsPath+'/stop',generation:opened.generation};
  const frame=editor.frameLocator('iframe[title="code-server проекта"]');
  await expect(frame.locator('.monaco-workbench')).toBeVisible({timeout:26000});
  const trust=frame.getByRole('button',{name:/Yes, I trust the authors/});
  if(await trust.isVisible())await trust.click();
  await expect(frame.locator('.statusbar')).toContainText(/Restricted Mode|APS:/,{timeout:18000});
  const restricted=frame.getByRole('button',{name:/Restricted Mode:/});
  if(await restricted.isVisible()){await restricted.click();await frame.getByRole('button',{name:'Trust',exact:true}).click();await editor.keyboard.press('Escape');}
  await expect(frame.locator('.statusbar')).toContainText('APS: '+saved.branch_id,{timeout:20000});
  async function file(name){
    await frame.locator('.monaco-workbench').click({position:{x:500,y:100}});
    await editor.keyboard.press('Control+p');
    await frame.locator('.quick-input-widget .input').fill(name);
    await frame.locator('.quick-input-widget').getByRole('option',{name:new RegExp(name.replace('.','\\.')+', file results')}).click();
    await expect(frame.locator('.tabs-container')).toContainText(name);
  }
  async function edit(name,before,after){
    const original=await editor.evaluate(async url=>(await (await fetch(url)).json()).text,wsPath+'/file?'+new URLSearchParams({path:name}));
    if(original.split(before).length!==2)throw Error('Ожидался один редактируемый участок в '+name);
    const prefix=original.slice(0,original.indexOf(before)).split('\n');
    const line=prefix.length, column=Array.from(prefix.at(-1)).length+1;
    await file(name);
    await expect(frame.locator('.quick-input-widget')).not.toBeVisible();
    await frame.locator('.monaco-editor .overflow-guard:visible').first().click({position:{x:160,y:30}});
    await editor.keyboard.press('Control+g');
    await frame.locator('.quick-input-widget .input').fill(':'+line+':'+column);
    await editor.keyboard.press('Enter');
    await expect(frame.locator('.quick-input-widget')).not.toBeVisible();
    await editor.keyboard.down('Shift');
    for(const char of before)await editor.keyboard.press('ArrowRight');
    await editor.keyboard.up('Shift');
    await editor.keyboard.insertText(after);await editor.keyboard.press('Control+s');
  }
  async function command(name){
    await expect(frame.locator('.statusbar')).not.toContainText('команда…');
    await editor.keyboard.press('F1');await frame.locator('.quick-input-widget .input').fill('>'+name);
    const selectedAt=performance.now();
    await frame.locator('.quick-input-widget').getByText(name,{exact:true}).click();
    return selectedAt;
  }
  if(scenario==='S02')await edit('world.py','1000.0 * u.Jy','1.8 * u.kJy');
  else await edit('world.py','[-1.025, 4.0, 0.0]','[-1.025, 3.5, 0.0]');
  const appliedAt=await command('APS: Применить граф');
  const graph=board.getByLabel('Название графа');
  await expect(graph).not.toHaveValue(saved.graph,{timeout:25000});
  const boardUpdateMs=Math.round(performance.now()-appliedAt);
  const base='/api/v1/projects/'+saved.project_id+'/branches/'+saved.branch_id;
  const name=await graph.inputValue();
  const physical=await board.evaluate(async ({base,name,scenario})=>{
    const {bindings}=await (await fetch(base+'/workflow-bindings?'+new URLSearchParams({object_name:name}))).json();
    const items=(await (await fetch(base)).json()).project.items;
    const world=items[bindings.world];
    const detector=world.data.model_bindings.find(row=>row.object_id==='instrument:radiometer');
    const config=items[detector.input_ref].scenario.config;
    if(scenario==='S02')return {value:config.science.radiometer.parameter_registry.parameters.find(row=>row.parameter_id==='sefd').value};
    return {value:config.soap_payload.geometry.polygons.parameters[1].position[1],
      bound:world.data.optimization.variables[0].targets[0].input_ref===detector.input_ref,
      reference:bindings.reference};
  },{base,name,scenario});
  await btn(board,'Мир и модели').click();
  if(scenario==='S02'){
    expect(physical.value).toBe(1800);
    await btn(board,'Python мира').click();
    await expect(board.getByLabel('Код мира на Python')).toHaveValue(/1800(?:\.0)? \* u.Jy/,{timeout:15000});
  }else{
    expect(physical.value).toBe(3.5);expect(physical.bound).toBe(true);
    expect(physical.reference).toBe('screen-reference');
    await board.locator('.world-canvas .react-flow__node[data-id^="model:telescope-trial"]').click();
    const surface=board.getByRole('region',{name:'Геометрия SOAP',exact:true});
    await surface.getByRole('combobox').selectOption('polygons/1');await expect(surface).toContainText('-1.025, 3.5, 0');
  }
  console.log(JSON.stringify({scenario, file:'world.py', boardValue:physical.value,
    applyInCodeServerToOpenBoardMs:boardUpdateMs}));
} catch(error){
  console.error(error.message.slice(0,420));

  process.exitCode=1;
} finally {
  try {
    if(lease)await editor.evaluate(async ({url,generation})=>{
      const session=await (await fetch('/api/session')).json();
      const stopped=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':session.csrf_token},body:JSON.stringify({generation})});
      if(!stopped.ok)throw Error('Не удалось закрыть тестовый редактор: '+stopped.status);
    },lease);
  } finally {await browser.close();}
}
