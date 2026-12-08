// Edit a scientific step in the installed code-server and observe the accepted change in another board tab.
import {randomBytes} from 'node:crypto';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
const root=process.argv[2] ?? 'http://127.0.0.1:8080';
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
  await board.getByRole('dialog').getByRole('button',{name:/^S02\./}).click();const saved=await (await creating).json();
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
    await frame.locator('.quick-input-widget').getByText(name,{exact:true}).click();
  }
  await edit('main.py','planner.simulate(checked, seed=42)','planner.simulate(checked, seed=43)');
  await command('APS: Сохранить файл на сервере');
  await expect.poll(()=>editor.evaluate(async url=>(await (await fetch(url)).json()).text.includes('planner.simulate(checked, seed=43)'),wsPath+'/file?path=main.py'),{timeout:17000}).toBe(true);
  const graph='radiometry-ide';
  await edit('aps-project.json',saved.graph,graph);
  await command('APS: Применить граф');
  await expect(board.getByLabel('Название графа')).toHaveValue(graph,{timeout:22000});
  await btn(board,'Python графа').click();
  await expect(board.getByRole('region',{name:'Исходник черновика'})).toContainText('seed=43',{timeout:15000});
  console.log('S02: main.py in code-server, seed 42 to 43; accepted graph and its live Python appeared on a separate board tab');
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
