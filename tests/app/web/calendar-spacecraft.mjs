import {openSelection,markField,applySelection} from './calendar-selection.mjs';
import path from 'node:path';
import {readFile,writeFile} from 'node:fs/promises';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
const [url,out]=process.argv.slice(2);
const source=JSON.parse(await readFile(path.join(out,'spacecraft-job.json'),'utf8'));
const report=JSON.parse(await readFile(path.join(out,'spacecraft-resources.json'),'utf8'));
const fields=report.fields.map(row=>row.field);
const battery=fields.find(f=>f.source==='Исполнение' && f.id.endsWith(':battery_charge_ah'));
const storage=fields.find(f=>f.source==='Исполнение' && /storage|memory/.test(f.id));
if(!battery || !storage)throw Error('The worker must publish both physical quantities');
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1560,height:1040}});
const button=name=>page.getByRole('button',{name,exact:true});
try{
  await page.goto(url+'/workbench/');
  await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
  await button('Войти').click();await page.getByLabel('Найти проект').fill(source.project);
  const card=page.locator('[data-project-id="'+source.project+'"]');
  await page.getByLabel('Рабочая ветвь').fill(source.branch);await card.getByRole('button',{name:'Открыть рабочую ветвь'}).click();
  await button('Расписание').click();const pane=page.getByRole('region',{name:'Расписание',exact:true});
  await pane.getByRole('combobox',{name:/Задание ветви/}).selectOption(source.job_id);
  await expect(pane.locator('.aps-calendar-figure .barlayer').first()).toBeVisible();
  const response=await page.request.get(url+'/api/v1/projects/'+source.project+'/jobs/'+source.job_id+'/calendar');
  if(!response.ok())throw Error(await response.text());
  const end=Math.min(10,(await response.json()).horizon_s);
  await pane.getByText('Период отображения',{exact:true}).click();
  await pane.getByLabel('От, с',{exact:true}).fill('0');await pane.getByLabel('До, с',{exact:true}).fill(String(end));
  await button('Показать период').click();await pane.getByText('Период отображения',{exact:true}).click();
  const picker=await openSelection(pane);
  for(const selected of [battery,storage])await markField(picker,selected.id);
  await applySelection(picker);
  const fig=pane.locator('.aps-calendar-figure');
  await expect.poll(()=>fig.locator('.scatterlayer path.js-line').count(),{timeout:16000}).toBeGreaterThanOrEqual(2);
  const geometry=await fig.evaluate(el=>{
    const axes=['xaxis','xaxis2','xaxis3'].map(k=>el._fullLayout[k].range);
    const titles=[...el.querySelectorAll('g.annotation text')].map(node=>node.textContent);
    const values=['yaxis2','yaxis3'].map(k=>({ticks:el._fullLayout[k].tickvals,labels:el._fullLayout[k].ticktext}));
    return {axes,titles,values,points:el.data.filter(t=>t.type==='scatter' && t.mode==='lines+markers').map(t=>t.y)};
  });
  if(geometry.axes.some(r=>r[0]!==0 || Math.abs(r[1]-end)>1e-6) || geometry.values.some(ax=>!ax.labels?.length || ax.labels.some(t=>t.length>10)))
    throw Error('Incorrect bounds or unreadable physical axes: '+JSON.stringify(geometry));
  await page.screenshot({path:path.join(out,'spacecraft-balances.png')});
  if(process.env.APS_VERIFY_NARROW==='1'){
    await page.setViewportSize({width:420,height:800});
    await expect.poll(()=>fig.evaluate(el=>el._fullLayout.width),{timeout:6000}).toBeLessThan(425);
    const audit=await fig.evaluate(el=>{
      const b=el.getBoundingClientRect();
      const beyond=[...el.querySelectorAll('g[class$="tick"] text,g.annotation-text-g text')].filter(text=>{
        const rect=text.getBoundingClientRect();return rect.width && (rect.left<b.left-2 || rect.right>b.right+2);
      }).map(text=>text.textContent);
      return {width:b.width,beyond,dialogWidth:el.closest('dialog').clientWidth,scrollWidth:el.closest('dialog').scrollWidth};
    });
    await writeFile(path.join(out,'spacecraft-narrow.json'),JSON.stringify(audit,null,2));
    await fig.scrollIntoViewIfNeeded();await page.screenshot({path:path.join(out,'spacecraft-narrow.png')});
    if(audit.beyond.length || audit.scrollWidth>audit.dialogWidth+2)throw Error('Narrow scale overflow '+JSON.stringify(audit));
  }
  await writeFile(path.join(out,'spacecraft-browser.json'),JSON.stringify({source,battery,storage,display_range_s:[0,end],geometry,real_provider:report.twins},null,2));
}finally{await browser.close();}
