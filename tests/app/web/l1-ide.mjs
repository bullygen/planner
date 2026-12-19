// Check the IDE's explicit outer-loop action on a new S02 project, on a private server or Docker.
import {spawn} from 'node:child_process';
import {resolve,sep} from 'node:path';
import {randomBytes} from 'node:crypto';
import {mkdtemp,readFile,rm} from 'node:fs/promises';
import {setTimeout as delay} from 'node:timers/promises';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {readJson} from './browser-read.mjs';

const [target,scenario='S02',mode]=process.argv.slice(2);
const editOnly=mode==='edit';
const hosted=target.startsWith('http');
const dir=hosted?null:await mkdtemp('build/checks/l1-ide-');
const server=hosted?null:spawn(target,['-I','tests/app/web/server.py','--output',dir,...(scenario==='S08'||editOnly?['--no-worker']:[])],{stdio:'inherit',detached:true});
let browser,page;
try{
  let origin=hosted?target:null;
  for(let i=0;!origin&&i<120;i++){
    if(server.exitCode!==null)throw Error('APS failed to start');
    try{origin=JSON.parse(await readFile(dir+'/server.json','utf8')).url;}catch{await delay(100);}
  }
  browser=await chromium.launch({args:['--disable-dev-shm-usage']});
  page=await browser.newPage({viewport:{width:1366,height:768}});
  page.setDefaultTimeout(7500);
  const dist=process.env.APS_L1_DIST;
  if(dist&&!hosted)await page.route(origin+'/workbench/**',route=>{
    const path=resolve(dist,new URL(route.request().url()).pathname.slice('/workbench/'.length)||'index.html');
    return path.startsWith(resolve(dist)+sep)?route.fulfill({path}):route.abort();
  });
  const errors=[];
  page.on('pageerror',err=>errors.push(String(err)));
  page.on('response',r=>{if(r.status()>=400)console.log(r.status(),new URL(r.url()).pathname);});
  const button=name=>page.getByRole('button',{name,exact:true});
  const posted=path=>page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith(path));
  await page.goto(origin+'/workbench/');
  await button('Создать аккаунт').or(button('Загрузить готовый сценарий')).first().waitFor();
  if(await button('Создать аккаунт').isVisible()){
    await button('Создать аккаунт').click();
    await page.getByLabel('Имя пользователя').fill('l1-'+randomBytes(6).toString('hex'));
    await page.getByLabel('Пароль',{exact:true}).fill(randomBytes(20).toString('hex'));
    await button('Зарегистрироваться').click();
  }
  await button('Загрузить готовый сценарий').click();
  const creating=posted('/api/v1/projects');
  await page.getByRole('dialog').getByRole('button',{name:new RegExp('^'+scenario+'[.]')}).click();
  const project=await (await creating).json();
  const scope='/api/v1/projects/'+project.project_id;
  if(scenario==='S08'){
    await button('Вычисления').click();
    await expect(page.locator('.canvas .react-flow__node:visible')).toHaveCount(7);
    const palette=page.locator('#edge-palette'), inspector=page.locator('#edge-inspector');
    if(!await palette.isVisible())await page.getByRole('tab',{name:'Объекты',exact:true}).click();
    const op=Object.values((await readJson(page,'/api/catalogue')).public_operations)
      .find(row=>row.task==='optimize_experiment_system');
    await palette.getByLabel('Поиск операции').fill(op.id);
    await palette.locator('[data-operation="'+op.id+'"]').click();
    const input=inspector.locator('#step-source');
    if(await input.inputValue()!=='world'){
      await input.selectOption('world');
      await button('Подключить данные').click();
    }
    await expect(inspector.getByLabel('Алгоритм из библиотеки')).toHaveValue('nsga');
    await expect(inspector.getByLabel('Размер популяции')).toHaveCount(1);
    await expect(inspector.getByLabel('Размер популяции')).toHaveValue('4');
    await expect(inspector).not.toContainText('Unsupported field schema');
    await expect(inspector.getByLabel('Нижняя граница')).toHaveValue('2');
    await expect(inspector.getByLabel('Верхняя граница')).toHaveValue('4');
    await expect(inspector.getByLabel('Число поколений')).toHaveValue('1');
    const configured=posted('/configure');
    await inspector.getByLabel('Размер популяции').fill('6');
    const version=await (await configured).json();
    expect(version.status).toBe('accepted');
    const branch=scope+'/branches/'+project.branch_id;
    const source=await readJson(page,branch+'/workflow',{object_name:'sunshade-study',revision:version.revision});
    const added=Object.values(source.entity.steps).find(step=>step.attributes?.task==='optimize_experiment_system');
    expect(added.obj).toBe('@world');
    expect(added.attributes.parameters.population).toBe(6);
    expect(source.source_text).toMatch(/['"]population['"]:\s*6/);
    console.log('S08 L1',project.project_id,version.revision,'population 4 → 6');
  }else{
  await button('Вычисления').click();
  await expect(button('L1 · Популяции')).toHaveCount(0);
  await expect(page.locator('.canvas .react-flow__panel').filter({hasText:'Поиск L1'})).toHaveCount(0);
  const opening=posted('/workspaces');
  await button('IDE').click();
  const ws=await (await opening).json();
  const base=scope+'/workspaces/'+ws.id;
  const read=async path=>(await readJson(page,base+'/file',{path})).text;
  const editor=page.locator('.hosted-ide .cm-content');
  async function edit(path,text){
    await page.getByRole('treeitem',{name:path,exact:true}).click();
    await expect(editor).toHaveAttribute('aria-label',path);
    await editor.focus();await page.keyboard.press('Control+a');await page.keyboard.insertText(text);
  }
  await expect(editor).toBeVisible();
  if(!editOnly)await edit('world.py',(await read('world.py')).replace("'iterations': 30, 'repair_steps': 20","'iterations': 1, 'repair_steps': 1"));
  const program=await read('main.py');
  const personal='# Сравнение наблюдений\ndef score(row):\n    return row[0]\n';
  await button('Новый файл').click();
  const file=page.getByLabel('Имя файла',{exact:true});
  await file.fill('variants.py');
  await file.press('Enter');
  await edit('variants.py',personal);
  const saving=posted('/files');
  await button('Сохранить файлы').click();
  expect((await saving).ok()).toBe(true);
  expect(await read('variants.py')).toBe(personal);
  let expected=program;
  if(!editOnly){
    await button('Проверить код').click();
    await expect(page.locator('.hosted-ide .ide-status')).toContainText('Проверка пройдена');
    const applying=posted('/apply');
    await button('Применить вычисления').click();
    const applied=await (await applying).json();
    expect(applied.status).toBe('accepted');
    expected=(await readJson(page,scope+'/branches/'+project.branch_id+'/workflow',
      {object_name:ws.graph_name,revision:applied.revision})).source_text;
  }
  await button('Конструктор').click();
  await button('Вычисления').click();
  const palette=page.locator('#edge-palette');
  if(!await palette.isVisible())await page.getByRole('tab',{name:'Объекты',exact:true}).click();
  await button('+ Поиск L1').click();
  await page.getByLabel('Максимум поколений').fill('2');
  await page.getByRole('group',{name:'Переменные решения',exact:true}).getByLabel('Имя в Python').fill('seed');
  await page.getByLabel('Параметр шага').selectOption('execute/seed');
  await page.getByLabel('Вариант 1 · seed').fill('19');
  await page.getByLabel('Алгоритм Python').fill(`def next_population(rows):
    assert rows[0]['metrics']['duration'] > 0
    return [{'seed': rows[0]['values']['seed'] + 1}]`);
  const configured=posted('/configure');
  await button('Применить поиск L1').click();
  const version=await (await configured).json();
  expect(version.status).toBe('accepted');
  const branch=scope+'/branches/'+project.branch_id;
  const source=await readJson(page,branch+'/workflow',{object_name:ws.graph_name,revision:version.revision});
  expect(source.entity.provenance.l1_search.initial[0].seed).toBe(19);
  expect(source.source_text).toBe(expected);
  expect(source.files['variants.py']).not.toContain('def score(row)');
  expect(source.files['variants.py']).toContain("'seed': 19");
  await page.setViewportSize({width:1920,height:1080});
  await button('IDE').click();
  await page.getByRole('treeitem',{name:'variants.py',exact:true}).click();
  await expect(editor).toContainText('L1_SEARCH');
  await expect(editor).toContainText('def score(row)');
  const merged=await read('variants.py');
  expect(merged).toContain(personal.trimEnd());
  expect(merged).toContain('def next_population(rows)');
  expect(await read('main.py')).toBe(expected);
  await button('Проверить код').click();
  await expect(page.locator('.hosted-ide .ide-status')).toContainText('Проверка пройдена');
  const publish=posted('/apply');
  await button('Применить вычисления').click();
  const published=await (await publish).json();
  expect(published.status).toBe('accepted');
  const verified=await readJson(page,branch+'/workflow',{object_name:ws.graph_name,revision:published.revision});
  expect(verified.files['variants.py']).toBe(merged);
  await button('Запустить поиск L1').click();
  const dialog=page.getByRole('dialog',{name:'Поиск L1'});
  await expect(dialog.getByRole('button',{name:'Поставить варианты в очередь'})).toBeEnabled();
  if(editOnly)console.log('S02 L1 variants.py',project.project_id,version.revision);
  else{
  const job=posted('/jobs');
  await button('Поставить варианты в очередь').click();
  const accepted=await (await job).json();
  console.log('S02 L1',project.project_id,version.revision,accepted.job_id,accepted.revision);
  await expect(dialog).toContainText('Поиск завершён.',{timeout:32000});
  await expect(dialog).toContainText('Поколение 2');
  await expect(dialog).toContainText('"seed":20');
  await expect(dialog).toContainText('COMPLETE');
  await expect(dialog).toContainText('duration');
  console.log(await dialog.innerText());
  expect((await readJson(page,scope+'/branches/'+project.branch_id)).revision).toBe(published.revision);
  }
  }
  expect(errors).toEqual([]);
}catch(error){
  if(page)console.warn((await page.locator('body').innerText()).slice(-1800));
  throw error;
}finally{
  await browser?.close();
  if(server?.exitCode===null){process.kill(-server.pid,'SIGTERM');await new Promise(resolve=>server.once('exit',resolve));}
  if(dir)await rm(dir,{recursive:true,force:true});
}
