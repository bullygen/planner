import {readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {openSelection,markField,applySelection} from './calendar-selection.mjs';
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
  if(job.step||layer!=='orbit')await dialog.getByLabel('Выход расписания').selectOption(job.step??'check');
  const fig=dialog.locator('.aps-calendar-figure');await expect(fig.locator('.barlayer').first()).toBeVisible();
  await expect(btn(page,'Карта и орбита')).toBeVisible();
  const picker=await openSelection(dialog);
  await expect(picker.locator('input[value="panel:map"],input[value="panel:orbit"]')).toHaveCount(0);
  if(layer==='map')await markField(picker,'plan:el_deg');
  await applySelection(picker);
  if(resources.some(p=>/\/cesium\/|\/calendar\/spatial|station-map-|orbit-view-|maplibre/.test(p)))throw Error('Eager spatial fetch');
  const space=page.getByRole('region',{name:'Карта и орбита',exact:true});
  const map=space.getByRole('region',{name:'Карта станций'});
  const globe=space.getByRole('region',{name:'Орбита аппарата'});
  const sample=globe.getByLabel('Отсчёт орбиты');
  const openSpace=async()=>{
    await btn(page,'Карта и орбита').click();
    await expect(dialog).toBeHidden();
    await expect(space.getByRole('combobox',{name:/Задание ветви/})).toHaveValue(job.job_id);
    await expect(space.getByRole('group',{name:'Действия с расписанием'})).toHaveCount(0);
    if(layer!=='orbit')await expect(map.locator('.station-map')).toHaveAttribute('data-ready','true',{timeout:15000});
    if(layer!=='map')await expect(globe.locator('.orbit-globe')).toHaveAttribute('data-ready','true',{timeout:17500});
    expect(await space.ariaSnapshot()).not.toMatch(/SOAP v\d|(?<![.\d])[0-9a-f]{16,}/i);
  };
  const returnToPlan=async times=>{
    await btn(page,'Расписание').click();
    await expect(space).toBeHidden();
    await expect(fig).toBeVisible();
    await expect.poll(()=>fig.evaluate(el=>el.data?.filter(t=>t.name==='Выбранное время').map(t=>t.x[0]))).toEqual(times);
  };
  await openSpace();
  let evidence;
  if(layer==='map'){
    const {id,time}=JSON.parse(selection);
    await map.locator('button.station-pin').first().click();
    const station=await map.getByLabel('Станция на карте').inputValue();
    await map.getByLabel('Скан станции').selectOption(id);
    await expect(map.getByText('На '+time.toLocaleString('ru-RU')+' с — '+id+'.',{exact:true})).toBeVisible();
    await page.screenshot({path:path.join(out,'stations.png')});
    evidence={view:await map.innerText(),markers:await map.locator('button.station-pin[data-active=true]').count()};
    await returnToPlan([time,time]);
    const curves=()=>fig.evaluate(el=>el.data.filter(t=>t.mode==='lines+markers').map(t=>({name:t.name,width:t.line.width})));
    await expect.poll(async()=>(await curves()).filter(t=>t.width===4).length).toBe(1);
    evidence.traces=await curves();
    await openSpace();
    await expect(map.getByLabel('Станция на карте')).toHaveValue(station);
  }else if(layer==='combined'){
    const choice=globe.getByRole('combobox',{name:'Траектория',exact:true});
    await expect(choice.locator('option')).toHaveCount(2);
    const names=await choice.locator('option').allTextContents();
    expect(new Set(names).size).toBe(2);
    await expect(map.locator('.station-pin')).toHaveCount(3);
    await choice.selectOption({index:1});
    await sample.selectOption('35');
    await expect(sample).toHaveValue('35');
    const active=map.locator('button.station-pin[data-active=true]');
    await expect(active).toHaveCount(1);
    await expect.poll(()=>active.evaluate(el=>{
      const r=el.getBoundingClientRect();
      return document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)===el;
    })).toBe(true);
    await active.click();
    await expect(map.getByLabel('Скан станции')).toBeVisible();
    await expect(globe).toContainText('Связь со станциями');
    expect(await globe.getByRole('button',{name:'Земля и траектория'}).evaluate(el=>getComputedStyle(el,'::before').content)).toBe('none');
    await page.screenshot({path:path.join(out,'combined.png')});
    await returnToPlan([35]);
    await openSpace();
    await expect(choice.locator('option:checked')).toHaveText(names[1]);
    evidence={names};
  }else{
    const originalSamples=await sample.locator('option').count();
    await sample.selectOption('5');
    await expect(sample).toHaveValue('5');
    await globe.scrollIntoViewIfNeeded();
    await page.screenshot({path:path.join(out,'orbit-earth.png')});
    await returnToPlan([5]);
    await dialog.getByText('Период отображения',{exact:true}).click();
    await dialog.getByLabel('От, с',{exact:true}).fill('2');
    await dialog.getByLabel('До, с',{exact:true}).fill('5');
    await btn(dialog,'Показать период').click();
    await expect.poll(()=>fig.evaluate(el=>el._fullLayout.xaxis.range)).toEqual([2,5]);
    await openSpace();
    await expect(sample.locator('option')).toHaveText(['2 с','3 с','4 с','5 с']);
    await btn(globe,'Выделенный участок').click();
    await page.screenshot({path:path.join(out,'orbit-detail.png')});
    evidence={view:await globe.innerText(),times:await sample.locator('option').allTextContents()};
    if(job.step){
      const step=space.getByLabel('Выход расписания');
      await step.selectOption('schedule');
      await expect(globe).toBeHidden();
      await step.selectOption(job.step);
      await expect(sample.locator('option')).toHaveCount(originalSamples);
    }
  }
  await space.getByRole('combobox',{name:/Задание ветви/}).selectOption('');
  await expect(space.locator('.station-map,.orbit-globe')).toHaveCount(0);
  if(errors.length||offsite.length||csp.length)throw Error(JSON.stringify({errors,offsite,csp}));
  await writeFile(path.join(out,layer+'-browser.json'),JSON.stringify({job,layer,evidence,errors,offsite,csp,assets:[...new Set(resources.filter(p=>/cesium|maplibre|station-map-|orbit-view-/.test(p)))]},null,2));
}catch(e){await writeFile(path.join(out,layer+'-failure.txt'),String(e)+'\n'+JSON.stringify({errors,offsite,csp})+'\n'+await page.locator('body').ariaSnapshot());throw e;}
finally{await browser.close();}
