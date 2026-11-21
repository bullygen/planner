import {writeFile} from 'node:fs/promises';
import path from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {openSelection,markField,applySelection} from './calendar-selection.mjs';
const [url,dir,project,branch,job]=process.argv.slice(2);
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1540,height:1320}});
const clicks=[],errors=[];
page.on('pageerror',e=>errors.push(String(e)));
page.on('request',r=>{const u=new URL(r.url());if(u.pathname.endsWith('/calendar/series') && u.searchParams.get('field'))clicks.push(u.searchParams.get('field'));});
try{
  await page.goto(url+'/workbench/');
  await page.getByLabel('Имя пользователя').fill('route-owner');await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
  await page.getByRole('button',{name:'Войти',exact:true}).click();await page.getByLabel('Найти проект').fill(project);
  await page.getByLabel('Рабочая ветвь').fill(branch);await page.locator('[data-project-id="'+project+'"]').getByRole('button',{name:'Открыть рабочую ветвь'}).click();
  await page.getByRole('button',{name:'Календарь',exact:true}).click();
  const pane=page.getByRole('dialog',{name:'Календарь расписания'});
  await pane.getByText('Задание из другой ветви',{exact:true}).click();await pane.getByLabel('ID задания',{exact:true}).fill(job);
  await pane.getByRole('button',{name:'Открыть задание',exact:true}).click();
  await pane.getByLabel('Выход расписания').selectOption('check');
  const picker=await openSelection(pane);
  await picker.getByLabel('Найти величину').fill('Измеренная задержка');
  await expect(picker.getByRole('checkbox',{name:/Измеренная задержка/}).first()).toBeAttached({timeout:18000});
  await picker.getByLabel('Найти величину').fill('');
  const options=await picker.locator('input[type=checkbox]').evaluateAll(rows=>rows.map(r=>({id:r.value,title:r.parentElement.innerText})));
  const saved=options.filter(o=>o.id.startsWith('execution/')&&o.id.includes('/values:')&&o.id.endsWith('["entry_state","az_deg"]') ||
    o.id.startsWith('measurements/') && o.id.endsWith('["observed_delay_s"]') || o.id==='plan:el_deg');
  if(saved.length!==3)throw Error(JSON.stringify(options.map(o=>o.id).slice(0,140)));
  for(const choice of saved)await markField(picker,choice.id);
  if(clicks.length)throw Error('Data fetched before confirmation: '+JSON.stringify(clicks));
  await applySelection(picker);const fig=pane.locator('.aps-calendar-figure');
  await expect.poll(()=>fig.evaluate(el=>new Set((el.data??[]).filter(t=>t.mode==='lines+markers'&&t.x.length).map(t=>t.xaxis)).size),{timeout:18000}).toBe(3);
  if(clicks.some(id=>!saved.some(v=>v.id===id)))throw Error('An unselected field was requested');
  await fig.scrollIntoViewIfNeeded();await page.screenshot({path:path.join(dir,'twin-measurements.png')});
  const plots=await fig.evaluate(el=>el.data.filter(t=>t.mode==='lines+markers').map(t=>({name:t.name,count:t.x.length,range:[t.x[0],t.x.at(-1)],axis:t.xaxis})));
  if(process.env.APS_PICKER_NARROW==='1'){
    await page.setViewportSize({width:420,height:820});
    const list=await openSelection(pane);
    await list.getByLabel('Найти величину').fill('Азимут');
    await expect(list.getByRole('checkbox',{checked:true}).first()).toBeVisible();
    const widths=await list.evaluate(el=>({width:el.clientWidth,scroll:el.scrollWidth,checked:[...el.querySelectorAll('input:checked')].map(i=>i.value)}));
    if(widths.scroll>widths.width+1)throw Error(JSON.stringify(widths));
    await list.scrollIntoViewIfNeeded();
    await page.screenshot({path:path.join(dir,'picker-narrow.png')});
    await writeFile(path.join(dir,'picker-narrow.json'),JSON.stringify(widths,null,2));
  }
  if(errors.length)throw Error(JSON.stringify(errors));
  await writeFile(path.join(dir,'state-series.json'),JSON.stringify({available:options.length,availableFields:options.filter(o=>!o.id.startsWith('panel:')).length,selected:saved,requests:clicks,plots,errors},null,2));
}finally{await browser.close();}
