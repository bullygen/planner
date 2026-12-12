import path from 'node:path';
import {readFile,writeFile} from 'node:fs/promises';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {openSelection,markField,applySelection} from './calendar-selection.mjs';

const [url,out,project,branch,route='science']=process.argv.slice(2);
const cases=JSON.parse(await readFile(path.join(out,'catalogue.json'),'utf8'));
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1500,height:1050}});
page.setDefaultTimeout(9000);
const events=[],errors=[],responses=[];
page.on('pageerror',e=>errors.push(String(e)));
page.on('response',r=>{const u=new URL(r.url());if(u.pathname.endsWith('/calendar/series') && u.searchParams.has('field'))
    responses.push({job:u.pathname.split('/').at(-3),field:u.searchParams.get('field'),status:r.status()});});
const pane=page.getByRole('region',{name:'Расписание',exact:true});
const fig=pane.locator('.aps-calendar-figure');
const jobs=pane.getByRole('combobox',{name:/Задание ветви/});
async function select(kind){
    const record=cases[kind];
    await jobs.selectOption(record.job_id);
    if(kind==='invalid'){
        await expect(pane.getByRole('status')).toHaveText('FAILED');
        await expect(pane.getByRole('alert')).toBeVisible();
        await expect(pane.getByRole('alert').first()).toContainText('1816_SPECTRUM_INPUT');
        await expect(fig).toHaveCount(0);
        events.push({kind,error:await pane.getByRole('alert').first().innerText()});
        return;
    }
    if(kind==='eop')await pane.getByLabel('Выход расписания').selectOption('check');
    await expect.poll(()=>fig.evaluate(el=>new Set(el.data?.find(t=>t.name==='Действия')?.customdata ?? []).size).catch(()=>0),
        {timeout:14000}).toBe(record.actions);
    await expect.poll(()=>fig.evaluate(el=>el.data.filter(t=>t.mode==='lines+markers').length)).toBe(0);
}
async function choose(kind,ending,source,options={}){
    const record=cases[kind],picker=await openSelection(pane);
    await expect(picker.getByText('Загрузка…',{exact:true})).toHaveCount(0,{timeout:14000});
    const ids=await picker.locator('input[type=checkbox]').evaluateAll(nodes=>nodes.map(n=>n.value));
    const published=record.fields.find(f=>f.source===source && f.id.endsWith(ending));
    if(!published || !ids.includes(published.id))throw Error('Missing published field for '+kind+' '+ending);
    if(options.absent && ids.some(id=>id.endsWith(options.absent)))throw Error('Field leaked from previous result');
    if(!record.origin.network_available && ids.includes('panel:network'))throw Error('Spurious neural network');
    await markField(picker,published.id);
    await applySelection(picker);
    await expect.poll(()=>fig.evaluate(el=>el.data.filter(t=>t.mode==='lines+markers' && t.y.some(Number.isFinite)).length),{timeout:14000}).toBeGreaterThan(0);
    const traces=await fig.evaluate(el=>el.data.filter(t=>t.mode==='lines+markers').map(t=>({x:t.x,y:t.y})));
    if(record.measurements){
        const observed=traces.flatMap(t=>t.x.map((x,i)=>[x,t.y[i]])).sort((a,b)=>a[0]-b[0]||a[1]-b[1]);
        expect(observed).toEqual([...record.measurements].sort((a,b)=>a[0]-b[0]||a[1]-b[1]));
    }
    if(published.unit && !await fig.evaluate((el,unit)=>(el._fullLayout?.annotations??[]).some(a=>a.text?.includes(unit)),published.unit))
        throw Error('Missing displayed unit '+published.unit);
    events.push({kind,field:published.id,unit:published.unit,traces});
    await page.screenshot({path:path.join(out,kind+'-switch.png')});
    return published.id;
}
try{
    await page.goto(url+'/workbench/');await page.getByLabel('Имя пользователя').fill('route-owner');
    await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
    await page.getByRole('button',{name:'Войти',exact:true}).click();
    await page.getByLabel('Найти проект').fill(project);await page.getByLabel('Рабочая ветвь').fill(branch);
    await page.locator('[data-project-id="'+project+'"]').getByRole('button',{name:'Открыть рабочую ветвь'}).click();
    await page.getByRole('button',{name:'Расписание',exact:true}).click();
    if(route==='science'){
        await select('eop');await choose('eop','["observed_delay_s"]','Научные измерения');
        await select('spectrum');await choose('spectrum','["flux_jy"]','Научные измерения',{absent:'["observed_delay_s"]'});
        expect(cases.spectrum.inference.engine).toBe('example-spectrum-fit');
        expect(cases.eop.inference.engine).toBe('fisher');
        await select('invalid');await page.screenshot({path:path.join(out,'failed-science.png')});
        await select('eop');
        await pane.getByRole('button',{name:/^Графики \(1\)/}).click();
        await expect.poll(()=>fig.evaluate(el=>el.data.filter(t=>t.mode==='lines+markers').reduce((n,t)=>n+t.x.length,0)),{timeout:14000}).toBe(24);
        events.push({kind:'restored-eop',samples:24});
    }else{
        await select('gds');await choose('gds','plan:az_deg','План');
        await select('assignment');await choose('assignment','plan:az_deg','План');
        await select('joint');await choose('joint',':angle_rad','Исполнение',{absent:':az_deg'});
        await select('gds');await pane.getByRole('button',{name:/^Графики \(1\)/}).click();
        await expect.poll(()=>fig.evaluate(el=>el.data.filter(t=>t.mode==='lines+markers' && t.x.length).length)).toBeGreaterThan(0);
    }
    if(errors.length||responses.some(r=>r.status!==200))throw Error(JSON.stringify({errors,responses}));
    await writeFile(path.join(out,'browser-'+route+'.json'),JSON.stringify({events,responses,errors},null,2));
}catch(e){
    await writeFile(path.join(out,'failure-'+route+'.txt'),(await pane.ariaSnapshot())+'\n'+String(e));throw e;
}finally{await browser.close();}
