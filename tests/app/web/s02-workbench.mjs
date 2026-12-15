import {checkBoards} from './s02-boards.mjs';
import {readFile,writeFile} from 'node:fs/promises';
import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import { readJson } from './browser-read.mjs';

const origin = process.argv[2] ?? 'http://127.0.0.1:8080';
const browser = await chromium.launch({ args: ['--disable-dev-shm-usage'] });
try {
  const view=process.argv[3] ?? 'panels';
  const file=process.env.APS_S02_SESSION;
  const previous=file && await readFile(file,'utf8').then(JSON.parse,error=>{
    if(error.code!=='ENOENT') throw error;
  });
  if(previous) assert.equal(previous.origin,origin);
  const viewport=process.argv[4]==='1920'?{width:1920,height:1080}:{width:1366,height:768};
  const page = await browser.newPage({viewport,storageState:previous?.state});
  const capture=async name=>{
    if (process.env.APS_S02_SCREENSHOTS)
      await page.screenshot({path:'build/screenshots/S02-'+name+'.png',animations:'disabled'});
  };
  const errors=[];
  page.setDefaultTimeout(7500);
  page.on('pageerror', e=>errors.push(String(e)));
  const button = name => page.getByRole('button', { name, exact: true });
  await page.goto(origin+'/workbench/');
  let project=previous?.project;
  if(previous){
    await page.locator('[data-project-id="'+project.project_id+'"]').getByRole('button',{name:'Открыть проект',exact:true}).click();
  }else{
    await expect(page.getByRole('heading', { name: 'Вход в APS' })).toBeVisible();
    await button('Создать аккаунт').click();
    await page.getByLabel('Имя пользователя').fill('scenario-e2e-' + randomBytes(6).toString('hex'));
    await page.getByLabel('Пароль', { exact: true }).fill(randomBytes(24).toString('hex'));
    await button('Зарегистрироваться').click();
    await expect(page.getByRole('heading', { name: 'Проекты APS' })).toBeVisible();

    await button('Загрузить готовый сценарий').click();
    const created = page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/api/v1/projects'));
    await page.getByRole('button',{name:/^S02\./}).click();
    project=await (await created).json();
    if(file) await writeFile(file,JSON.stringify({origin,project,state:await page.context().storageState()}),{mode:0o600});
  }
  console.log(project.project_id, project.branch_id, project.revision);
  await expect(page.locator('.world-node-component').first()).toBeVisible();
  const tab=name=>page.getByRole('tab',{name,exact:true});
  await expect(button('Запустить')).toBeEnabled();
  const align=async locator=>{
    const rects=await locator.locator('button:visible,select:visible,input:visible').evaluateAll(nodes=>nodes.map(node=>{
      const r=node.getBoundingClientRect();return [r.y,r.bottom];
    }));
    assert.ok(rects.length>1);
    console.log('Края полей и кнопок',rects);
    assert.ok(rects.every(([y,b])=>Math.abs(y-rects[0][0])<=1 && Math.abs(b-rects[0][1])<=1));
  };
  if(view==='editing'){
    await (await import('./s02-editing.mjs')).checkEditing(page);
  }else if(view==='folding'){
    await (await import('./s02-folding.mjs')).checkFolding(page);
  }else if(view==='curve'){
    await (await import('./s02-curve.mjs')).checkCurve(page);
  }else if(view==='outputs'){
    await (await import('./s02-outputs.mjs')).checkOutputs(page);
  }else if(view==='files'){
    await (await import('./s02-files.mjs')).checkFiles(page);
  }else if(view==='menus'){
    await tab('Объекты').click();
    await expect(page.getByLabel('Мир проекта',{exact:true})).toBeVisible();
    await expect(page.getByRole('button',{name:'Сохранить мир',exact:true})).toHaveCount(1);
    await button('Вычисления').click();
    await expect(page.locator('#input-object')).toBeHidden();
    await expect(page.locator('.object-list button').first()).toBeVisible();
    await page.getByText('Настроить вход вручную',{exact:true}).click();
    await expect(page.locator('#input-object')).toBeVisible();
    await expect(page.locator('#edge-palette').getByLabel('Имя входа')).toHaveValue('world');
  }else if(view==='shell'){
    const nav=page.getByRole('navigation',{name:'Режим доски'});
    const labels=['Мир и модели','Вычисления','Расписание','Цели','Карта и орбита'];
    await expect(nav.getByRole('button')).toHaveText(labels);
    const line=async n=>(await n.boundingBox()).y;
    assert.ok(await line(button('Python мира'))>await line(button('Мир и модели')));
    await button('Цели').click();
    await expect(page.getByRole('heading',{name:'Список целей'})).toBeVisible();
    await expect(page.locator('dialog[open]')).toHaveCount(0);
    await button('Вычисления').click();
    assert.ok(await line(button('Python вычислений'))>await line(button('Вычисления')));
    await expect(button('Сохранить вычисления')).toHaveCount(0);
    const url='/api/v1/projects/'+project.project_id+'/branches/work';
    const current=async()=>{const state=await readJson(page,url);return state.project.items[state.active_workflow].steps;};
    const initial=await current();
    await tab('Объекты').click();
    await page.getByLabel('Поиск операции').fill('inspect');
    const changes=[];
    page.on('response',r=>{if(r.url().endsWith(url+'/configure') && r.request().method()==='POST'){changes.push(r.status());if(!r.ok())void r.text().then(text=>console.log(text.slice(0,800)));}});
    await page.locator('[data-operation="inspect"]').click();
    await page.keyboard.press('Escape');
    await expect.poll(async()=>Object.keys(await current()).length,{timeout:12000}).toBe(Object.keys(initial).length+1).catch(async e=>{console.log(changes,await page.locator('.status-strip').innerText());throw e;});
    await expect(button('Запустить')).toBeEnabled();
    await page.keyboard.press('Control+z');
    await expect.poll(current,{timeout:12000}).toEqual(initial);
    await expect(button('Запустить')).toBeEnabled();
    assert.deepEqual(changes,[200,200]);
    console.log('Автосохранение и отмена',changes);
  }else if(view==='incomplete'){
    await button('Вычисления').click();
    await tab('Объекты').click();
    const sent=[];
    page.on('request',r=>{if(r.url().endsWith('/configure'))sent.push(r.url());});
    await page.locator('[data-operation="schedule"]').click();
    await page.keyboard.press('Escape');
    await expect(page.locator('.status-strip')).toContainText('Подключите данные');
    await page.waitForTimeout(1600);
    assert.deepEqual(sent,[]);
    await expect(button('Запустить')).toBeDisabled();
    await page.keyboard.press('Control+z');
    await expect(button('Запустить')).toBeEnabled();
  }else if(view==='drop'){
    for(const [mode,source] of [['Мир и модели',button('+ Прибор / сенсор')],['Вычисления',page.locator('[data-operation="schedule"]')]]){
      await button(mode).click();
      await tab('Объекты').click();
      const blocks=page.locator('.canvas .react-flow__node');
      const count=await blocks.count();
      await source.dragTo(page.locator('.canvas'),{targetPosition:{x:885,y:95},steps:15});
      await expect(blocks).toHaveCount(count+1);
      await page.keyboard.press('Escape');
      await page.keyboard.press('Control+z');
      await expect(blocks).toHaveCount(count);
    }
  }else if(view==='boards'){
    await checkBoards(page);
  }else if(['calendar','submit','result'].includes(view)){
    const root='/api/v1/projects/'+project.project_id;
    let job=previous?.job;
    if(view!=='result'){
      if(process.env.APS_SMALL_POOL){
        await tab('Запуск').click();
        await page.getByLabel('Память, MiB',{exact:true}).fill('512');
        await page.getByLabel('Число CPU',{exact:true}).fill('1');
        await tab('Запуск').click();
      }
      const run=page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/jobs'));
      await button('Запустить').click();
      const response=await run;
      assert.ok(response.ok(), await response.text());
      job=(await response.json()).job_id;
      console.log('Задание',job);
      if(file) await writeFile(file,JSON.stringify({origin,project,job,state:await page.context().storageState()}),{mode:0o600});
    }
    assert.ok(job);
    if(view!=='submit'){
      await expect.poll(async()=> (await readJson(page,root+'/jobs/'+job)).status,{timeout:30000}).toMatch(/COMPLETE|FAILED|CANCELLED|PAUSED/);
      const state=await readJson(page,root+'/jobs/'+job);
      assert.equal(state.status,'COMPLETE',JSON.stringify(state.error));
      await button('Расписание').click();
      await expect(page.getByLabel('Задание ветви')).toHaveValue(job,{timeout:10000});
      await expect(button('Открыть результат')).toBeVisible();
      await align(page.locator('.calendar-controls').first());
      const download=page.waitForEvent('download');
      await button('Скачать расписание').click();
      const text=await readFile(await (await download).path(),'utf8');
      assert.match(text,/\n  "actions": \[/);
      assert.ok(JSON.parse(text).actions.length);
      console.log('JSON',text.split('\n').length,'строк');
      await expect(page.locator('.calendar-pane .js-plotly-plot').first()).toBeVisible();
      await capture('schedule');
      await (await import('./s02-calendar.mjs')).checkCalendarChoices(page);
      await button('Карта и орбита').click();
      await expect(button('Открыть результат')).toBeVisible();
      await align(page.locator('.calendar-controls').first());
    }
  }else if(view==='delete'){
    assert.ok(previous?.job);
    await (await import('./s02-deletion.mjs')).checkDeletion(page,previous.job);
  }else if(view==='sources'){
    await button('Цели').click();
    await (await import('./s02-sources.mjs')).checkSources(page);
    await capture('sources');
  }else if(view==='goals'){
    await button('Цели').click();
    const dialog=page.getByRole('region',{name:'Список целей'});
    await align(dialog.locator('.goals-toolbar'));
    await dialog.getByRole('button',{name:/^Открыть цель /}).first().click();
    const duration=dialog.locator('input[id$="_duration_s"]').first();
    const old=Number(await duration.inputValue());
    await duration.fill(String(old+1));
    await duration.blur();
    await expect(duration).toHaveValue(String(old+1));
    await tab('Источники').click();
    await align(dialog.locator('.goals-toolbar'));
    await dialog.locator('tbody tr td:first-child button').first().click();
    const title=dialog.locator('input[id$="_title"]').first();
    await title.fill('Новая цель');
    await title.blur();
    await page.getByRole('button',{name:'Мир и модели',exact:true}).click();
    await page.locator('.board-tools').getByRole('button',{name:'Сохранить мир'}).click();
    await expect(page.locator('.status-strip')).toContainText('Схема вычислений сохранена');
    await page.keyboard.press('Control+z');
    await expect(button('Сохранить мир')).toBeDisabled();
    await button('Вычисления').click();
    await expect(button('Запустить')).toBeEnabled();
    const state=await readJson(page,'/api/v1/projects/'+project.project_id+'/branches/work');
    const changed=Object.values(state.project.items).find(item=>item.data?.components?.some(c=>c.title==='Новая цель'));
    assert.equal(changed?.data.observations[0].duration_s,old+1);
    console.log('Сохранены',state.revision,changed.name,old,old+1);
  }else{
    await capture('world');
    const panel=page.locator('aside:visible');
    const inspect=async name=>{
      const squares=await panel.locator('*').evaluateAll(nodes=>nodes.filter(n=>{
        const r=n.getBoundingClientRect();return r.width && ((n.matches('input[type=checkbox],input[type=radio]') && r.width>24) || (!n.textContent.trim() && (n.matches('button,fieldset,table') || r.width<44 && r.height<44 && getComputedStyle(n).borderTopWidth!=='0px') && !n.querySelector('svg,input,textarea,select')))
      }).map(n=>n.outerHTML.slice(0,200)));
      assert.deepEqual(squares,[],name);
    };
    await tab('Объекты').click();
    await inspect('мир');
    await expect(panel.locator('.operation-list')).toHaveCount(0);
    await tab('Объекты').click();
    for(const kind of ['system','component','operation','model']){
      await page.locator('.world-node-'+kind).first().click();
      await inspect(kind);
      if(kind==='model'){await button('Изменить модель').click();await inspect('model editor');}
      await page.keyboard.press('Escape');
    }
    await button('Вычисления').click();
    await expect(page.locator('.canvas .contract-node').first()).toBeVisible();
    await expect.poll(()=>page.locator('.react-flow__edge-path').count()).toBeGreaterThan(0);
    await capture('workflow');
    await tab('Объекты').click();
    const ops=panel.locator('.operation-list button');
    const short=await ops.count();
    assert.ok(short>=6 && short<12);
    await panel.getByRole('button',{name:/Все операции/}).click();
    assert.ok(await ops.count()>short);
    console.log('Операции',short,await ops.count());
    await tab('Объекты').click();
    for(const node of (await page.locator('.canvas .react-flow__node').all()).slice(1)){
      await node.click();await inspect('step');await page.keyboard.press('Escape');
    }
    await button('Расписание').click();
    await expect(button('Все ветви')).toBeVisible();
    await expect(page.getByRole('region',{name:'Расписание',exact:true})).toBeVisible();
    await expect(page.locator('.calendar-pane input[type=checkbox]:visible')).toHaveCount(0);
  }
  assert.equal(await page.locator('.dv-tab').count(),0);
  assert.deepEqual(errors,[]);
  console.log(view,'PASS');
} finally { await browser.close(); }
