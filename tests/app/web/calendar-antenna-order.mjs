import {readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {openSelection,markField} from './calendar-selection.mjs';
const [url,out,phase]=process.argv.slice(2);
const read=async file=>JSON.parse(await readFile(path.join(out,file),'utf8'));
const {plan,fields}=await read('sources.json'),job=await read('job.json');
const id='scan-a',goal=plan.actions.find(a=>a.id===id).goal;
const find=(source,selector)=>fields.find(f=>f.source===source && selector(f));
const other=[fields.find(f=>f.id==='plan:el_deg'),find('Исполнение',f=>f.id.endsWith(':az_deg')),
  find('Научные измерения',f=>f.id.endsWith('["observed_delay_s"]')),find('Ресурсы исполнения',f=>f.id.endsWith(':cumulative_slew_deg')),
  find('Состояние в конце исполнения',f=>f.label==='Высота'),find('Предел ресурса GDS',()=>true)];
if(other.some(f=>!f))throw Error('Missing global source: '+JSON.stringify(other));
const rules=fields.filter(f=>f.constraint_goals?.includes(goal));
const panels=['panel:constraints','panel:conditions','panel:network'];
const order=[...other,...rules].map(f=>f.id).concat(panels);
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1560,height:1400}});
const errors=[],requests=[];
page.on('pageerror',e=>errors.push(String(e)));
page.on('request',r=>{const u=new URL(r.url());if(u.pathname.endsWith('/calendar/solver') ||
  u.pathname.endsWith('/calendar/series') && u.searchParams.has('field'))requests.push(Object.fromEntries(u.searchParams));});
const btn=(root,name)=>root.getByRole('button',{name,exact:true});
try{
  await page.goto(url+'/workbench/');await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');await btn(page,'Войти').click();
  await page.getByLabel('Найти проект').fill(job.project);await page.getByLabel('Рабочая ветвь').fill(job.branch);
  await btn(page.locator('[data-project-id="'+job.project+'"]'),'Открыть рабочую ветвь').click();
  await btn(page,'Календарь').click();
  const dialog=page.getByRole('dialog',{name:'Календарь расписания'});
  await dialog.getByRole('combobox',{name:/Задание ветви/}).selectOption(job.job_id);
  await dialog.getByLabel('Выход расписания').selectOption('check');
  const fig=dialog.locator('.aps-calendar-figure');await expect(fig.locator('.barlayer').first()).toBeVisible();
  const picker=await openSelection(dialog);
  await picker.getByRole('combobox',{name:/^Ограничения/}).selectOption(id);
  for(const key of order)await markField(picker,key);
  const foreign=fields.find(f=>f.constraint_goals?.includes('scan-b')&&!f.constraint_goals.includes(goal));
  if(!foreign)throw Error('Need multiple distinct scan constraints');
  const offered=await picker.locator('input[type=checkbox]').evaluateAll(rows=>rows.map(r=>r.value));
  if(offered.includes(foreign.id))throw Error('Other scan constraints in the order');
  const review=picker.locator('details.order-review');await review.locator('summary').click();
  if(requests.length)throw Error('Loaded data before opening a requested section');
  if(phase==='order'){
    // Collapse previously explored groups to show the actual checked order and the eight scans together.
    const sections=picker.locator('details.field-section[open] > summary');
    while(await sections.count())await sections.first().click();
    await review.scrollIntoViewIfNeeded();await page.screenshot({path:path.join(out,'order.png')});
  }
  await picker.getByRole('button',{name:/^Сохранить выбор/}).click();
  const toolbar=dialog.locator('.below-schedule');
  const allIds=await fig.evaluate(el=>[...new Set(el.data.find(t=>t.name==='Действия').customdata)]);
  if(allIds.length!==8)throw Error(JSON.stringify(allIds));
  if(phase==='order'){
    await page.screenshot({path:path.join(out,'schedule.png')});
    await writeFile(path.join(out,'order.json'),JSON.stringify({case:job,scans:allIds,scope:{id,goal},
      global:other.map(f=>({source:f.source,label:f.label,id:f.id})),constraints:rules.map(f=>({source:f.source,label:f.label,id:f.id})),panels,requests,errors},null,2));
  }else if(phase==='curves'){
    await toolbar.getByRole('button',{name:/^Графики \(/}).click();
    const count=other.length+rules.length;
    await expect.poll(()=>fig.evaluate(el=>new Set(el.data.filter(t=>t.mode==='lines+markers'&&t.y.some(Number.isFinite)).map(t=>t.xaxis)).size),{timeout:24000}).toBe(count);
    const data=await fig.evaluate(el=>el.data.filter(t=>t.mode==='lines+markers').map(t=>({axis:t.xaxis,name:t.name,samples:t.x.length,min:t.x[0],max:t.x.at(-1)})));
    const delays=data.filter(t=>t.axis==='x4');
    if(delays.length!==3||delays.some(t=>t.samples!==8))throw Error('Expected 24 measurements: '+JSON.stringify(delays));
    for(const f of [...other,...rules]){
      const r=requests.find(req=>req.field===f.id);
      if(!r || (f.constraint_goals ? r.constraint_goal!==goal || r.constraint_action!==id : 'constraint_goal' in r))throw Error(JSON.stringify({f,r}));
    }
    await toolbar.scrollIntoViewIfNeeded();await page.screenshot({path:path.join(out,'all-scan-curves.png')});
    await writeFile(path.join(out,'curves.json'),JSON.stringify({data,requests,errors},null,2));
  }else{
    for(const name of ['Граф ограничений','Таблица условий'])await btn(toolbar,name).click();
    const conditions=dialog.getByRole('region',{name:'Таблица условий'});await expect(conditions).toContainText('start >= 60');
    const inspected=await conditions.innerText();
    if(/scan-[b-h]/.test(inspected))throw Error('Another scan appeared in the conditions');
    await conditions.scrollIntoViewIfNeeded();await page.screenshot({path:path.join(out,'scan-a-conditions.png')});
    for(const name of ['Граф ограничений','Таблица условий'])await btn(toolbar,name).click();
    await btn(toolbar,'Сеть и веса').click();
    const matrix=dialog.getByRole('table',{name:'Варианты всей программы'});await expect(matrix.locator('tbody tr')).toHaveCount(8);
    await matrix.locator('tbody tr').filter({hasText:'scan-f'}).getByRole('button').first().click();
    await expect(dialog.getByLabel('Цель сети')).toHaveValue('scan-f');
    await matrix.scrollIntoViewIfNeeded();await page.screenshot({path:path.join(out,'all-scan-network.png')});
    if(!requests.some(r=>r.section==='rules'&&r.constraint_goal===goal)||!requests.some(r=>r.section==='network'&&!r.constraint_goal))throw Error(JSON.stringify(requests));
    await writeFile(path.join(out,'diagnostics.json'),JSON.stringify({inspected,network:await matrix.innerText(),requests,errors},null,2));
  }
  if(errors.length)throw Error(JSON.stringify(errors));
}catch(error){await writeFile(path.join(out,phase+'-failure.txt'),await page.locator('body').ariaSnapshot());throw error;}
finally{await browser.close();}
