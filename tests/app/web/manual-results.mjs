// Inspect four published windows from the project and job produced by manual-physics.mjs.
import assert from 'node:assert/strict';
import {mkdir,readFile} from 'node:fs/promises';
import {join} from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {openSelection,markField,applySelection} from './calendar-selection.mjs';
import {findTechnicalLabels} from './menu-labels.mjs';

const [scenario,root='http://127.0.0.1:8080',phase='all']=process.argv.slice(2);
assert.match(scenario,/^S0[1-9]$/);
const directory=process.env.APS_BROWSER_EVIDENCE_DIRECTORY;
const screenshots=process.env.APS_SCREENSHOT_DIRECTORY??'build/screenshots';
assert.ok(directory);
const record=JSON.parse(await readFile(join(directory,scenario+'-project.json'),'utf8'));
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1600,height:1060},storageState:join(directory,scenario+'-session.json')});
const btn=(parent,name)=>parent.getByRole('button',{name,exact:true});
page.setDefaultTimeout(12000);
const errors=[];page.on('pageerror',e=>errors.push(e.message));
const info={scenario,phase};
async function get(path,params){
  const res=await page.request.get(root+path,{params});assert.ok(res.ok(),await res.text());return res.json();
}
async function capture(view){
  await mkdir(screenshots,{recursive:true});assert.deepEqual(errors,[]);
  assert.deepEqual(await findTechnicalLabels(page),[],view+' содержит служебную подпись');
  await page.screenshot({path:join(screenshots,scenario+'-'+view+'.png'),animations:'disabled'});
}
try{
  await page.goto(root+'/workbench/');
  await page.getByLabel('Найти проект').fill(record.project);await page.getByLabel('Рабочая ветвь').fill(record.branch);
  await btn(page.locator('[data-project-id="'+record.project+'"]'),'Открыть рабочую ветвь').click();
  const base='/api/v1/projects/'+record.project,objects=page.getByRole('tab',{name:'Объекты',exact:true});
  await expect(objects).toBeVisible();
  const branch=await get(base+'/branches/'+record.branch),scene=branch.project.items[record.graph];
  assert.ok(scene?.steps);
  if(await objects.getAttribute('aria-selected')!=='true')await objects.click();
  await btn(page.locator('.object-list'),record.graph+' PipelineDefinition').click();
  await expect(page.getByLabel('Название графа')).toHaveValue(record.graph);
  if(phase==='all'||phase==='boards'){
    await btn(page,'Мир и модели').click();
    if(await objects.getAttribute('aria-selected')!=='true')await objects.click();
    const binding=await get(base+'/branches/'+record.branch+'/workflow-bindings',{object_name:record.graph});
    assert.ok(Object.values(record.worlds).includes(binding.bindings.world));
    await page.getByLabel('Сохранённый состав',{exact:true}).selectOption(binding.bindings.world);
    if(await objects.getAttribute('aria-selected')==='true')await objects.click();
    const world=page.locator('.world-canvas');
    await expect(world.locator('.world-node-component').first()).toBeVisible();
    await world.locator('.react-flow__controls-fitview').click();
    const labels=await world.locator('.world-node-component strong').allTextContents();
    assert.ok(labels.length>=2 && labels.every(label=>label.trim()));info.worldComponents=labels;
    await capture('world');await btn(page,'Вычисления').click();
    const flow=page.locator('.canvas[aria-label="Схема вычислений"]');
    for(const key of Object.keys(scene.steps))await expect(flow.locator('.react-flow__node[data-id="'+key+'"]')).toBeVisible();
    assert.doesNotMatch(await flow.innerText(),/\bexperiment-system-\d+\.\d+/i);
    await flow.locator('.react-flow__controls-fitview').click();
    info.workflowSteps=Object.keys(scene.steps).length;await capture('workflow');
  }
  if(phase==='all'||phase==='calendar'){
    if(await objects.getAttribute('aria-selected')==='true')await objects.click();
    const job=base+'/jobs/'+record.job;const state=await get(job);
    assert.equal(state.status,'COMPLETE',String(state.error?.message??state.error??state.status));
    const result=(await get(job+'/result')).result.data;
    assert.deepEqual(Object.keys(result.steps).sort(),Object.keys(scene.steps).sort());
    for(const [name,step] of Object.entries(result.steps))assert.equal(step.status,'COMPLETE',name+' '+(step.error??step.status));
    info.completedSteps=Object.keys(result.steps).length;
    await btn(page,'Календарь').click();
    const panel=page.getByRole('region',{name:'Календарь расписания'});
    await panel.getByRole('combobox',{name:/Задание ветви/}).selectOption(record.job);
    const selector=panel.getByLabel('Выход расписания'),wanted=record.stepNames.check??record.stepNames.schedule;
    const {outputs}=await get(job+'/calendar/outputs');
    const output=outputs.find(row=>row.step===wanted && row.available!==false)??outputs.find(row=>row.available!==false);
    assert.ok(output,'У выбранного задания нет опубликованного расписания');
    const selection=output.variant===undefined?output.step??'':JSON.stringify([output.step,output.variant]);
    if(outputs.length>1 || output.variant!==undefined)await selector.selectOption(selection);
    if(scenario==='S02'){
      await expect(selector.locator('option[value="'+record.stepNames.schedule+'"]')).toHaveText('После планирования');
      await expect(selector.locator('option[value="'+record.stepNames.check+'"]')).toHaveText('После проверки');
      await expect(selector).toHaveValue(record.stepNames.check);
    }
    const fig=panel.locator('.aps-calendar-figure');
    await expect(fig.locator('.barlayer').first()).toBeVisible({timeout:18000});
    const query={...(output.step===null?{}:{step:output.step}),...(output.variant===undefined?{}:{variant:output.variant})};
    const published=await get(job+'/calendar',query);
    const plot=job+'/calendar/series', catalog=await get(plot,query);
    const intervals=await fig.evaluate(el=>el.data.filter(v=>v.type==='bar').flatMap(v=>v.x.map((duration,i)=>[Number(v.base?.[i]),Number(duration)])).filter(([a,b])=>Number.isFinite(a)&&b>0));
    assert.ok(intervals.length,'Требуются опубликованные интервалы наблюдений');info.intervalCount=intervals.length;
    const expected=published.actions.flatMap(r=>[[r.start_s,r.duration_s],...(r.activities??[]).map(a=>[a.start_s??r.start_s,a.duration_s??r.duration_s])]);
    assert.ok(expected.some(([a,b])=>intervals.some(([x,y])=>Math.abs(a-x)<1e-5 && Math.abs(b-y)<1e-5)),'Интервал должен относиться к выбранному расчёту');
    await capture('schedule');
    const chosen=[],sources=new Set(),fieldValues=[];
    const observables={
      S01:[/visibility|group_delay/,/coord_[uv]|baseline_length/],
      S02:[/channel_flux_jy/,/\["exposure_s"\]/],
      S03:[/group_delay|delay_s/,/clock|baseline_length/],
      S04:[/flux|irradiance/,/sent_bytes|delivered_bytes/],
      S05:[/sent_bytes|delivered_bytes/,/flux|irradiance/],
      S06:[/group_delay|delay_s/,/baseline_length|clock/],
      S07:[/group_delay|delay_s/,/baseline_length|clock/],
      S08:[/center_of_pressure_y/,/channel_flux_jy/],
      S09:[/visibility|group_delay/,/sent_bytes|baseline_length/],
    };
    const physical=catalog.fields.filter(f=>!f.id.includes('constraint') && f.unit);
    const groups=observables[scenario].map(pattern=>physical.filter(f=>pattern.test(f.id)));
    const preferred=[...groups.flatMap(fields=>fields.slice(0,1)),...groups.flat()];
    const measured=physical.filter(f=>/измерен/i.test(f.source));
    for(const f of new Set([...preferred,...measured,...physical,...catalog.fields])){
      if(chosen.length===2)break;
      if(chosen.some(x=>x.id===f.id || x.label===f.label) || sources.has(f.source+' '+f.unit))continue;
      const data=await get(plot,{...query,field:f.id,line_context:true});
      const samples=(data.groups??[]).flatMap(row=>row.points??[]).filter(pair=>Array.isArray(pair)&&pair.every(Number.isFinite));
      if(!samples.length)continue;
      fieldValues.push(samples);chosen.push(f);sources.add(f.source+' '+f.unit);
    }
    assert.ok(chosen.length,'Нет числового ряда у выбранного расчёта');
    const picker=await openSelection(panel),labels=[];
    for(const field of chosen){
      await markField(picker,field.id);
      const visible=await picker.locator('input[type=checkbox]').evaluateAll((boxes,id)=>boxes.find(b=>b.value===id)?.getAttribute('aria-label'),field.id);
      assert.ok(visible);
      labels.push(field.unit?visible.split(' ('+field.unit+')')[0]:visible.split(', '+field.source)[0]);
    }
    await applySelection(picker);
    await expect.poll(()=>fig.evaluate(el=>new Set(el.data.filter(t=>t.mode==='lines+markers'&&t.y.some(Number.isFinite)).map(t=>t.yaxis)).size),{timeout:18000}).toBe(chosen.length);
    const headings=await fig.evaluate(el=>(el.layout.annotations??[]).map(a=>a.text.replace(/<br\s*\/?>/gi,' ')));
    for(const label of labels)assert.ok(headings.some(heading=>heading.includes(label)),label);
    const drawn=await fig.evaluate(el=>el.data.filter(t=>t.mode==='lines+markers').flatMap(t=>t.y.filter(Number.isFinite)));
    for(const samples of fieldValues)assert.ok(samples.some(([time,value])=>drawn.includes(value)));
    info.fields=chosen.map((f,i)=>({label:f.label,unit:f.unit,samples:fieldValues[i].length}));
    const height=await panel.evaluate(el=>el.scrollHeight>el.clientHeight+2?Math.ceil((el.scrollHeight+80)/.88):0);
    if(height)await page.setViewportSize({width:1600,height:Math.max(1060,height)});
    await capture('plots');
  }
  console.log(JSON.stringify(info));
}finally{await browser.close();}
