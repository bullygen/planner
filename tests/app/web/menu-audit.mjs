import {inspectMenu,captureMenu} from './menu-icons.mjs';
import {findTechnicalLabels} from './menu-labels.mjs';
import {readJson} from './browser-read.mjs';
// Inspect the actual text and options shown in the selected example. Request values retain their identity.
import assert from 'node:assert/strict';
import {randomBytes} from 'node:crypto';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [id,root='http://127.0.0.1:8080',width='1600']=process.argv.slice(2);
assert.match(id,/^S0[1-9]$/);
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:Number(width),height:width==='1366'?768:width==='1920'?1080:1000}});
page.setDefaultTimeout(7500);
const btn=name=>page.getByRole('button',{name,exact:true});
const tab=name=>page.getByRole('tab',{name,exact:true});
const inspected=[];
let testProject;
const measurements={};
const labelsToFix=new Map();
async function inspect(location) {
  // Code, an access token and a mathematical article have their own presentation. A menu label does not.
  // Opening a disclosure does not change the project. Test the options nested inside it as well.
  let opened=0;
  for (;;) {
    const changed=await page.locator('details:not([open]):not([data-audit-open])').evaluateAll(rows=>{
      let count=0;
      for(const element of rows) {
        if(!element.getClientRects().length || element.closest('[hidden],.markdown-preview,.reference-code'))continue;
        element.dataset.auditOpen='true';element.open=true;count++;
      }
      return count;
    });
    if (!changed) break;
    opened+=changed;
    // FieldValue creates its children after the native toggle and the next React render.
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  }
  for(const label of await findTechnicalLabels(page))labelsToFix.set(label,location);
  const nested = await page.locator('details.physical-values[open] details.physical-values:not([open]) > summary:visible').count();
  assert.equal(nested,0,location+', не осмотрены вложенные физические поля');
  if(opened)await page.locator('details[data-audit-open]').evaluateAll(rows=>rows.reverse().forEach(el=>{el.open=false;delete el.dataset.auditOpen;}));
  inspected.push(location);
}
try {
  await page.goto(root+'/workbench/');
  await btn('Создать аккаунт').click();
  const suffix=id==='S02' ? randomBytes(8).toString('hex') : Array.from(randomBytes(8),byte=>String.fromCharCode(103+byte%20)).join('');
  await page.getByLabel('Имя пользователя').fill('menus-'+suffix);
  await page.getByLabel('Пароль',{exact:true}).fill(randomBytes(24).toString('hex'));
  await btn('Зарегистрироваться').click();
  await expect(btn('Создать проект')).toBeVisible();
  await inspectMenu(page,'.project-groups button',true);
  await inspectMenu(page,'.project-home > button,.project-home > form button');
  await inspect('Проекты');
  await btn('Открыть учебный пример').click();await inspect('Список опытов');
  await expect(page.locator('.example-picker li')).toHaveCount(9);
  await inspectMenu(page,'.example-picker button');
  await captureMenu(page,'examples');
  const prepared=page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname==='/api/v1/projects');
  await page.getByRole('dialog').getByRole('button',{name:new RegExp('^'+id+'\\.')}).click();
  const response=await prepared;assert.ok(response.ok(),await response.text());const example=await response.json();
  testProject=example.project_id;
  await expect(btn('Вычисления')).toBeVisible();
  const branch=await readJson(page,'/api/v1/projects/'+example.project_id+'/branches/'+example.branch_id);
  assert.equal(branch.active_workflow,example.graph);
  await expect(page.getByRole('textbox',{name:'Название графа',exact:true})).toHaveCount(0);
  for(const name of ['Новый граф','Создать копию графа','Сохранить граф'])await expect(btn(name)).toHaveCount(0);
  const world=page.locator('.world-canvas');
  await expect(world.locator('[data-id^="component:"]').first()).toBeVisible();
  await inspectMenu(page,'.work-header > button,.work-header nav button,.project-switch button',true);
  await inspectMenu(page,'nav.board-modes button',true);
  if(id==='S02')expect(await page.locator('.project-switch strong').evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(1);
  await captureMenu(page,'world');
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
    if(key.startsWith('model:')){
      const inspector=page.locator('#edge-inspector');
      const tables=inspector.getByText('Таблицы физической модели',{exact:true});
      await tables.click();
      await expect(inspector.getByRole('group',{name:'Выбор таблицы'}).or(inspector.getByText('Привязанных таблиц нет.',{exact:true}))).toBeVisible();
      await inspect('Таблицы физической модели');
      await tables.click();
      await btn('Изменить модель').click();
      const palette=page.locator('#edge-palette');
      await expect(palette.getByLabel('Тип объекта')).toBeVisible();
      const all=palette.getByText('Все поля физического входа',{exact:true});
      if(await all.isVisible()){
        await all.click();
        const titles=await palette.locator('label:visible,summary:visible').evaluateAll(rows=>rows.map(row=>row.firstChild?.textContent?.trim()));
        assert.deepEqual(titles.filter(title=>['payload_refs','provenance','isactive','type'].includes(title)),[]);
        const values=await palette.locator('textarea:visible').evaluateAll(fields=>fields.map(field=>field.value));
        assert.doesNotMatch(values.join('\n'),/sha256:|"(?:payload_refs|manifest_digest|data_schema|isactive)"\s*:|[a-f\d]{32,64}/i);
        const download=palette.getByRole('button',{name:'Скачать описание модели для IDE',exact:true});
        await expect(download).toBeVisible();
        const received=page.waitForEvent('download');
        await download.click();
        const file=await received;
        assert.equal(file.suggestedFilename(),'model.json');
        assert.equal(await file.failure(),null);
        assert.deepEqual(await palette.locator('textarea:visible').evaluateAll(fields=>fields.map(field=>field.value)),values);
      }
      await inspect('Изменить физическую модель');
      if(await tab('Объекты').getAttribute('aria-selected')==='true')await tab('Объекты').click();
    }
    const table=page.getByRole('region',{name:'Список целей'});
    if(await table.isVisible()){
      await table.getByRole('tab',{name:'Источники'}).click();
      await inspect('Каталог источников');
      await page.getByRole('button',{name:'Мир и модели',exact:true}).click();
    }
  }
  await btn('Вычисления').click();await inspect('Вычисления');
  await inspectMenu(page,'nav.board-modes button',true);
  await captureMenu(page,'workflow');
  for(const name of ['Объекты','Запуск','Выполнение','Агент']){
    await tab(name).click();await inspect(name);
    if(name==='Агент'){
      const client=page.getByLabel('Способ подключения');
      const modes=['Codex Desktop','Claude Code','Open WebUI','Другой MCP-клиент'];
      await expect(client.locator('option')).toHaveText(modes);
      for(const value of modes){
        await client.selectOption({label:value});
        await inspect('Подключение '+value);
      }
    }
    await tab(name).click();
  }
  await btn('Python вычислений').click();
  const code=page.getByRole('region',{name:'Исходник черновика'});
  await expect(code).toContainText('planner.',{timeout:12000});
  await expect(code).not.toContainText(/PROJECT_CODE|# aps:/);await expect(code).not.toContainText('INPUT_VERSIONS');
  if(id==='S02'){
    await tab('Объекты').click();
    const palette=page.locator('#edge-palette');
    await palette.getByLabel('Поиск операции').fill('inspect');
    await expect(code).not.toContainText('planner.inspect(');
    const addedAt=performance.now();
    await palette.locator('[data-operation="inspect"]').click();
    await expect(code).toContainText('planner.inspect(');
    measurements.graphEditToVisiblePythonMs=Math.round(performance.now()-addedAt);
    const draftCode=await code.innerText();
    await btn('IDE').click();await expect(page.locator('.source-view')).toBeVisible();
    await btn('Конструктор').click();
    await expect(code).toHaveText(draftCode);
    inspected.push('Правка графа, IDE, возврат к черновику');
  }
  await btn('Python вычислений').click();
  const operations=new Set();
  if(['S06','S07'].includes(id)){
    const navigation=page.locator('.canvas .training-navigation');
    await expect(navigation).toBeVisible();
    if(await btn('К этапам').isVisible())await btn('К этапам').click();
    await expect(btn('Все шаги')).toBeVisible();
    await inspect('Этапы вычислений');
    await btn('Все шаги').click();
    await expect(btn('К этапам')).toBeVisible();
  }
  await page.locator('.canvas .react-flow__controls-fitview').click();
  for(const [key,row] of Object.entries(branch.project.items[example.graph].steps)){
    if(operations.has(row.operation))continue;
    operations.add(row.operation);
    if(await tab('Настройки').getAttribute('aria-selected')==='true')await tab('Настройки').click();
    await page.locator('.canvas .react-flow__node[data-id='+JSON.stringify(key)+']').click();
    if(row.operation==='train')await expect(page.getByRole('region',{name:'Входы обучения'})).toBeVisible();
    await inspect('Параметры операции '+row.operation);
  }
  await btn('Расписание').click();
  const calendar=page.getByRole('region',{name:'Расписание',exact:true});
  await expect(calendar).toBeVisible();
  await expect(page.locator('dialog:modal')).toHaveCount(0);
  await expect(btn('Расписание')).toHaveAttribute('aria-pressed','true');
  await inspectMenu(page,'nav.board-modes button',true);
  await inspect('Расписание');
  await btn('Мир и модели').click();await expect(calendar).toBeHidden();
  await btn('Расписание').click();await expect(calendar).toBeVisible();
  await btn('Документация').click();await expect(page.locator('.knowledge')).toBeVisible();await inspect('Документация');
  for(const name of ['Объекты и приборы','Действия и время','Условия и ограничения','Данные и доставка','Научные оценки','Поиск и обучение']){
    await btn(name).click();
    await inspect('Справочник, '+name);
  }
  await btn('Текущий проект').click();
  await expect(page.getByRole('region',{name:'Контекст текущего проекта'})).toBeVisible();
  await inspect('Объекты и методы текущего проекта');
  await btn('IDE').click();await expect(page.locator('.source-view')).toBeVisible();await inspect('IDE');
  await expect(page.locator('.hosted-ide .cm-content')).toBeVisible();
  await inspectMenu(page,'.ide-commandbar [role=toolbar] :is(button,a)',true);
  await captureMenu(page,'ide');
  await btn('Сменить проект').click();
  const project=page.locator('.project-list li[data-project-id="'+example.project_id+'"]');
  for(const name of ['История проекта','Участники и доступ','Входные файлы']){
    await project.getByRole('button',{name,exact:true}).click();
    await expect(btn('К проектам')).toBeVisible();
    await inspectMenu(page,'.projects > header button');
    if(name==='Участники и доступ'){
      const chooser=page.locator('.project-members').getByRole('button',{name:/^Выбрать /}).first();
      await expect(chooser.or(page.getByText('Пользователей для добавления не найдено.',{exact:true}))).toBeVisible();
      if(await chooser.isVisible()){
        await chooser.click();
        await expect(page.getByRole('region',{name:'Права участника'})).toBeVisible();
      }
    }
    if(name==='История проекта'){
      await page.getByLabel('Ветвь проекта').selectOption(example.branch_id);
      await btn('Снимок конфигурации').click();
      const code=page.getByText('Код вычислений',{exact:true});
      await code.click();
      const source=code.locator('xpath=parent::details');
      const files=source.getByRole('combobox',{name:'Файл',exact:true});
      await expect(files).toBeVisible();
      const names=await files.locator('option').evaluateAll(options=>options.map(option=>option.value));
      assert.ok(names.includes('main.py') && names.includes('world.py'),names);
      assert.ok(names.every(path=>path.endsWith('.py')),names);
      await files.selectOption('main.py');
      await expect(source.locator('pre').first()).toContainText('def run_experiment(');
      await expect(source.locator('pre').first()).not.toContainText(/PROJECT_CODE|# aps:/);
      await files.selectOption('world.py');
      await expect(source.locator('pre').first()).toContainText('def make_world()');
      await expect(source.locator('summary').filter({hasText:'aps-project.json'})).toHaveCount(0);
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
  testProject=null;
  await page.reload();
  await expect(page.getByRole('heading',{name:'Проекты APS'})).toBeVisible();
  await expect(project).toHaveCount(0);
  inspected.push('Удаление собственного проекта');
  console.log(JSON.stringify({example:id,inspected,measurements}));
  assert.equal(labelsToFix.size,0,[...labelsToFix].map(([label,where])=>where+', '+label).join('\n'));
} finally {
  try{
    if(testProject){
      const {csrf_token}=await readJson(page,'/api/session');
      const removed=await page.request.delete(root+'/api/v1/projects/'+encodeURIComponent(testProject),{headers:{'X-CSRF-Token':csrf_token}});
      if(!removed.ok()&&removed.status()!==404)console.warn('Удаление тестовой копии',testProject,removed.status());
    }
  }finally{await browser.close();}
}
