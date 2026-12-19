// Pass an APS instance with the installed L1–L5 tutorials. No application jobs are submitted.
import {randomBytes} from 'node:crypto';
import {resolve,sep} from 'node:path';
import {readFile} from 'node:fs/promises';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {readJson} from './browser-read.mjs';

const [origin,mode,program,dist]=process.argv.slice(2);
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1366,height:768}});
page.setDefaultTimeout(9500);
const btn=name=>page.getByRole('button',{name,exact:true});
const posted=path=>page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith(path),{timeout:15000});
const region=page.getByRole('region',{name:'Конфигурация входа'});
const panel=region.locator('.module-panel');
const select=kind=>panel.locator('[data-engine-role="'+kind+'"]');
const field=key=>panel.locator('[data-module-parameter="'+key+'"]');
async function reply(pending){
  const response=await pending;
  if(!response.ok())throw Error(String(response.status())+' '+await response.text());
  return response.json();
}
try{
  if(dist&&new URL(origin).hostname==='127.0.0.1')await page.route(origin+'/workbench/**',route=>{
    const file=resolve(dist,new URL(route.request().url()).pathname.slice('/workbench/'.length)||'index.html');
    return file.startsWith(resolve(dist)+sep)?route.fulfill({path:file}):route.abort();
  });
  await page.goto(origin+'/workbench/');
  await btn('Создать аккаунт').click();
  await page.getByLabel('Имя пользователя').fill('external-'+randomBytes(6).toString('hex'));
  await page.getByLabel('Пароль',{exact:true}).fill(randomBytes(23).toString('base64url'));
  await btn('Зарегистрироваться').click();
  if(mode==='S03'){
    await btn('Загрузить готовый сценарий').click();
    const creating=posted('/api/v1/projects');
    await page.getByRole('dialog').getByRole('button',{name:/^S03\./}).click();
    const project=await reply(creating);
    const base='/api/v1/projects/'+project.project_id+'/branches/'+project.branch_id;
    await page.locator('.world-canvas .react-flow__node[data-id="component:KALYAZIN"]').click();
    await expect(region).toBeVisible();
    await panel.locator('summary').first().click();
    await expect(select('scheduler').locator('option[value="example-scipy-assignment"]')).toHaveCount(1);
    await expect(select('twin').locator('option[value="example-mujoco"]')).toHaveCount(0);
    for(const [role,id,argument] of [['outer','example-scipy-de','maxiter'],['observation','example-spectrum-observation'],
      ['science','example-spectrum-fit','max_nfev']]){
      await select(role).selectOption(id);
      await expect(select(role)).toHaveValue(id);
      if(argument)await expect(field(argument).locator('input')).toBeVisible();
    }
    // A scheduled network isn't the spectrum exercise. Restore its original processing.
    const before=(await readJson(page,base)).project.items['earth-rotation-session'].scenario;
    for(const role of ['outer','observation','science'])await select(role).selectOption(before.profile[role]??'');
    await select('scheduler').selectOption('example-scipy-assignment');
    await field('slot_duration_s').locator('input').fill('40');
    await select('training').selectOption('example-external-ppo');
    await field('steps').locator('input').fill('12');
    for(const [key,items] of [['slots_s',[40,80,120]],['durations_s',[20,24]]]){
      const table=field(key);
      for(const value of items){
        await table.getByLabel('Новое значение').fill(String(value));
        await table.getByRole('button',{name:'Добавить',exact:true}).click();
      }
      await expect(table.locator('textarea')).toHaveCount(0);
    }
    const modelSave=posted('/configure');
    await region.getByRole('button',{name:'Сохранить и подключить копию'}).click();
    await reply(modelSave);
    const worldSave=posted('/configure');
    await page.locator('.board-tools').getByRole('button',{name:'Сохранить мир'}).click();
    await reply(worldSave);
    const accepted=await reply(posted('/configure'));
    const source=await readJson(page,base+'/workflow',{object_name:project.graph,revision:accepted.revision});
    const items=(await readJson(page,base)).project.items;
    const scene=items[items[source.bindings.world].data.model_bindings[0].input_ref].scenario;
    expect(scene.profile.scheduler).toBe('example-scipy-assignment');
    expect(scene.config.training_module).toBe('example-external-ppo');
    expect(scene.config.module_parameters['example-scipy-assignment']).toEqual({slots_s:[40,80,120],slot_duration_s:40});
    expect(scene.config.module_parameters['example-external-ppo']).toEqual({steps:12,durations_s:[20,24]});
    expect(items['earth-rotation-session'].scenario).toEqual(before);
    const python=source.files['world.py'];
    expect(python).toContain('example-scipy-assignment');
    expect(python).toContain('example-external-ppo');
    expect(python).toMatch(/['"]slots_s['"]:\s*\[\s*40(?:\.0)?,\s*80(?:\.0)?,\s*120(?:\.0)?\s*\]/);
    expect(python).toMatch(/['"]durations_s['"]:\s*\[\s*20(?:\.0)?,\s*24(?:\.0)?\s*\]/);
    console.log('S03',project.project_id,accepted.revision,scene.config.module_parameters);
  }else if(mode==='direct'){
    await page.getByLabel('Название проекта').fill('Модели планирования');
    const creation=posted('/api/v1/projects');
    await btn('Создать проект').click();
    const project=await reply(creation);
    await btn('Создать мой вариант').click();
    const opening=posted('/workspaces');
    await btn('IDE').click();
    const ws=await reply(opening);
    const editor=page.locator('.hosted-ide .cm-content');
    await expect(editor).toBeVisible();
    if(!ws.files['main.py']){
      await btn('Новый файл').click();
      await page.getByLabel('Имя файла',{exact:true}).fill('main.py');
      await page.keyboard.press('Enter');
    }
    await page.getByRole('treeitem',{name:'main.py',exact:true}).click();
    await expect(editor).toHaveAttribute('aria-label','main.py');
    await editor.focus();
    await page.keyboard.press('Control+a');
    await page.keyboard.insertText(await readFile(program,'utf8'));
    const saved=posted('/files');
    await btn('Сохранить файлы').click();
    await reply(saved);
    await btn('Проверить код').click();
    await expect(page.locator('.hosted-ide .ide-status')).toContainText('Проверка пройдена');
    const applying=posted('/apply');
    await btn('Применить вычисления').click();
    const accepted=await reply(applying);
    expect(accepted.status).toBe('accepted');
    await btn('Конструктор').click();
    await btn('Вычисления').click();
    const canvas=page.locator('.canvas');
    await canvas.locator('.react-flow__node[data-id="mechanism"]').click();
    await panel.locator('summary').first().click();
    await expect(select('twin')).toHaveValue('example-mujoco');
    await select('twin').selectOption('example-mujoco');
    await expect(select('twin').locator('option[value="antenna"]')).toHaveCount(0);
    await expect(select('scheduler')).toHaveValue('example-mujoco-gds');
    console.log('L3',accepted.revision);
    const node=id=>canvas.locator('.react-flow__node[data-id="'+id+'"]');
    await node('result').click();
    await expect(page.locator('#edge-inspector')).toContainText('example-scipy-de');
    await expect(page.locator('#edge-inspector [data-module-parameter=maxiter] input')).toHaveValue('0');
    await node('model').click();
    await expect(page.locator('#edge-inspector [data-argument=module] select')).toContainText('example-external-ppo');
    await node('antenna').click();
    await panel.locator('summary').first().click();
    await expect(select('outer')).toHaveValue('example-scipy-de');
    await expect(field('steps').locator('input')).toHaveValue('4');
    const base='/api/v1/projects/'+project.project_id+'/branches/work';
    const current=await readJson(page,base);
    const readSource=revision=>readJson(page,base+'/workflow',{object_name:current.active_workflow,revision});
    const old=await readSource(current.revision);
    await btn('IDE').click();
    await page.getByRole('treeitem',{name:'main.py',exact:true}).click();
    await expect(editor).toHaveAttribute('aria-label','main.py');
    await editor.focus();
    await page.keyboard.press('Control+a');
    const code=old.files['main.py'].replace('steps=4','steps=8').replace(/'steps':\s*4\b/,"'steps': 8");
    expect(code).not.toEqual(old.files['main.py']);
    await page.keyboard.insertText(code);
    await btn('Конструктор').click();
    await expect(btn('Предпросмотр из IDE')).toHaveAttribute('aria-pressed','true',{timeout:12000});
    await btn('Вычисления').click();
    await node('antenna').click();
    if(!await field('steps').locator('input').isVisible())await panel.locator('summary').first().click();
    await expect(field('steps').locator('input')).toHaveValue('8');
    expect((await readJson(page,base)).revision).toBe(current.revision);
    await btn('IDE').click();
    const resaved=posted('/files');
    await btn('Сохранить файлы').click();
    await reply(resaved);
    await btn('Проверить код').click();
    await expect(btn('Применить вычисления')).toBeEnabled();
    const edited=posted('/apply');
    await btn('Применить вычисления').click();
    const version=await reply(edited);
    expect(version.status).toBe('accepted');
    await btn('Конструктор').click();
    await btn('Вычисления').click();
    await expect(node('antenna')).toContainText('копия');
    await node('antenna').click();
    if(!await field('steps').locator('input').isVisible())await panel.locator('summary').first().click();
    await expect(field('steps').locator('input')).toHaveValue('8');
    const preview=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith('/live-preview')&&
      !!r.request().postDataJSON().board?.inputs?.antenna,{timeout:11000});
    await field('steps').locator('input').fill('12');
    expect((await reply(preview)).status).toBe('ready');
    expect((await readJson(page,base)).revision).toBe(version.revision);
    const copying=posted('/configure');
    await region.getByRole('button',{name:'Сохранить и подключить копию'}).click();
    await reply(copying);
    const configured=await reply(posted('/configure'));
    const updated=await readSource(configured.revision);
    expect(updated.files['main.py']).toMatch(/'steps':\s*12\b/);
    const data=(await readJson(page,base)).project.items;
    expect(data[updated.bindings.antenna].scenario.config.module_parameters['example-external-ppo'].steps).toBe(12);
    expect(data[old.bindings.antenna].scenario.config.module_parameters['example-external-ppo'].steps).toBe(4);
    await page.goto(origin+'/workbench/');
    await page.getByLabel('Рабочая ветвь').fill('work');
    await page.locator('[data-project-id="'+project.project_id+'"]').getByRole('button',
      {name:'Открыть рабочую ветвь',exact:true}).click();
    await btn('Вычисления').click();
    await node('antenna').click();
    await panel.locator('summary').first().click();
    await expect(field('steps').locator('input')).toHaveValue('12');
    console.log('L3, L5',project.project_id,accepted.revision,configured.revision);
  }else throw Error('Укажите S03 или direct');
} catch(error){
  console.warn((await page.locator('body').innerText()).slice(-1400));
  throw error;
} finally{await browser.close();}
