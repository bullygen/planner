import {findTechnicalLabels} from './menu-labels.mjs';
// Inspect the actual text and options shown in the selected scenario. Request values retain their identity.
import assert from 'node:assert/strict';
import {randomBytes} from 'node:crypto';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [id,root='http://127.0.0.1:8080']=process.argv.slice(2);
assert.match(id,/^S0[1-9]$/);
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1600,height:1000}});
page.setDefaultTimeout(7500);
const btn=name=>page.getByRole('button',{name,exact:true});
const tab=name=>page.getByRole('tab',{name,exact:true});
const inspected=[];
const measurements={};
const labelsToFix=new Map();
async function inspect(location) {
  // Code, an access token and a mathematical article have their own presentation. A menu label does not.
  // Opening a disclosure does not change the project. Test the options nested inside it as well.
  const opened=await page.locator('details:not([open])').evaluateAll(rows=>{
    const changed=[];
    for(const element of rows) {
      if(!element.getClientRects().length || element.closest('[hidden],.markdown-preview,.reference-code'))continue;
      element.dataset.auditOpen='true';element.open=true;changed.push(element);
    }
    return changed.length;
  });
  for(const label of await findTechnicalLabels(page))labelsToFix.set(label,location);
  if(opened)await page.locator('details[data-audit-open]').evaluateAll(rows=>rows.reverse().forEach(el=>{el.open=false;delete el.dataset.auditOpen;}));
  inspected.push(location);
}
try {
  await page.goto(root+'/workbench/');
  await btn('Создать аккаунт').click();
  await page.getByLabel('Имя пользователя').fill('menus-'+Array.from(randomBytes(8),byte=>String.fromCharCode(103+byte%20)).join(''));
  await page.getByLabel('Пароль',{exact:true}).fill(randomBytes(24).toString('hex'));
  await btn('Зарегистрироваться').click();
  await expect(btn('Создать проект')).toBeVisible();
  await inspect('Проекты');
  await btn('Загрузить готовый сценарий').click();await inspect('Список опытов');
  const prepared=page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname==='/api/v1/projects');
  await page.getByRole('dialog').getByRole('button',{name:new RegExp('^'+id+'\\.')}).click();
  const response=await prepared;assert.ok(response.ok(),await response.text());const scenario=await response.json();
  await expect(page.getByLabel('Название графа')).toHaveValue(scenario.graph);
  const world=page.locator('.world-canvas');
  await expect(world.locator('[data-id^="component:"]').first()).toBeVisible();
  await inspect('Мир');
  await tab('Объекты').click();await expect(btn('Создать мир')).toBeEnabled({timeout:18000});
  await inspect('Объекты мира');
  await page.locator('#edge-palette').getByText('Связать объекты',{exact:true}).click();
  await inspect('Связи');
  await tab('Объекты').click();
  await world.locator('.react-flow__controls-fitview').click();
  const physicalTypes=await world.locator('.react-flow__node').evaluateAll(nodes=>{
    const types=new Map();
    for(const node of nodes){
      const kind=node.querySelector('.world-node')?.className;
      const role=node.querySelector('.world-node small')?.textContent?.trim()||'';
      if(kind && !types.has(kind+role))types.set(kind+role,[node.dataset.id,role]);
    }
    return [...types.values()];
  });
  for(const [key,role] of physicalTypes){
    if(await tab('Настройки').getAttribute('aria-selected')==='true')await tab('Настройки').click();
    await world.locator('.react-flow__node[data-id='+JSON.stringify(key)+']').click();
    await inspect('Свойства мира, '+(role||'состав'));
    const table=page.getByRole('dialog',{name:'Программа действий'});
    if(await table.isVisible()){
      await table.getByRole('tab',{name:'Источники'}).click();
      await inspect('Каталог источников');
      await table.getByRole('button',{name:'Закрыть таблицу целей'}).click();
    }
  }
  await btn('Вычисления').click();await inspect('Вычисления');
  for(const name of ['Объекты','Запуск','Выполнение','Агент']){
    await tab(name).click();await inspect(name);
    if(name==='Агент'){
      await page.getByLabel('Способ подключения').selectOption('external');
      const settings=page.getByText('Настроить внешний клиент',{exact:true});
      if(await settings.isVisible())await settings.click();
      const client=page.getByRole('combobox',{name:'Внешний клиент',exact:true});
      for(const value of ['Codex','Claude Code']){
        await client.selectOption(value);
        await inspect('Подключение '+value);
      }
    }
    await tab(name).click();
  }
  await btn('Python графа').click();
  const code=page.getByRole('region',{name:'Исходник черновика'});
  await expect(code).toContainText('planner.',{timeout:12000});
  await expect(code).not.toContainText('PROJECT_CODE');await expect(code).not.toContainText('INPUT_VERSIONS');
  if(id==='S02'){
    await tab('Объекты').click();
    const palette=page.locator('#edge-palette');
    await palette.getByLabel('Поиск операции').fill('inspect');
    await expect(code).not.toContainText('planner.inspect(');
    const addedAt=performance.now();
    await palette.locator('[data-operation="inspect"]').click();
    await expect(code).toContainText('planner.inspect(');
    measurements.graphEditToVisiblePythonMs=Math.round(performance.now()-addedAt);
    const draftCode=await code.innerText(),draftName=await page.getByLabel('Название графа').inputValue();
    await btn('IDE').click();await expect(page.locator('.source-view')).toBeVisible();
    await btn('Конструктор').click();
    await expect(code).toHaveText(draftCode);await expect(page.getByLabel('Название графа')).toHaveValue(draftName);
    inspected.push('Правка графа, IDE, возврат к черновику');
  }
  await btn('Python графа').click();
  const branch=await (await page.request.get(new URL('/api/v1/projects/'+scenario.project_id+'/branches/'+scenario.branch_id,page.url()).href)).json();
  const operations=new Set();
  await page.locator('.canvas .react-flow__controls-fitview').click();
  for(const [key,row] of Object.entries(branch.project.items[scenario.graph].steps)){
    if(operations.has(row.operation))continue;
    operations.add(row.operation);
    if(await tab('Настройки').getAttribute('aria-selected')==='true')await tab('Настройки').click();
    await page.locator('.canvas .react-flow__node[data-id='+JSON.stringify(key)+']').click();
    if(row.operation==='train')await expect(page.getByRole('region',{name:'Входы обучения'})).toBeVisible();
    await inspect('Параметры операции '+row.operation);
  }
  await btn('Календарь').click();
  const calendar=page.getByRole('region',{name:'Календарь расписания'});
  await expect(calendar).toBeVisible();
  await expect(page.locator('dialog:modal')).toHaveCount(0);
  await expect(btn('Календарь')).toHaveAttribute('aria-pressed','true');
  await inspect('Календарь');
  await btn('Мир и модели').click();await expect(calendar).toBeHidden();
  await btn('Календарь').click();await expect(calendar).toBeVisible();
  await btn('Документация').click();await expect(page.locator('.knowledge')).toBeVisible();await inspect('Документация');
  for(const name of ['Объекты и приборы','Действия и время','Условия и ограничения','Данные и доставка','Научные оценки','Поиск и обучение']){
    await btn(name).click();
    await inspect('Справочник, '+name);
  }
  await btn('Текущий проект').click();
  await expect(page.getByRole('region',{name:'Контекст текущего проекта'})).toBeVisible();
  await inspect('Объекты и методы текущего проекта');
  await btn('IDE').click();await expect(page.locator('.source-view')).toBeVisible();await inspect('IDE');
  await btn('Сменить проект').click();
  const project=page.locator('.project-list li[data-project-id="'+scenario.project_id+'"]');
  for(const name of ['История проекта','Участники и доступ','Входные файлы']){
    await project.getByRole('button',{name,exact:true}).click();
    await expect(btn('К проектам')).toBeVisible();
    if(name==='История проекта'){
      await page.getByLabel('Ветвь проекта').selectOption(scenario.branch_id);
      const graph=page.getByLabel('Исходный код графа');
      await graph.selectOption(scenario.graph);
      const source=graph.locator('xpath=ancestor::section[1]');
      const files=source.getByRole('combobox').nth(1);
      await files.selectOption('world_inputs.json');
      const data=await source.locator('pre').first().innerText();
      assert.doesNotMatch(data,/"(?:[^"]*_)?(?:hash|sha256|version|revision|digest)"\s*:|[0-9a-f]{32,64}/i);
      inspected.push('Физические входы в истории');
    }
    await inspect(name);await btn('К проектам').click();
  }
  await btn('Публичные').click();await inspect('Публичные проекты');
  await btn('Мои').click();
  await project.getByRole('button',{name:'Удалить проект',exact:true}).click();
  const confirm=project.getByRole('group',{name:'Удаление проекта'});
  await expect(confirm).toContainText(await project.locator('strong').innerText());
  await confirm.getByRole('button',{name:'Отмена',exact:true}).click();
  await expect(project).toBeVisible();
  await project.getByRole('button',{name:'Удалить проект',exact:true}).click();
  await confirm.getByRole('button',{name:'Удалить',exact:true}).click();
  await expect(project).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole('heading',{name:'Проекты APS'})).toBeVisible();
  await expect(project).toHaveCount(0);
  inspected.push('Удаление собственного проекта');
  console.log(JSON.stringify({scenario:id,inspected,measurements}));
  assert.equal(labelsToFix.size,0,[...labelsToFix].map(([label,where])=>where+', '+label).join('\n'));
} finally {await browser.close();}
