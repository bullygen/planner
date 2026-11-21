import {openSelection,markField,applySelection} from './calendar-selection.mjs';
import {readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [url,dir]=process.argv.slice(2);
const read=async f=>JSON.parse(await readFile(path.join(dir,f),'utf8'));
const job=await read('job.json'),fields=await read('fields.json');
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1600,height:1280}});
const errors=[];page.on('pageerror',e=>errors.push(String(e)));
const button=(root,name)=>root.getByRole('button',{name,exact:true});
try{
  await page.goto(url+'/workbench/');
  await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
  await button(page,'Войти').click();
  await page.getByLabel('Найти проект').fill(job.project);
  await page.getByLabel('Рабочая ветвь').fill(job.branch);
  await button(page.locator('[data-project-id="'+job.project+'"]'),'Открыть рабочую ветвь').click();
  await button(page,'Календарь').click();
  const dialog=page.getByRole('dialog',{name:'Календарь расписания'});
  await dialog.getByRole('combobox',{name:/Задание ветви/}).selectOption(job.job_id);
  await dialog.getByLabel('Выход расписания').selectOption('check');
  await expect(dialog.getByLabel('Происхождение расписания')).toContainText('сетевой поиск GDS');
  await dialog.getByText('Период отображения',{exact:true}).click();
  await dialog.getByLabel('От, с',{exact:true}).fill('40');await dialog.getByLabel('До, с',{exact:true}).fill('105');
  await button(dialog,'Показать период').click();await dialog.getByText('Период отображения',{exact:true}).click();
  const requests=[];
  page.on('request',r=>{const u=new URL(r.url());if(u.pathname.endsWith('/calendar/solver') || u.pathname.endsWith('/calendar/series')&&u.searchParams.has('field'))requests.push(r.url());});
  const picker=await openSelection(dialog);
  const picked=['Жёсткое условие GDS','Пригодность в поиске GDS','Проверка видимости GDS'].map(source=>
    fields.find(f=>f.source===source && (source==='Пригодность в поиске GDS' ? f.label.includes('Предпочтение раннего') : f.label.includes('scan-a'))));
  for(const f of picked)await markField(picker,f.id);
  await expect(dialog.getByRole('region',{name:'Диагностика решателя'})).toHaveCount(0);
  if(requests.length)throw Error('Requested curves or network before applying the checklist');
  await picker.getByLabel('Найти величину').fill('горизонт');
  await page.screenshot({path:path.join(dir,'select-channels.png')});
  await applySelection(picker);
  const fig=dialog.locator('.aps-calendar-figure');
  await expect.poll(()=>fig.evaluate(el=>new Set((el.data??[]).filter(t=>t.mode==='lines+markers' && t.x.length>1).map(t=>t.xaxis)).size),
    {timeout:16000}).toBe(3);
  const projection=await fig.evaluate(el=>({
    starts:el.data.find(t=>t.name==='Разрешённые старты GDS').base, lengths:el.data.find(t=>t.name==='Разрешённые старты GDS').x,
    goal:el.data.find(t=>t.name==='Окно цели').base,range:el._fullLayout.xaxis.range,
    inputRoles:[...el.querySelectorAll('g.annotation text')].map(t=>t.textContent)}));
  if(!projection.starts.includes(60)||!projection.lengths.includes(15)||!projection.goal.includes(50) ||
    projection.range.join(',')!=='40,105')throw Error(JSON.stringify(projection));
  await page.screenshot({path:path.join(dir,'constraint-calendar.png')});
  if(requests.some(r=>r.includes('/calendar/solver?')))throw Error('Network requested with only curves selected');
  await dialog.getByRole('button',{name:/^Графики \(/}).click();
  await expect.poll(()=>fig.evaluate(el=>(el.data??[]).filter(t=>t.mode==='lines+markers').length)).toBe(0);
  await dialog.getByRole('button',{name:/^Графики \(/}).click();
  const more=await openSelection(dialog);
  for(const id of ['panel:constraints','panel:conditions','panel:network'])await markField(more,id);
  await applySelection(more);
  await expect(dialog.getByRole('region',{name:'Диагностика решателя'})).toHaveCount(0);
  const toolbar=dialog.locator('.below-schedule');
  await expect.poll(()=>fig.evaluate(el=>{
    const lane=el.querySelector('g.xy > rect.nsewdrag').getBoundingClientRect(), next=el.querySelector('g.x2y2 > rect.nsewdrag').getBoundingClientRect();
    const tools=el.parentElement.querySelector('.below-schedule').getBoundingClientRect();
    return tools.top>=lane.bottom && tools.bottom<=next.top;
  })).toBe(true);
  for(const name of ['Граф ограничений','Таблица условий','Сеть и веса'])await toolbar.getByRole('button',{name,exact:true}).click();
  const inspector=dialog.getByRole('region',{name:'Диагностика решателя'});
  await expect(inspector).toContainText('Начало разрешено с 60 секунд',{timeout:10000});
  await expect(inspector.getByRole('region',{name:'Таблица условий'}).getByRole('table')).toContainText('50–95 с');
  await expect(inspector).toContainText('start >= 60');
  await inspector.scrollIntoViewIfNeeded();await page.screenshot({path:path.join(dir,'constraint-values.png')});
  await expect(inspector.getByLabel('Вариант сети')).toBeVisible();
  await expect(inspector.locator('.csp-diagram')).toHaveCount(2);
  await inspector.getByLabel('Вариант сети').selectOption({index:1});
  await inspector.scrollIntoViewIfNeeded();await page.screenshot({path:path.join(dir,'constraint-network.png')});
  if(errors.length)throw Error(JSON.stringify(errors));
  await writeFile(path.join(dir,'browser.json'),JSON.stringify({job,projection,errors,
    inspected_network:await inspector.innerText()},null,2));
}finally{await browser.close();}
