// Run against the full local Docker installation. Uses a separate test account and an editable example.
import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import {execFileSync} from 'node:child_process';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

async function checkPassport(page, input, response, button) {
  // Seed the separate test project with a versioned operator passport.
  const path=response.url();
  const registry={schema_version:'parameter-registry-1.0',configuration_id:'bench-solar',registry_id:'solar-test',revision:3,
    model_fidelity:'parameter_only',validity_scope:'structural',parameters:[{parameter_id:'solar.array_area',label:'Площадь панелей',
    quantity:'area',unit:'m2',value:7.5,parameter_bounds:null,source_kind:'user_assumption',calibration_status:'not_calibrated',
    coverage:['bench-solar'],model_assumptions:['Учебный ввод'],source_url_or_ref:'test-measurement',retrieval_date:'2026-12-08'}]};
  const prepare='import json,sys; from planner.plugins.parameters import ParameterRegistry,registry_product; print(json.dumps(registry_product(ParameterRegistry.from_dict(json.load(sys.stdin)),name="solar-passport").to_dict()))';
  const entity=JSON.parse(execFileSync('build/checks/app/venv/bin/python',['-I','-c',prepare],{input:JSON.stringify(registry),encoding:'utf8'}));
  await page.getByRole('combobox',{name:'Форма конфигурации',exact:true}).selectOption('');
  await page.locator('#configuration-json').fill(JSON.stringify(entity));
  const created=page.waitForResponse(r=>r.request().method()==='POST' && r.url()===path);
  await button('Сохранить объект').click();
  const added=await created;assert.ok(added.ok(),await added.text());
  const passportRevision=(await added.json()).revision;
  await page.getByRole('tab',{name:'Объекты',exact:true}).click();
  await page.locator('.world-canvas:visible .react-flow__node[data-id="model:'+input.name+'"]').click();
  await button('Новая версия модели').click();
  await page.getByRole('combobox',{name:'Паспорт параметров аппарата',exact:true}).selectOption('solar-passport');
  await expect(page.getByText('bench-solar, версия 3',{exact:true})).toBeVisible();
  await expect(page.getByText(/Площадь панелей: 7.5 m2/)).toBeVisible();
  await button('Перенести значения в черновик').click();
  const configured=page.waitForResponse(r=>r.request().method()==='POST' && r.url()===path);
  await button('Сохранить конфигурацию').click();
  const r=await configured;assert.ok(r.ok(),await r.text());
  const name=r.request().postDataJSON().entity.name;
  const branch=await page.evaluate(async url=>(await fetch(url)).json(),path.replace(/\/configure$/,''));
  assert.equal(branch.project.items[name].scenario.config.resources.solar_array.area_m2,7.5);
  assert.equal(branch.project.items[name].provenance.parameter_source.revision,3);
  assert.equal(branch.project.items[name].provenance.parameter_source.project_revision,passportRevision);
  console.log('Паспорт, версия 3, 7.5 m2',branch.revision);
}

const browser = await chromium.launch({ args: ['--disable-dev-shm-usage'] });
try {
  const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
  page.setDefaultTimeout(6000);
  const button = name => page.getByRole('button', { name, exact: true });
  await page.goto('http://127.0.0.1:8080/workbench/');
  await expect(page.getByRole('heading', { name: 'Вход в APS' })).toBeVisible();
  await button('Создать аккаунт').click();
  await page.getByLabel('Имя пользователя').fill('scenario-e2e-' + randomBytes(6).toString('hex'));
  await page.getByLabel('Пароль', { exact: true }).fill(randomBytes(24).toString('hex'));
  await button('Зарегистрироваться').click();
  await expect(page.getByRole('heading', { name: 'Проекты APS' })).toBeVisible();

  const scenario=process.argv[2] ?? 'S01';
  await button('Загрузить готовый сценарий').click();
  const created=page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname==='/api/v1/projects');
  await page.getByRole('dialog').getByRole('button', { name: new RegExp('^'+scenario) }).click();
  const project=await (await created).json();
  const data=await page.evaluate(async p=>(await fetch('/api/v1/projects/'+p.project_id+'/branches/'+p.branch_id)).json(),project);
  await expect(page.getByLabel('Имя версии графа')).toHaveValue(project.graph);
  await expect(page.locator('.world-canvas:visible')).toBeVisible();
  if (scenario==='S05') {
    const world=data.project.items[project.world].data;
    await button('Программа действий').click();
    const dialog=page.getByRole('dialog',{name:'Программа действий'});
    for (const [section,row] of [['observations',world.observations[0]],['transfers',world.transfers[0]]]) {
      assert.ok(row && !Object.hasOwn(row,'window_s'),section+' starts on the full horizon');
      await dialog.getByRole('button',{name:'Открыть цель '+row.id,exact:true}).click();
      const toggle=dialog.getByRole('checkbox',{name:/Ограничить время/});
      await expect(toggle).not.toBeChecked();
      await toggle.check();
      await dialog.getByRole('spinbutton',{name:'Начало, с',exact:true}).fill('0');
      await dialog.getByRole('spinbutton',{name:'Конец, с',exact:true}).fill(String(world.horizon_s));
      await toggle.uncheck();
      await expect(dialog.getByRole('spinbutton',{name:'Начало, с',exact:true})).toHaveCount(0);
    }
    await dialog.getByRole('button',{name:'Закрыть таблицу целей'}).click();
    const accepted=page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname.endsWith('/configure'));
    await page.locator('.board-modes').getByRole('button',{name:'Сохранить мир'}).click();
    const response=await accepted;assert.ok(response.ok(),await response.text());
    for (const name of ['observations','transfers']) assert.ok(!Object.hasOwn(response.request().postDataJSON().entity.data[name][0],'window_s'));
    console.log(scenario,'Наблюдение и передача приняты без окна', (await response.json()).revision);
  } else if (['S02','S03','S08'].includes(scenario)) {
    const input=data.project.items[data.project.items[project.world].data.model_bindings.find(row=>data.project.items[row.input_ref]?.type==='ExperimentIntent').input_ref];
    await page.locator('.world-canvas .react-flow__node[data-id="model:'+input.name+'"]').click();
    await button('Новая версия модели').click();
    await expect(page.getByRole('combobox',{name:'Параметры модели',exact:true})).toBeVisible();
    if (scenario==='S02') {
      await expect(page.getByLabel('SEFD (Jy)',{exact:true})).toHaveValue('1000');
      await expect(page.getByLabel(/^Опорный скан для/).first()).toBeVisible();
    } else if (scenario==='S03') await expect(page.getByLabel('X (ECEF, м)',{exact:true})).toBeVisible();
    else {
      await page.getByRole('combobox',{name:'Параметры модели',exact:true}).selectOption('Геометрия SOAP');
      await expect(page.getByLabel('Грань 1, доля отражения',{exact:true})).toBeVisible();
    }
    const fieldsVisible=await page.locator('#edge-palette .contract-form').first().locator('input:visible,select:visible,textarea:visible').count();
    const accepted=page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname.endsWith('/configure'));
    await button('Сохранить конфигурацию').click(); const response=await accepted;assert.ok(response.ok(),await response.text());
    const after=await page.evaluate(async url=>(await fetch(url)).json(),response.url().replace(/\/configure$/,''));
    assert.deepEqual(after.project.items[input.name+'_copy'].scenario,input.scenario);
    console.log(scenario,'Видимых полей',fieldsVisible,'Форма сохранила численные входы',after.revision);
    if (scenario==='S02') await checkPassport(page,input,response,button);
    if (scenario!=='S08') {
      await button('Создать мир').click();
      const inspector=page.locator('#edge-inspector');
      await inspector.locator('#input_experiment_system_data_epoch_utc').fill(input.scenario.epoch_utc);
      await inspector.locator('#input_experiment_system_data_horizon_s').fill(String(input.scenario.horizon_s));
      await page.getByRole('tab',{name:'Объекты',exact:true}).click();
      await button(scenario==='S02'?'+ Космический аппарат':'+ Антенна').click();
      await page.locator('#edge-palette').getByRole('button',{name:/Подготовить вход модели/}).click();
      await page.getByRole('combobox',{name:'Заполнить из физического входа',exact:true}).selectOption(input.name);
      await button('Сохранить конфигурацию').click();
      const inside=inspector.getByRole('combobox',{name:'Объект внутри модели',exact:true});
      await expect.poll(()=>inside.locator('option:not(:disabled)').count()).toBeGreaterThan(1);
      const option=await inside.locator('option:not(:disabled):not([value=""])').first().getAttribute('value');
      await inside.selectOption(option);
      const saved=page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname.endsWith('/configure'));
      await page.locator('.board-modes').getByRole('button',{name:'Сохранить мир'}).click();
      const resp=await saved;assert.ok(resp.ok(),await resp.text());
      const acceptedWorld=resp.request().postDataJSON().entity;
      const link=acceptedWorld.data.model_bindings[0];assert.equal(link.object_id,JSON.parse(option));
      await page.reload();
      const branch=await page.evaluate(async url=>(await fetch(url)).json(),resp.url().replace(/\/configure$/,''));
      assert.deepEqual(branch.project.items[acceptedWorld.name].data.model_bindings,[link]);
      assert.equal(branch.project.items[link.input_ref].provenance.physical_input_source.object_name,input.name);
      console.log(scenario,'Закреплена модель',link.input_ref,link.object_id,branch.revision);
    }
  } else if (['S06','S07'].includes(scenario)) {
    await button('Вычисления').click();
    const steps=Object.entries(data.project.items[project.graph].steps);
    const chosen=steps.find(([,step])=>step.operation==='train' && (scenario==='S06' || step.attributes?.initial_model || step.initial_model));
    assert.ok(chosen);
    await expect(button('Вычисления')).toHaveAttribute('aria-pressed','true');
    await page.locator('.canvas[aria-label="Схема вычислений"] .react-flow__node[data-id="'+chosen[0]+'"]').click();
    const section=page.getByRole('region',{name:'Входы обучения'});
    await expect(section).toContainText('trainer');
    if (scenario==='S06') await expect(section).toContainText('session-families');
    else { await expect(section).toContainText('training-trajectories'); await expect(section.getByRole('button',{name:'pretrain'})).toBeVisible(); }
    console.log(scenario,'Проверены источники обучения',project.revision);
  } else {
    const palette = page.getByRole('tab', {name:'Объекты',exact:true});
    await palette.click();
    await button('Создать мир').click();
    await expect(page.locator('.board-modes').filter({hasText:'черновик мира'})).toContainText('world');
    if (!await button('+ Космический аппарат').isVisible()) await palette.click();
    await button('+ Космический аппарат').click();
    await expect(button('+ Прибор / сенсор')).toBeVisible({timeout:3000});
    await button('+ Прибор / сенсор').click();
    await button('+ Передатчик').click();
    await button('+ Приёмник').click();
    await expect(page.locator('.world-canvas:visible .react-flow__node[data-id^="component:"]:visible')).toHaveCount(4);
    await palette.click();
    const canvas=page.locator('.world-canvas:visible');
    await canvas.locator('.react-flow__controls-fitview').click();
    const handle=(id,key)=>canvas.locator('[data-id="component:'+id+'"] [data-handleid="'+key+'"]');
    const source=handle('transmitter_1','link-out'), target=handle('receiver_1','link-in');
    await expect(source).toBeVisible(); await expect(target).toBeVisible();
    assert.ok(await source.evaluate(node=>parseFloat(getComputedStyle(node).width)>=14));
    const a=await source.boundingBox(),b=await target.boundingBox();
    await page.mouse.move(a.x+a.width/2,a.y+a.height/2);await page.mouse.down();
    await page.mouse.move(b.x+b.width/2,b.y+b.height/2,{steps:10});await page.mouse.up();
    await expect(page.locator('#edge-inspector')).toContainText('Контакты по этой линии');
    await palette.click();
    const settings=page.locator('#edge-inspector');
    const menu=page.locator('#edge-palette');
    await menu.locator('summary').filter({hasText:'Связать объекты'}).click();
    await page.locator('#world-source').selectOption('instrument_1');
    await expect(page.locator('#world-target option')).toHaveCount(2);
    await page.locator('#world-target').selectOption('spacecraft_1');
    await button('Создать связь').click();
    await expect(settings.getByRole('heading',{name:'Крепление: Прибор / сенсор'})).toBeVisible();
    for (const [field,count] of [['position_m',3],['quaternion_wxyz',4]]) for(let i=0;i<count;i++) {
      if(field==='position_m' && i===1) continue;
      await settings.locator('input[id$="_'+field+'_'+i+'"]').fill(field==='quaternion_wxyz' && i===0?'1':'0');
    }
    await page.locator('.board-modes').getByRole('button',{name:'Сохранить мир'}).click();
    const issues=page.getByRole('alert').filter({hasText:'Заполните параметры мира'});
    await issues.getByRole('button',{name:'Начало общей шкалы времени, UTC'}).click();
    const epoch=settings.locator('#input_experiment_system_data_epoch_utc');
    await expect(epoch).toBeFocused();
    await epoch.fill('2025-01-01T00:00:00Z');
    await settings.locator('#input_experiment_system_data_horizon_s').fill('86400');
    await issues.getByRole('button',{name:'Прибор / сенсор, положение Y (м)'}).click();
    const axis=settings.locator('#world_part_mounts_0_position_m_1');
    await expect(axis).toBeFocused(); await axis.fill('0');
    await expect(issues).not.toBeVisible();
    const node=id=>page.locator('.world-canvas .react-flow__node[data-id="component:'+id+'"]');
    await node('spacecraft_1').click();
    await settings.getByRole('button',{name:/Подготовить вход модели/}).click();
    await expect(page.getByLabel('Форма конфигурации')).toHaveValue('input:spacecraft_model');
    await expect(page.getByRole('combobox',{name:'Какие параметры настроить'})).toBeVisible();
    const configFields=await menu.locator('.contract-form').first().locator('input:visible,select:visible,textarea:visible').count();
    console.log('Форма нового аппарата, видимых полей',configFields);
    await button('Вычисления').click();
    if (await palette.getAttribute('aria-selected')!=='true') await palette.click();
    await page.getByLabel('Поиск операции').fill('propose');
    await menu.locator('.operation-list button').filter({hasText:/^propose/}).first().click();
    const learning=page.getByRole('region',{name:'Входы обучения'});
    await expect(learning).toContainText('Для предложения расписания нужен результат обучения');
    await expect(learning).toContainText('Не выбран набор семейств');
    console.log('Четыре компонента, подбор носителя, поля крепления, переход к двум пропускам и подготовка модели',project.revision);
  }
} finally { await browser.close(); }
