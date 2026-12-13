// Register a real C04 variant, choose it on the board, and read the accepted Python workspace.
import assert from 'node:assert/strict';
import {randomBytes} from 'node:crypto';
import {mkdir,readFile,writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {readJson} from './browser-read.mjs';
import {findTechnicalLabels} from './menu-labels.mjs';

const [scenario,root,c04]=process.argv.slice(2);
assert.ok(['S01','S03','S09'].includes(scenario) && root && c04,'Укажите опыт, адрес APS и исходный каталог C04');
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1600,height:1060}});
page.setDefaultTimeout(7500);
const btn=name=>page.getByRole('button',{name,exact:true});
const posted=path=>page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname.endsWith(path));
try{
  await page.goto(root+'/workbench/');
  await btn('Создать аккаунт').click();
  await page.getByLabel('Имя пользователя').fill('tables-'+randomBytes(8).toString('hex'));
  await page.getByLabel('Пароль',{exact:true}).fill(randomBytes(24).toString('base64url'));
  await btn('Зарегистрироваться').click();
  await btn('Загрузить готовый сценарий').click();const creating=posted('/api/v1/projects');
  await page.getByRole('dialog').getByRole('button',{name:new RegExp('^'+scenario+'\\.')}).click();
  const made=await (await creating).json();
  await expect(btn('Мир и модели')).toBeVisible();
  const base='/api/v1/projects/'+made.project_id+'/branches/'+made.branch_id;
  const original=await readJson(page,base), before=original.project.items;
  assert.equal(original.active_workflow,made.graph);
  const start=before[made.world];
  function references(world,items){
    if(scenario==='S09')return world.data.joint_science.config.delay_model.file_refs;
    const owner=world.data.model_bindings.find(binding=>items[binding.input_ref]?.scenario?.config?.science?.delay_model);
    return items[owner.input_ref].scenario.config.science.delay_model.file_refs;
  }
  const old=references(start,before);assert.equal(Object.keys(old).length,5);
  // Add a distinct, correctly formatted alternative, shifting DUT1 at this epoch by 15 ms.
  const midnight=Date.parse(start.data.epoch_utc.slice(0,10)+'T00:00:00Z');
  assert.ok(Number.isFinite(midnight),start.data.epoch_utc);
  const day=Math.floor(midnight/86400000)+40587;let touched=0;
  const content=(await readFile(c04,'utf8')).split('\n').map(line=>{
    const f=line.trim().split(/\s+/);
    if(f[3]!==String(day) && f[3]!==String(day+1))return line;
    assert.ok(Number.isFinite(Number(f[6])));touched++;
    return line.replace(f[6],(Number(f[6])+.015).toFixed(7));
  }).join('\n');
  assert.equal(touched,2);
  await btn('Сменить проект').click();
  const card=page.locator('[data-project-id="'+made.project_id+'"]');
  await card.getByRole('button',{name:'Входные файлы',exact:true}).click();
  await page.getByLabel('Научный файл').setInputFiles({name:'C04.cat',mimeType:'text/plain',buffer:Buffer.from(content)});
  const logical='Измерения/C04.cat';await page.getByLabel('Имя файла в проекте').fill(logical);
  const uploading=posted('/inputs');await btn('Загрузить файл').click();
  const upload=await uploading;assert.ok(upload.ok(),String(upload.status()));const first=await upload.json();
  await btn('Заменить этот файл').click();
  await page.getByLabel('Научный файл').setInputFiles({name:'new.cat',mimeType:'text/plain',buffer:Buffer.from(content+'\n')});
  await expect(page.getByLabel('Имя файла в проекте')).toHaveValue(logical);
  const replacing=posted('/inputs');await btn('Заменить файл').click();
  const replaced=await replacing;assert.ok(replaced.ok(),String(replaced.status()));
  const alternate=await replaced.json();
  assert.notDeepEqual(first,alternate);
  await expect(page.getByRole('link',{name:'Скачать файл'})).toHaveAttribute('href',new RegExp(alternate.sha256+'$'));
  assert.notDeepEqual(alternate,old.eop);
  await btn('К проектам').click();await page.getByLabel('Рабочая ветвь').fill(made.branch_id);
  await card.getByRole('button',{name:'Открыть рабочую ветвь',exact:true}).click();await btn('Мир и модели').click();
  const objects=page.getByRole('tab',{name:'Объекты',exact:true});
  if(await objects.getAttribute('aria-selected')!=='true')await objects.click();
  const palette=page.locator('#edge-palette');
  await palette.getByLabel('Сохранённый состав',{exact:true}).selectOption(made.world);
  let properties=palette;
  if(scenario==='S03'){
    await objects.click();
    const canvas=page.locator('.world-canvas');
    await canvas.locator('.react-flow__controls-fitview').click();
    const owner=start.data.model_bindings.find(binding=>before[binding.input_ref]?.scenario?.config?.science?.delay_model);
    await canvas.locator('.react-flow__node[data-id="model:'+owner.input_ref+'"]').click();
    properties=page.locator('#edge-inspector');
  }
  await properties.getByText('Таблицы физической модели',{exact:true}).click();
  await properties.getByLabel('Назначение таблицы').selectOption({label:'Ориентация Земли (C04)'});
  await properties.getByLabel('Зарегистрированный файл').selectOption(logical);
  assert.deepEqual(await findTechnicalLabels(page),[]);
  await properties.getByRole('button',{name:'Применить таблицу к миру'}).click();
  const worldSave=page.locator('.board-modes').getByRole('button',{name:'Сохранить мир',exact:true});
  await expect(worldSave).toBeEnabled();
  const saving=posted('/configure');await worldSave.click();const saved=await saving;
  assert.ok(saved.ok());const newWorld=saved.request().postDataJSON().entity.name;
  const after=(await readJson(page,base)).project.items;
  assert.deepEqual(references(after[newWorld],after),{...old,eop:alternate});
  assert.deepEqual(references(after[made.world],after),old);
  await btn('Python мира').click();const code=page.getByLabel('Код мира на Python');
  await expect.poll(()=>code.inputValue()).toContain("world.input_file('"+logical+"')");
  await btn('Вычисления').click();
  // Open the IDE while the graph's new binding is still on its way from the server.
  const expectedGraph=made.graph;
  const waiting=page.waitForRequest(req=>new URL(req.url()).pathname.endsWith('/workflow-bindings') &&
    new URL(req.url()).searchParams.get('object_name')===expectedGraph);
  let release;
  const gate=new Promise(resolve=>{release=resolve;});
  await page.route('**/workflow-bindings?**',async route=>{
    if(new URL(route.request().url()).searchParams.get('object_name')===expectedGraph)await gate;
    await route.continue();
  });
  const graphSave=posted('/configure');await btn('Сохранить вычисления').click();const savedGraph=await graphSave;
  assert.ok(savedGraph.ok());const graph=savedGraph.request().postDataJSON().entity.name;
  assert.equal(graph,made.graph);
  const accepted=await savedGraph.json();assert.equal(accepted.status,'accepted');
  try{
    await waiting;
    await btn('IDE').click();
    await expect(btn('IDE')).toHaveAttribute('aria-pressed','true');
  }finally{release();}
  assert.equal((await readJson(page,base)).active_workflow,graph);
  await page.getByText('Файлы и задания',{exact:true}).click();
  await page.getByText('Рабочая область и Git',{exact:true}).click();
  const workspaceRequest=posted('/workspaces');
  await btn('Создать или открыть рабочую область').click();
  const opened=await workspaceRequest, box=await opened.json();
  assert.ok(opened.ok(),box.message);assert.equal(box.graph_name,graph);assert.equal(box.base_revision,accepted.revision);
  const file=await readJson(page,'/api/v1/projects/'+made.project_id+'/workspaces/'+box.id+'/file',{path:'world.py'});
  assert.ok(file.text.includes("world.input_file('"+logical+"')"));
  assert.equal((file.text.match(/world\.input_file\(/g)??[]).length,5);
  const measured={scenario,selected:logical,otherRolesPreserved:4,graph,pythonFile:'world.py',epoch:start.data.epoch_utc,dut1Shift_s:.015};
  const evidence=process.env.APS_BROWSER_EVIDENCE_DIRECTORY;
  if(evidence){
    await mkdir(evidence,{recursive:true,mode:0o700});
    const receipt={...measured,project:made.project_id,branch:made.branch_id,world:newWorld,workspace:box.id,
      originalFiles:old,selectedFiles:references(after[newWorld],after)};
    await writeFile(join(evidence,scenario+'-file-choice.json'),JSON.stringify(receipt),{mode:0o600});
    await writeFile(join(evidence,scenario+'-session.json'),JSON.stringify(await page.context().storageState()),{mode:0o600});
  }
  console.log(JSON.stringify(measured));
}finally{await browser.close();}
