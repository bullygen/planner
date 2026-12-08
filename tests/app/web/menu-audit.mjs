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
  const text=await page.locator('button:visible, label:visible, option, legend:visible, summary:visible, h1:visible, h2:visible, h3:visible, p:visible, input:visible:not([type=password]), td:visible, th:visible, dd:visible, dt:visible, .world-node:visible, [role=alert]:visible')
    .evaluateAll(rows=>rows.filter(el=>!el.closest('.markdown-preview,.reference-code') &&
      (el.tagName!=='OPTION' || el.closest('select')?.getClientRects().length))
      .map(row=>[row.textContent,row.title,row.getAttribute('aria-label'),row.placeholder,String(row.type)==='text'?row.value:''].filter(Boolean).join(' ')).join('\n'));
  const bad=text.match(/(?:[\da-f]{32,64}|[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}|sha-?256|fingerprint|\bmanifest_digest\b|[Хх][еэ]ш|[Пп]аспорт|(?:^|[^а-яё])верси[яиюй](?:\s|$)|[\u2190-\u21ff])/i);
  assert.equal(bad?.[0],undefined,location+', '+text.split('\n').find(line=>bad && line.includes(bad[0])));
  if(opened)await page.locator('details[data-audit-open]').evaluateAll(rows=>rows.reverse().forEach(el=>{el.open=false;delete el.dataset.auditOpen;}));
  inspected.push(location);
}
try {
  await page.goto(root+'/workbench/');
  await btn('Создать аккаунт').click();
  await page.getByLabel('Имя пользователя').fill('menus-'+randomBytes(6).toString('hex'));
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
  await world.locator('[data-id^="component:"]').first().click();await inspect('Настройки объекта');
  await btn('Вычисления').click();await inspect('Вычисления');
  for(const name of ['Объекты','Запуск','Выполнение','Агент']){
    await tab(name).click();await inspect(name);await tab(name).click();
  }
  await btn('Python графа').click();
  const code=page.getByRole('region',{name:'Исходник черновика'});
  await expect(code).toContainText('planner.',{timeout:12000});
  await expect(code).not.toContainText('PROJECT_CODE');await expect(code).not.toContainText('INPUT_VERSIONS');
  if(id==='S02'){
    await tab('Объекты').click();
    const palette=page.locator('#edge-palette');
    await palette.getByLabel('Поиск операции').fill('inspect');
    await palette.locator('[data-operation="inspect"]').click();
    await expect(code).toContainText('planner.inspect(');
    const draftCode=await code.innerText(),draftName=await page.getByLabel('Название графа').inputValue();
    await btn('IDE').click();await expect(page.locator('.source-view')).toBeVisible();
    await btn('Конструктор').click();
    await expect(code).toHaveText(draftCode);await expect(page.getByLabel('Название графа')).toHaveValue(draftName);
    inspected.push('Правка графа, IDE, возврат к черновику');
  }
  await btn('Python графа').click();
  if(id==='S06' || id==='S07'){
    const branch=await (await page.request.get(new URL('/api/v1/projects/'+scenario.project_id+'/branches/'+scenario.branch_id,page.url()).href)).json();
    const [key]=Object.entries(branch.project.items[scenario.graph].steps).find(([,row])=>row.operation==='train');
    await page.locator('.canvas .react-flow__node[data-id="'+key+'"]').click();
    await expect(page.getByRole('region',{name:'Входы обучения'})).toBeVisible();await inspect('Обучение');
  }
  await btn('Календарь').click();
  const dialog=page.getByRole('dialog').filter({hasText:'Календарь'});await expect(dialog).toBeVisible();
  await inspect('Календарь');await dialog.getByRole('button',{name:/Закрыть/}).first().click();
  await btn('Документация').click();await expect(page.locator('.knowledge')).toBeVisible();await inspect('Документация');
  await btn('IDE').click();await expect(page.locator('.source-view')).toBeVisible();await inspect('IDE');
  await btn('Сменить проект').click();
  const project=page.locator('.project-list li[data-project-id="'+scenario.project_id+'"]');
  for(const name of ['История проекта','Участники и доступ','Входные файлы']){
    await project.getByRole('button',{name,exact:true}).click();
    await expect(btn('К проектам')).toBeVisible();
    if(name==='История проекта')await expect(page.locator('.project-history select').first()).toBeVisible();
    await inspect(name);await btn('К проектам').click();
  }
  await btn('Публичные').click();await inspect('Публичные проекты');
  console.log(JSON.stringify({scenario:id,inspected}));
} finally {await browser.close();}
