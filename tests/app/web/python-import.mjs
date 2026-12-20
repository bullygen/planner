// Start empty. Only local Python files may supply the observation and its graph.
import assert from 'node:assert/strict';
import {randomBytes} from 'node:crypto';
import {mkdir,readFile,readdir,writeFile} from 'node:fs/promises';
import {join,resolve,sep} from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {screenshots,showCode} from './ide-code.mjs';
import {readJson} from './browser-read.mjs';

const [id='S02',root='http://127.0.0.1:8080',dist]=process.argv.slice(2);
assert.match(id,/^S0[1-9]$/);
const directory=join(process.env.APS_PYTHON_PROJECTS || 'tutorials/scenarios',id);
const paths=(await readdir(directory)).filter(name=>name.endsWith('.py')).sort();
const program=['main.py','world.py'];
assert.deepEqual(paths.filter(path=>path!=='variants.py'),program);
const evidence=process.env.APS_BROWSER_EVIDENCE_DIRECTORY;
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1366,height:768},deviceScaleFactor:screenshots?2:1});
page.setDefaultTimeout(15000);
const errors=[],blocked=[];
page.on('pageerror',error=>errors.push(String(error)));
page.on('request',req=>{
  if(req.method()!=='POST')return;
  const path=new URL(req.url()).pathname;
  if((path==='/api/v1/projects'&&req.postDataJSON()?.scenario)||/\/(jobs|configure|scripts|copy-tutorial)$/.test(path))blocked.push(path);
});
const button=name=>page.getByRole('button',{name,exact:true});
async function post(name,suffix){
  const done=page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname.endsWith(suffix),{timeout:25000});
  await button(name).click();
  const response=await done;
  if(!response.ok())throw Error(suffix+' '+response.status()+' '+(await response.text()).slice(0,700));
  return response.json();
}
try{
  if(dist)await page.route(root+'/workbench/**',route=>{
    const file=resolve(dist,new URL(route.request().url()).pathname.slice('/workbench/'.length)||'index.html');
    return file.startsWith(resolve(dist)+sep)?route.fulfill({path:file}):route.abort();
  });
  await page.goto(root+'/workbench/');
  await button('Создать аккаунт').click();
  const nonce=randomBytes(6).toString('hex');
  await page.getByLabel('Имя пользователя').fill('import-'+nonce);
  await page.getByLabel('Пароль',{exact:true}).fill(randomBytes(23).toString('base64url'));
  await button('Зарегистрироваться').click();
  const title='Своя программа '+id;
  await page.getByLabel('Название проекта').fill(title);
  const created=await post('Создать проект','/api/v1/projects');
  const forked=page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname.endsWith('/branches'));
  await page.locator('[data-project-id="'+created.project_id+'"]').getByRole('button',{name:'Создать мой вариант'}).click();
  const {branch_id}=await (await forked).json();
  const base='/api/v1/projects/'+created.project_id+'/branches/'+branch_id;
  const before=await readJson(page,base);
  assert.deepEqual(Object.keys(before.project.items),['metadata']);
  const ws=await post('IDE','/workspaces');
  assert.equal(ws.empty_program,true);
  const editor=page.locator('.hosted-ide .cm-content');
  await expect(editor).toHaveAttribute('aria-label','main.py');
  async function upload(names){
    const select=page.waitForEvent('filechooser');
    await button('Загрузить файлы').click();
    await (await select).setFiles(names.map(name=>join(directory,name)));
    const dialog=page.getByRole('dialog',{name:'Добавить файлы'});
    for(const name of names)await expect(dialog.getByLabel('Куда добавить '+name)).toHaveValue('text');
    return dialog;
  }
  const dialog=await upload(program);
  await expect(dialog.getByRole('alert')).toHaveCount(0);
  await button('Добавить в проект').click();
  await page.getByRole('treeitem',{name:'main.py',exact:true}).click();
  await expect(editor).toHaveAttribute('aria-label','main.py');
  await expect(editor).not.toContainText('Пользовательская программа APS');
  await upload(['main.py']);
  await expect(button('Добавить в проект')).toBeDisabled();
  await dialog.getByRole('button',{name:'Закрыть'}).click();
  await post('Сохранить файлы','/files');
  const checked=await post('Проверить код','/validate');
  assert.equal(checked.status,'valid');
  assert.equal((await readJson(page,base)).revision,before.revision);
  const applied=await post('Применить вычисления','/apply');
  assert.equal(applied.status,'accepted');
  const branch=await readJson(page,base);
  const graph=branch.active_workflow;
  assert.equal(branch.revision,applied.revision);
  assert.equal(graph,checked.entity.name);
  const source=await readJson(page,base+'/workflow',{revision:branch.revision,object_name:graph});
  if(evidence){
    await mkdir(evidence,{recursive:true});
    await writeFile(join(evidence,id+'-accepted.json'),JSON.stringify(branch));
    await writeFile(join(evidence,id+'-source.json'),JSON.stringify(source));
  }
  assert.deepEqual(Object.keys(source.files).sort(),program);
  for(const name of program)assert.deepEqual(source.files[name],await readFile(join(directory,name),'utf8'));
  const files={...source.files};
  if(paths.includes('variants.py')){
    await upload(['variants.py']);
    await button('Добавить в проект').click();
    await post('Сохранить файлы','/files');
    assert.equal((await readJson(page,base)).revision,applied.revision);
    const script=await readJson(page,'/api/v1/projects/'+created.project_id+'/workspaces/'+ws.id+'/file',{path:'variants.py'});
    assert.equal(script.text,await readFile(join(directory,'variants.py'),'utf8'));
    files['variants.py']=script.text;
  }
  await showCode(page,id,'import',files);
  const steps=Object.keys(branch.project.items[graph].steps);
  assert.deepEqual(Object.keys(source.source_map).sort(),[...steps].sort());
  assert.deepEqual(blocked,[]);
  await button('Инструменты IDE').click();
  await page.getByText('Принятый код вычислений',{exact:true}).click();
  const nav=page.getByRole('navigation',{name:'Шаги в исходнике'});
  await expect(nav.locator('button[aria-pressed]')).toHaveCount(steps.length);
  await nav.locator('button[aria-pressed]').first().click();
  const area=page.locator('.source-fallback textarea');
  await expect(area).toBeFocused();
  const fragment=await area.evaluate(el=>el.value.slice(el.selectionStart,el.selectionEnd));
  assert.match(fragment,/planner\.\w+\(/);
  await button('Показать блок на доске').click();
  await expect(button('Вычисления')).toHaveAttribute('aria-pressed','true');
  const all=button('Все шаги');
  if(await all.isVisible())await all.click();
  const nodes=page.locator('.canvas .react-flow__node');
  for(const key of steps)await expect(nodes.and(page.locator('[data-id="'+key+'"]'))).toHaveCount(1);
  const selected=fragment.match(/^\s*(\w+)\s*=/)?.[1];
  assert.ok(selected && steps.includes(selected),fragment);
  await expect(page.locator('.canvas .react-flow__node.selected[data-id="'+selected+'"]')).toHaveCount(1);
  if(id==='S02' && process.env.APS_RETURN_CHECK==='1'){
    const palette=page.locator('#edge-palette');
    if(!await palette.isVisible())await page.getByRole('tab',{name:'Объекты',exact:true}).click();
    await palette.getByText('Результат функции',{exact:true}).click({timeout:4000});
    const result=palette.getByLabel('Форма результата');
    const choose=async(field,value,expected)=>{
      const saved=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith('/configure'));
      if(value===null)await field.click();else await field.selectOption(value);
      const response=await saved;
      assert.ok(response.ok(),await response.text());
      const accepted=await readJson(page,base+'/workflow',{object_name:graph,revision:(await response.json()).revision});
      assert.deepEqual(accepted.entity.provenance.python_return,expected);
      return accepted.source_text;
    };
    await expect(result).toHaveValue('tuple');
    assert.match(await choose(button('Поднять результат 2'),null,['execute','check','measure','estimate']),
      /return execute, check, measure, estimate\s*$/);
    assert.match(await choose(result,'one','execute'),/return execute\s*$/);
    assert.match(await choose(palette.getByLabel('Результат 1'),'estimate','estimate'),/return estimate\s*$/);
    assert.match(await choose(result,'tuple',['estimate']),/return estimate,\s*$/);
    await button('IDE').click();
    await page.getByRole('treeitem',{name:'main.py',exact:true}).click();
    await expect(editor).toContainText('return estimate,');
    await button('Конструктор').click();
  }
  await button('Мир и модели').click();
  await expect(page.locator('.world-canvas .react-flow__node[data-id^="component:"]').first()).toBeVisible();
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({id,project:created.project_id,branch:branch_id,graph,paths,steps,fragment}));
}finally{await browser.close();}
