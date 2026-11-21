import {openSelection,markField,applySelection} from './calendar-selection.mjs';
import {readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
const [phase,url,out]=process.argv.slice(2);
const c=JSON.parse(await readFile(path.join(out,'method-project.json'),'utf8'));
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1560,height:1020}});
page.setDefaultTimeout(8500);
const button=name=>page.getByRole('button',{name,exact:true});
try{
  await page.goto(url+'/workbench/');
  await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
  await button('Войти').click();
  await page.getByLabel('Найти проект').fill(c.project);
  await expect(page.locator('.project-list li')).toHaveCount(1);
  await page.getByLabel('Рабочая ветвь').fill(c.branch);await button('Открыть рабочую ветвь').click();
  await expect(button('Сменить проект')).toBeVisible({timeout:22000});
  if(phase==='submit'){
    const objects=page.getByRole('tab',{name:'Объекты',exact:true});
    await objects.click();await button(c.graph+' PipelineDefinition').click();
    if(await objects.getAttribute('aria-selected')==='true')await objects.click();
    for(const [step,method] of [['schedule','Жадный поиск'],['repair','Минимизация конфликтов']]){
      await page.locator('.react-flow__node[data-id="'+step+'"]').click();
      const select=page.locator('select[id$="solver_method"]:visible');
      await select.selectOption({label:method});
      await expect(select.locator('option:checked')).toHaveText(method);
      if(step==='repair')await page.screenshot({path:path.join(out,'graph-solver.png')});
    }
    const state=await page.request.get(url+'/api/v1/projects/'+c.project+'/branches/'+c.branch);
    if(!state.ok()) throw Error(await state.text());
    const items=(await state.json()).project.items;
    let n=1;while(Object.hasOwn(items,'Выбор методов '+n)) n++;
    const name='Выбор методов '+n;
    await page.getByLabel('Имя версии графа',{exact:true}).fill(name);
    const saved=page.waitForResponse(r=>r.url().endsWith('/configure')&&r.request().method()==='POST');
    await button('Сохранить граф').click();const version=await saved;
    if(!version.ok())throw Error(await version.text());
    const rev=(await version.json()).revision;
    const queued=page.waitForResponse(r=>r.url().endsWith('/jobs')&&r.request().method()==='POST');
    await button('Запустить').click();const reply=await queued;
    if(!reply.ok())throw Error(await reply.text());
    await writeFile(path.join(out,'method-job.json'),JSON.stringify({...await reply.json(),rev,name},null,2));
  }else{
    const job=JSON.parse(await readFile(path.join(out,'method-job.json'),'utf8'));
    await button('Календарь').click();const pane=page.getByRole('dialog',{name:'Календарь расписания'});
    await pane.getByRole('combobox',{name:/Задание ветви/}).selectOption(job.job_id);
    await pane.getByLabel('Выход расписания').selectOption('schedule');
    const picker=await openSelection(pane);
    await picker.getByLabel('Найти величину').fill('Время наблюдения');
    await picker.getByRole('checkbox',{name:/Время наблюдения, scan-0/}).first().check();
    await picker.getByLabel('Найти величину').fill('');
    await markField(picker,'plan:el_deg');await applySelection(picker);
    const figure=pane.locator('.aps-calendar-figure');
    await expect.poll(()=>figure.evaluate(el=>[...new Set((el.data ?? [])
      .filter(t=>t.mode==='lines+markers' && t.y?.some(Number.isFinite)).map(t=>t.xaxis))].sort()),
      {timeout:18000}).toEqual(['x2','x3']);
    await writeFile(path.join(out,'suitability-figure.json'),JSON.stringify(await figure.evaluate(el=>({
      traces:el.data.filter(t=>t.mode==='lines+markers').map(t=>({name:t.name,x:t.x,y:t.y,axis:t.xaxis})),
      ranges:[el._fullLayout.xaxis,el._fullLayout.xaxis2,el._fullLayout.xaxis3].map(axis=>axis.range)
    })),null,2));
    await figure.scrollIntoViewIfNeeded();
    await page.screenshot({path:path.join(out,'suitability-and-state.png')});
  }
}catch(e){await writeFile(path.join(out,'method-failure.txt'),await page.locator('body').ariaSnapshot());await page.screenshot({path:path.join(out,'method-failure.png')}); throw e;}
finally{await browser.close();}
