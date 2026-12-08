// One scenario per bounded Chromium run. Measures the published manual assembly route.
import assert from 'node:assert/strict';
import {randomBytes} from 'node:crypto';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const scenario=process.argv[2];
const prefix=process.argv[3] || 'http://127.0.0.1:8080';
const networks=['S03','S06','S07'];
const fleets=['S04','S05','S09'];
assert.match(scenario ?? '',/^S0[1-9]$/);
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1600,height:1000}});
page.setDefaultTimeout(5000);
const button=name=>page.getByRole('button',{name,exact:true});
const counts={panels:0,lists:0,inputs:0,choices:0};
const labels={spacecraft:'Космический аппарат',antenna:'Антенна',instrument:'Прибор / сенсор',sky_source:'Источник / цель',transmitter:'Передатчик',receiver:'Приёмник'};
async function palette() {
  const tab=page.getByRole('tab',{name:'Объекты',exact:true});
  if (await tab.getAttribute('aria-selected')!=='true') { await tab.click(); counts.panels++; }
}
async function set(control,value) {
  await control.click(); await control.fill(String(value)); counts.inputs++;
}
async function pick(control,value) {
  await control.click(); counts.lists++;
  await control.selectOption(value); await control.press('Escape');counts.choices++;
}
const settings=page.locator('#edge-inspector');
try {
  await page.goto(prefix+'/workbench/');
  await button('Создать аккаунт').click();
  const id=randomBytes(6).toString('hex');
  await page.getByLabel('Имя пользователя').fill('composition-'+id);
  await page.getByLabel('Пароль',{exact:true}).fill(randomBytes(24).toString('hex'));
  await button('Зарегистрироваться').click();
  const title='Ручная сборка '+scenario+' '+id;
  await page.getByLabel('Название проекта').fill(title);
  await button('Создать проект').click();
  const project=page.locator('.project-list li').filter({hasText:title});
  const loaded=page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/runtime-catalogue'),{timeout:18000});
  await project.getByRole('button',{name:'Создать мой вариант'}).click();
  const runtime=await loaded;assert.ok(runtime.ok(),(await runtime.text()).slice(0,500));
  assert.ok((await runtime.json()).form_schemas['input:experiment_system'],'Форма мира отсутствует в каталоге');

  await expect(page.getByRole('tab',{name:'Объекты',exact:true})).toBeVisible();
  await page.evaluate(()=>{window.assemblyClicks=0;document.addEventListener('click',()=>window.assemblyClicks++,true);});
  const started=Date.now();
  await palette(); await button('Создать мир').click();
  const carrier=networks.includes(scenario)?['antenna','antenna','antenna']:fleets.includes(scenario)?['spacecraft','spacecraft','antenna']:scenario==='S01'?['spacecraft','antenna']:['spacecraft'];
  const sharesStation=fleets.includes(scenario);
  const detectors=sharesStation?2:carrier.length;
  const components=[...carrier,...Array(detectors).fill('instrument'),...(sharesStation?['transmitter','transmitter','receiver']:[]),'sky_source',...(scenario==='S02'?['sky_source']:[])];
  for (const kind of components) await button('+ '+labels[kind]).click();
  await expect(page.locator('.world-component-menu')).toBeVisible();
  const relations=[];
  const carriers=carrier.map((kind,index)=>kind+'_'+carrier.slice(0,index+1).filter(t=>t===kind).length);
  for (let i=0;i<detectors;i++) relations.push(['mount','instrument_'+(i+1),carriers[i]]);
  if (sharesStation) relations.push(['mount','transmitter_1',carriers[0]],['mount','transmitter_2',carriers[1]],
    ['mount','receiver_1',carriers[2]],['link-out','transmitter_1','receiver_1'],['link-out','transmitter_2','receiver_1']);
  const palettePanel=page.locator('#edge-palette');
  for (const [relation,from,to] of relations) {
    await palette();
    const connector=palettePanel.locator('details').filter({has:page.locator('#world-relation')});
    if (await connector.getAttribute('open')===null) { await connector.locator('summary').click();counts.panels++; }
    const select=page.locator('#world-relation');
    if (await select.inputValue()!==relation) await pick(select,relation);
    await pick(page.locator('#world-source'),from);
    await pick(page.locator('#world-target'),to);
    await button('Создать связь').click();
  }
  // Sketch all components, connections and calculations before entering any physical field.
  await button('Добавить планирование и исполнение').click();
  assert.equal(counts.inputs,0);
  const sketchSeconds=(Date.now()-started)/1000;
  await button('Вычисления').click();
  const codeRequested=Date.now();
  await button('Python графа').click();
  const code=page.getByRole('region',{name:'Исходник черновика'});
  await expect(code).toContainText('planner.prepare(world)',{timeout:15000});
  const codeSeconds=(Date.now()-codeRequested)/1000;
  await expect(code).toContainText('planner.simulate(');
  await expect(button('Сохранить граф')).toBeDisabled();
  const draftCode=await code.innerText(), graphName=await page.getByLabel('Название графа').inputValue();
  await button('IDE').click();
  await expect(page.locator('.source-view')).toBeVisible();
  await button('Конструктор').click();
  await expect(page.getByLabel('Название графа')).toHaveValue(graphName);
  await expect(code).toHaveText(draftCode);
  await button('Мир и модели').click();
  await expect(page.locator('.world-node-component')).toHaveCount(components.length);

  await palette();await button('Программа и общие настройки мира').click();
  await set(settings.locator('#input_experiment_system_data_epoch_utc'),'2025-01-01T00:00:00Z');
  await set(settings.locator('#input_experiment_system_data_horizon_s'),86400);
  // The missing fields in each original mounting can now be completed independently.
  for(let i=0;i<relations.filter(([kind])=>kind==='mount').length;i++){
    await page.locator('.board-modes').getByRole('button',{name:'Сохранить мир'}).click();
    await page.locator('.world-issues button').first().click();
    const field=key=>settings.locator('input[id$="_'+key+'"]');
    for(let j=0;j<3;j++)await set(field('position_m_'+j),0);
    for(let j=0;j<4;j++)await set(field('quaternion_wxyz_'+j),j===0?1:0);
  }
  const response=()=>page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname.endsWith('/configure'));
  const worldSaved=response();
  await page.locator('.board-modes').getByRole('button',{name:'Сохранить мир'}).click();
  assert.ok((await worldSaved).ok());
  const graphSaved=response(); await button('Сохранить граф').click();
  const r=await graphSaved;assert.ok(r.ok());
  const {revision}=await r.json();
  const branch=await page.evaluate(async url=>(await fetch(url)).json(),r.url().replace(/\/configure$/,''));
  const world=Object.values(branch.project.items).find(v=>v.format_id==='experiment-system-1.0');
  assert.equal(world.data.components.length,components.length);
  assert.equal(world.data.mounts.length,relations.filter(row=>row[0]==='mount').length);
  assert.equal(world.data.connections.length,relations.filter(row=>row[0]==='link-out').length);
  assert.equal(Object.keys(Object.values(branch.project.items).find(v=>v.type==='PipelineDefinition').steps).length,3);
  console.log(JSON.stringify({scenario,revision,sketchSeconds, codeSeconds,clicks:await page.evaluate(()=>window.assemblyClicks),...counts}));
 } catch(error) {
  console.error('Экран при ошибке:',(await page.locator('body').innerText()).slice(0,1600));
  throw error;
} finally {await browser.close();}
