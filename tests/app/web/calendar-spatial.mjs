import {readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {openSelection,markField} from './calendar-selection.mjs';
const [url,layer,receipt,out,selection]=process.argv.slice(2);
const job=JSON.parse(await readFile(receipt,'utf8'));
const browser=await chromium.launch({args:['--disable-dev-shm-usage','--use-angle=swiftshader','--enable-unsafe-swiftshader']});
const page=await browser.newPage({viewport:{width:1400,height:1160}});
page.setDefaultTimeout(11000);
const errors=[],offsite=[],csp=[],resources=[];let authenticated=false;
page.on('pageerror',e=>errors.push(String(e)));page.on('console',m=>{if(authenticated && m.type()==='error')errors.push(m.text());});
page.on('request',r=>{if(r.url().startsWith('http')&&new URL(r.url()).origin!==url)offsite.push(r.url());resources.push(r.url().split('?')[0]);});
await page.exposeFunction('spatialCsp',(dir,uri)=>csp.push([dir,uri]));
await page.addInitScript(()=>document.addEventListener('securitypolicyviolation',e=>window.spatialCsp(e.effectiveDirective,e.blockedURI)));
const btn=(root,name)=>root.getByRole('button',{name,exact:true});
try{
  await page.goto(url+'/workbench/');await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');await btn(page,'Войти').click();
  await page.getByLabel('Найти проект').fill(job.project);authenticated=true;await page.getByLabel('Рабочая ветвь').fill(job.branch);
  await btn(page.locator('[data-project-id="'+job.project+'"]'),'Открыть рабочую ветвь').click();await btn(page,'Расписание').click();
  const dialog=page.getByRole('region',{name:'Расписание',exact:true});
  await dialog.getByRole('combobox',{name:/Задание ветви/}).selectOption(job.job_id);
  if(layer==='map')await dialog.getByLabel('Выход расписания').selectOption('check');
  const fig=dialog.locator('.aps-calendar-figure');await expect(fig.locator('.barlayer').first()).toBeVisible();
  const picker=await openSelection(dialog);await markField(picker,'panel:'+layer);
  if(layer==='map')await markField(picker,'plan:el_deg');
  await picker.getByRole('button',{name:/^Сохранить выбор/}).click();
  if(resources.some(p=>p.includes('/cesium/')||p.includes('/calendar/spatial')||p.includes('station-map-')||p.includes('orbit-view-')))throw Error('Eager spatial fetch');
  let evidence;
  if(layer==='map'){
    await dialog.getByRole('button',{name:/^Графики \(/}).click();
    await btn(dialog,'Карта станций').click();const view=dialog.getByRole('region',{name:'Карта станций'});
    await expect(view.locator('.station-map')).toHaveAttribute('data-ready','true');
    await view.locator('button.station-pin').first().click();await expect(view.getByLabel('Скан станции')).toBeVisible();
    await view.getByLabel('Скан станции').selectOption(JSON.parse(selection).id);
    await expect(view.getByText('На '+JSON.parse(selection).time+' с — '+JSON.parse(selection).id+'.',{exact:true})).toBeVisible();
    await expect.poll(()=>fig.evaluate(el=>el.data.filter(t=>t.name==='Выбранное время').map(t=>t.x[0]))).toEqual([JSON.parse(selection).time,JSON.parse(selection).time]);
    const traces=await fig.evaluate(el=>el.data.filter(t=>t.mode==='lines+markers').map(t=>({name:t.name,width:t.line.width})));
    if(traces.filter(t=>t.width===4).length!==1)throw Error(JSON.stringify(traces));
    await view.scrollIntoViewIfNeeded();await page.screenshot({path:path.join(out,'stations.png')});
    evidence={traces,view:await view.innerText(),markers:await view.locator('button.station-pin[data-active=true]').count()};
  }else{
    await btn(dialog,'Орбита аппарата').click();const view=dialog.getByRole('region',{name:'Орбита аппарата'});
    await expect(view.locator('.orbit-globe')).toHaveAttribute('data-ready','true',{timeout:17500});
    await view.getByLabel('Отсчёт орбиты').selectOption('5');
    await expect.poll(()=>fig.evaluate(el=>el.data.filter(t=>t.name==='Выбранное время').map(t=>t.x[0]))).toEqual([5]);
    await expect(view.getByLabel('Отсчёт орбиты')).toHaveValue('5');
    await view.scrollIntoViewIfNeeded();await page.screenshot({path:path.join(out,'orbit-earth.png')});
    await btn(view,'Выделенный участок').click();await page.screenshot({path:path.join(out,'orbit-detail.png')});
    evidence={view:await view.innerText(),times:await view.getByLabel('Отсчёт орбиты').locator('option').allTextContents()};
  }
  if(errors.length||offsite.length||csp.length)throw Error(JSON.stringify({errors,offsite,csp}));
  await writeFile(path.join(out,layer+'-browser.json'),JSON.stringify({job,layer,evidence,errors,offsite,csp,assets:[...new Set(resources.filter(p=>/cesium|maplibre|station-map-|orbit-view-/.test(p)))]},null,2));
}catch(e){await writeFile(path.join(out,layer+'-failure.txt'),String(e)+'\n'+JSON.stringify({errors,offsite,csp})+'\n'+await page.locator('body').ariaSnapshot());throw e;}
finally{await browser.close();}
