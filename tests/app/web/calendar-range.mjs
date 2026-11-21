import {openSelection,markField,applySelection} from './calendar-selection.mjs';
import {writeFile} from 'node:fs/promises';
import path from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [url,out,project,branch,job] = process.argv.slice(2);
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1560,height:1050}});
const button=name=>page.getByRole('button',{name,exact:true});
const errors=[],violations=[],fetches=[],readings=[];
page.on('requestfinished',r=>{
  const u=new URL(r.url());
  if(!u.pathname.endsWith('/calendar/series') || !u.searchParams.has('field'))return;
  readings.push({field:u.searchParams.get('field'),start_s:Number(u.searchParams.get('start_s')),
    end_s:Number(u.searchParams.get('end_s')),request_to_last_byte_ms:r.timing().responseEnd});
});
page.on('pageerror',e=>errors.push(String(e)));
await page.exposeFunction('apsCsp', (directive,uri)=>violations.push([directive,uri]));
await page.addInitScript(()=>document.addEventListener('securitypolicyviolation',e=>window.apsCsp(e.effectiveDirective,e.blockedURI)));
page.on('response',r=>{
  const u=new URL(r.url());
  if(u.pathname.endsWith('/calendar/series') && u.searchParams.has('field'))
    fetches.push({id:u.searchParams.get('field'),a:Number(u.searchParams.get('start_s')),b:Number(u.searchParams.get('end_s')),status:r.status()});
});
const figure=page.locator('.aps-calendar-figure');
async function axes(){
  return figure.evaluate(el=>Object.entries(el._fullLayout??{}).filter(([k])=>/^xaxis\d*$/.test(k))
    .map(([,v])=>({range:v.range,left:v._offset,width:v._length})));
}
async function aligned(test){
  await expect.poll(async()=>{
    const a=await axes();return a.length===3 && a.every(v=>Math.abs(v.range[0]-a[0].range[0])+Math.abs(v.range[1]-a[0].range[1])<1e-6 &&
      v.left===a[0].left && v.width===a[0].width) && test(a[0].range);
  },{timeout:12000}).toBe(true);
  return (await axes())[0].range;
}
async function drag(subplot,from,to,shift=false,capture){
  const area=figure.locator('g.'+subplot+' > rect.nsewdrag');
  await area.scrollIntoViewIfNeeded();
  const rect=await area.boundingBox(),y=rect.y+rect.height*.15;
  if(shift)await page.keyboard.down('Shift');
  await page.mouse.move(rect.x+from*rect.width,y);await page.mouse.down();
  await page.mouse.move(rect.x+to*rect.width,y+5,{steps:12});
  if(capture){
    await expect(figure.locator('.zoombox').first()).toBeVisible();
    await page.screenshot({path:path.join(out,capture)});
  }
  await page.mouse.up();if(shift)await page.keyboard.up('Shift');
}
try{
  await page.goto(url+'/workbench/');
  await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
  await button('Войти').click();await page.getByLabel('Найти проект').fill(project);
  const card=page.locator('[data-project-id="'+project+'"]');
  await page.getByLabel('Рабочая ветвь').fill(branch);
  await card.getByRole('button',{name:'Открыть рабочую ветвь'}).click();
  await expect(button('Календарь')).toBeVisible({timeout:20000});await button('Календарь').click();
  const dialog=page.getByRole('dialog',{name:'Календарь расписания'});
  await dialog.getByText('Задание из другой ветви',{exact:true}).click();
  await dialog.getByLabel('ID задания',{exact:true}).fill(job);await button('Открыть задание').click();
  await dialog.getByLabel('Выход расписания',{exact:true}).selectOption('check');
  await expect(figure.locator('.barlayer')).toBeVisible({timeout:15000});
  const picker=await openSelection(dialog);
  for(const id of ['plan:el_deg','plan:az_deg'])await markField(picker,id);
  await applySelection(picker);
  await expect.poll(()=>figure.locator('.scatterlayer .js-line').count(),{timeout:15000}).toBeGreaterThanOrEqual(6);
  await aligned(([a,b])=>a===0 && b===1280);
  const geometry=await figure.evaluate(el=>{
    const boundary=el.getBoundingClientRect();
    const labels=[...el.querySelectorAll('g[class$="tick"] text,g.annotation-text-g text')].filter(t=>t.isConnected && t.textContent);
    return {engine:el.classList.contains('js-plotly-plot'),coords:el.data.filter(t=>t.type==='scatter').map(t=>({
      name:t.name,mode:t.mode,breaks:t.connectgaps,count:t.x.length})),ranges:JSON.parse(el.dataset.timeRanges),
      outside:labels.filter(t=>{const r=t.getBoundingClientRect();return r.width && (r.left<boundary.left-2 || r.right>boundary.right+2);}).map(t=>t.textContent)};
  });
  if(!geometry.engine || geometry.coords.some(t=>t.mode!=='lines+markers'||t.breaks!==false||t.count<2) || geometry.outside.length)throw Error(JSON.stringify(geometry));
  await page.screenshot({path:path.join(out,'native-schedule-lines.png')});
  let unblock;
  const waiting=new Promise(resolve=>{unblock=resolve;});
  let held=0;
  await page.route(url=>url.pathname.endsWith('/calendar/series') && url.searchParams.has('field') &&
    Math.abs(Number(url.searchParams.get('start_s'))-320)<3,async route=>{
    held++;await waiting;await route.continue();
  });
  await drag('x2y2',.25,.75,true,'native-selection.png');
  const zoom=await aligned(([a,b])=>Math.abs(a-320)<3 && Math.abs(b-960)<3);
  // Keep both range requests in flight and check that the existing polylines are still drawable.
  try{
    await expect.poll(()=>held).toBe(2);
    await expect.poll(()=>figure.evaluate(el=>el.data.filter(t=>t.mode==='lines+markers' && t.x.length===8).length)).toBe(6);
  }finally{unblock();}
  await expect.poll(()=>figure.evaluate(el=>el.data.filter(t=>t.mode==='lines+markers' && t.x.length===6).length),
    {timeout:15000}).toBe(6);
  await expect(dialog.getByText(/Загрузка действий выбранного интервала/)).toHaveCount(0);
  await page.screenshot({path:path.join(out,'native-zoom.png')});
  await drag('xy',.6,.4);
  const pan=await aligned(([a,b])=>a>zoom[0]+30 && Math.abs((b-a)-(zoom[1]-zoom[0]))<1);
  const lower=figure.locator('g.x3y3 > rect.nsewdrag');await lower.scrollIntoViewIfNeeded();const rect=await lower.boundingBox();
  await page.mouse.move(rect.x+rect.width*.48,rect.y+rect.height/2);await page.mouse.wheel(0,-220);
  const wheel=await aligned(([a,b])=>b-a<(pan[1]-pan[0])*.98);
  await expect.poll(()=>fetches.some(f=>Math.abs(f.a-wheel[0])+Math.abs(f.b-wheel[1])<1e-5 && f.status===200),
    {timeout:10000}).toBe(true);
  await lower.scrollIntoViewIfNeeded();await lower.dblclick({position:{x:rect.width*.6,y:rect.height*.2}});
  await aligned(([a,b])=>Math.abs(a)<.001 && Math.abs(b-1280)<.001);
  await expect(figure.locator('.barlayer .bartext')).toHaveCount(0);
  if(errors.length || violations.length)throw Error(JSON.stringify({errors,violations}));
  await writeFile(path.join(out,'native-gestures.json'),JSON.stringify({engine:'Plotly.js',geometry,zoom,pan,wheel,reset:[0,1280],
    curves_retained_while_zoom_requests_held:6,zoom_traces_with_original_brackets:6,readings,fetches,errors,violations},null,2));
}catch(e){await writeFile(path.join(out,'figure-failure.txt'),await page.locator('body').innerText());await writeFile(path.join(out,'figure-errors.json'),JSON.stringify({errors,violations,axes:await axes(),fetches}));await page.screenshot({path:path.join(out,'figure-failure.png')});throw e;}
finally{await browser.close();}
