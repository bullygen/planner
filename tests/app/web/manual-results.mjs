// Inspect four published windows from the project and job produced by manual-physics.mjs.
import assert from 'node:assert/strict';
import {mkdir,readFile,writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {openSelection,markField,applySelection,checkPickerWidth,checkAxisLabels} from './calendar-selection.mjs';
import {editRightSection} from './manual-arguments.mjs';
import {findTechnicalLabels} from './menu-labels.mjs';
import {readJson} from './browser-read.mjs';

const [snapshot,root='http://127.0.0.1:8080',phase='all']=process.argv.slice(2);
assert.match(snapshot,/^S0[1-9]$/);
const directory=process.env.APS_BROWSER_EVIDENCE_DIRECTORY;
const screenshots=process.env.APS_SCREENSHOT_DIRECTORY??'build/screenshots';
assert.ok(directory);
const record=JSON.parse(await readFile(join(directory,snapshot+'-project.json'),'utf8'));
const screens=[{width:1366,height:768},{width:1920,height:1080}];
const viewport=screens.find(size=>size.width===Number(process.argv[5]??1920));
assert.ok(viewport,'Выберите ширину 1366 или 1920');
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport,storageState:join(directory,snapshot+'-session.json')});
const btn=(parent,name)=>parent.getByRole('button',{name,exact:true});
page.setDefaultTimeout(12000);
const errors=[];page.on('pageerror',e=>errors.push(e.message));
const info={snapshot,phase,viewport};
const get=(path,params)=>readJson(page,path,params);
async function capture(view){
  await mkdir(screenshots,{recursive:true});assert.deepEqual(errors,[]);
  assert.deepEqual(await findTechnicalLabels(page),[],view+' содержит служебную подпись');
  await page.screenshot({path:join(screenshots,snapshot+'-'+view+'.png'),animations:'disabled'});
}
async function inspect(){
  await page.goto(root+'/workbench/');
  const search=page.getByLabel('Найти проект'),login=page.getByLabel('Имя пользователя');
  await search.or(login).first().waitFor({state:'visible'});
  if(await login.isVisible()){
    const account=JSON.parse(await readFile(join(directory,snapshot+'-login.json'),'utf8'));
    assert.equal(account.origin,new URL(page.url()).origin);
    assert.match(account.username,/^physical-[a-f0-9]{12}$/);
    await login.fill(account.username);
    await page.getByLabel('Пароль',{exact:true}).fill(account.password);
    await btn(page,'Войти').click();await expect(search).toBeVisible();
    await writeFile(join(directory,snapshot+'-session.json'),JSON.stringify(await page.context().storageState()),{mode:0o600});
  }
  await search.fill(record.project);await page.getByLabel('Рабочая ветвь').fill(record.branch);
  await btn(page.locator('[data-project-id="'+record.project+'"]'),'Открыть рабочую ветвь').click();
  const base='/api/v1/projects/'+record.project,objects=page.getByRole('tab',{name:'Объекты',exact:true});
  await expect(objects).toBeVisible();
  if(phase==='reconnect'){
    assert.equal(snapshot,'S05');
    const stream=page.getByTestId('project-stream');
    await expect(stream).toHaveText('Изменения подключены');
    const writes=[];
    let connections=0;
    page.on('request',req=>{
      const path=new URL(req.url()).pathname;
      if(path===base+'/events/stream')connections++;
      if(path.startsWith(base+'/') && req.method()==='POST' && /\/(jobs|configure)$/.test(path))writes.push(path);
    });
    if(await objects.getAttribute('aria-selected')==='true')await objects.click();
    const world=page.locator('.world-canvas');
    await world.locator('.react-flow__controls-fitview').click();
    await world.locator('.react-flow__node[data-id^="model:"]').first().click();
    await btn(page,'Изменить модель').click();
    const palette=page.locator('#edge-palette');
    const field=palette.locator('input[type="number"]:visible:not([disabled])').first();
    await field.fill('12.75');
    await page.context().setOffline(true);
    try{
      await expect(stream).toContainText('восстанавливается');
      for(const value of ['12','12.3','12.34','12.345'])await field.fill(value);
      await expect(field).toHaveValue('12.345');
    }finally{await page.context().setOffline(false);}
    await expect(stream).toHaveText('Изменения подключены');
    assert.equal(connections,1);
    await expect(field).toHaveValue('12.345');
    await page.reload();
    await search.or(objects).first().waitFor();
    if(await search.isVisible()){
      await search.fill(record.project);
      await page.getByLabel('Рабочая ветвь').fill(record.branch);
      await btn(page.locator('[data-project-id="'+record.project+'"]'),'Открыть рабочую ветвь').click();
    }
    await expect(stream).toHaveText('Изменения подключены');
    if(await objects.getAttribute('aria-selected')!=='true')await objects.click();
    await expect(field).toHaveValue('12.345');
    assert.equal(connections,2);
    assert.deepEqual(writes,[]);
    return;
  }
  if(phase==='program'){
    assert.equal(snapshot,'S02');
    if(await objects.getAttribute('aria-selected')==='true')await objects.click();
    const world=page.locator('.world-canvas');
    const model=world.locator('.react-flow__node[data-id^="model:"]').first();
    await expect(model).toBeVisible();
    await world.locator('.react-flow__controls-fitview').click();
    await model.click();
    const properties=page.locator('#edge-inspector');
    await expect(properties).toBeVisible();
    const heading=await properties.locator('h2').first().innerText();
    for(const size of screens){
      await page.setViewportSize(size);
      await btn(page,'Цели').click({timeout:3000});
      const table=page.getByRole('region',{name:'Список целей'});
      await expect(table.getByRole('row').nth(1)).toBeVisible();
      await page.getByRole('button',{name:'Мир и модели',exact:true}).click();
      await expect(properties.locator('h2').first()).toHaveText(heading);
      await expect(properties).toBeVisible();
    }
    await expect(properties).toContainText('Учебный пример SOAP');
    await expect(properties).not.toContainText('flight acceptance');
    return;
  }
  const branch=await get(base+'/branches/'+record.branch),scene=branch.project.items[record.graph];
  assert.ok(scene?.steps);
  assert.equal(branch.active_workflow,record.graph);
  await btn(page,'Вычисления').click();
  const openedGraph=page.locator('.canvas[aria-label="Схема вычислений"]');
  await expect(openedGraph).toBeVisible();
  const training=['S06','S07'].includes(snapshot);
  if(training)await btn(openedGraph,'Все шаги').click();
  for(const key of Object.keys(scene.steps))await expect(openedGraph.locator('.react-flow__node[data-id="'+key+'"]')).toBeAttached();
  if(phase==='all'||phase==='boards'){
    await btn(page,'Мир и модели').click();
    if(await objects.getAttribute('aria-selected')!=='true')await objects.click();
    const binding=await get(base+'/branches/'+record.branch+'/workflow-bindings',{object_name:record.graph});
    assert.ok(Object.values(record.worlds).includes(binding.bindings.world));
    await page.getByLabel('Мир проекта',{exact:true}).selectOption(binding.bindings.world);
    if(await objects.getAttribute('aria-selected')==='true')await objects.click();
    const world=page.locator('.world-canvas');
    await expect(world.locator('.world-node-component').first()).toBeVisible();
    await world.locator('.react-flow__controls-fitview').click();
    const labels=await world.locator('.world-node-component strong').allTextContents();
    assert.ok(labels.length>=2 && labels.every(label=>label.trim()));info.worldComponents=labels;
    await capture('world');await btn(page,'Вычисления').click();
    const flow=page.locator('.canvas[aria-label="Схема вычислений"]');
    if(training){
      await expect(flow.locator('.react-flow__node')).toHaveCount(7);
      await expect(flow.locator('.react-flow__edge')).toHaveCount(snapshot==='S06'?9:8);
      await capture('training-stages');
      await btn(flow,'Все шаги').click();
    }
    for(const key of Object.keys(scene.steps))await expect(flow.locator('.react-flow__node[data-id="'+key+'"]')).toBeVisible();
    assert.doesNotMatch(await flow.innerText(),/\bexperiment-system-\d+\.\d+/i);
    await flow.locator('.react-flow__controls-fitview').click();
    info.workflowSteps=Object.keys(scene.steps).length;await capture('workflow');
  }
  if(phase==='reference'){
    assert.equal(snapshot,'S08');
    await btn(page,'Мир и модели').click();
    if(await objects.getAttribute('aria-selected')==='true')await objects.click();
    const {bindings}=await get(base+'/branches/'+record.branch+'/workflow-bindings',{object_name:record.graph});
    const model=branch.project.items[bindings.world].data.model_bindings.find(b=>b.object_id==='instrument:radiometer').input_ref;
    const configured=await editRightSection(page,model,2);
    const {revision}=await configured.json();
    assert.notEqual(revision,record.revision);
    const saved=await get(base+'/branches/'+record.branch+'/workflow',{object_name:record.graph,revision});
    assert.deepEqual(Object.keys(saved.files).sort(),['main.py','world.py']);
    assert.notEqual(saved.bindings.world,bindings.world);
    const queued=page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/jobs'));
    await btn(page,'Запустить').click();
    const response=await queued;
    assert.ok(response.ok(),await response.text());
    assert.equal(response.request().postDataJSON().revision,revision);
    info.job_id=(await response.json()).job_id;
    await writeFile(join(directory,'S08-reference.json'),JSON.stringify(info),{mode:0o600});
  }
  if(phase==='compare'){
    assert.equal(snapshot,'S08');
    await btn(page,'Расписание').click();
    const panel=page.getByRole('region',{name:'Расписание',exact:true});
    await panel.getByRole('combobox',{name:/Задание ветви/}).selectOption(record.job);
    await btn(panel,'Открыть результат').click();
    const reference=process.env.APS_REFERENCE_JOB??JSON.parse(await readFile(join(directory,'S08-reference.json'),'utf8')).job_id;
    assert.ok(reference && reference!==record.job,'Укажите опорное задание в APS_REFERENCE_JOB');
    const selector=page.getByLabel('Опорное задание');
    await expect(selector).toBeVisible();
    await expect(btn(page,'Сравнить экраны')).toBeDisabled();
    await selector.selectOption(reference);
    await expect(btn(page,'Сравнить экраны')).toBeEnabled();
    const submitted=page.waitForResponse(r=>r.url().endsWith('/scripts/jobs'),{timeout:20000});
    const applied=page.waitForResponse(r=>r.url().endsWith('/scripts'));
    await btn(page,'Сравнить экраны').click();
    const script=await applied, job=await submitted;
    assert.ok(script.ok() && job.ok());
    const config=script.request().postDataJSON().configuration;
    assert.match(config.entrypoint,/^variants(_[0-9]+)?[.]py$/);
    assert.deepEqual(config.argv,['--compare-saved']);
    assert.equal(config.outputs.report.path,'report.json');
    assert.equal(Object.keys(config.results).length,8);
    for(const [id,prefix] of [[record.job,''],[reference,'reference_']]){
      const {revision,manifest}=await get(base+'/jobs/'+id+'/result');
      const items=(await get(base+'/branches/'+record.branch,{revision})).project.items;
      const steps=Object.entries(items[manifest.pipeline.obj].steps);
      for(const [output,op] of Object.entries({plan:'check',execution:'simulate',measurements:'synthesize',estimate:'infer'})){
        const matches=steps.filter(([,step])=>step.operation===op);
        assert.equal(matches.length,1);
        assert.deepEqual(config.results[prefix+output],{job_id:id,step:matches[0][0],revision,variant:null});
      }
    }
    const accepted=await script.json(), body=job.request().postDataJSON();
    assert.equal(body.version,accepted.workspace_version);
    assert.equal(body.script_request,accepted.script_request);
    info.job_id=(await job.json()).job_id;
    const report=page.getByRole('region',{name:'Сравнение экранов'});
    await expect(report).toContainText('Центр давления, м',{timeout:24000});
    if(!process.env.APS_REFERENCE_JOB){
      const row=report.getByRole('row').filter({hasText:'Положение секции, м'});
      await expect(row.getByRole('cell')).toHaveText(['-1.025, 2, 0','-1.025, 4, 0']);
    }
    await report.evaluate(node=>node.scrollIntoView({block:'start'}));
    await capture('comparison');
  }
  if(phase==='all'||phase==='calendar'||phase==='plots'||phase==='hover'){
    if(await objects.getAttribute('aria-selected')==='true')await objects.click();
    const job=base+'/jobs/'+record.job;const state=await get(job);
    assert.equal(state.status,'COMPLETE',String(state.error?.message??state.error??state.status));
    const result=(await get(job+'/result')).result.data;
    assert.deepEqual(Object.keys(result.steps).sort(),Object.keys(scene.steps).sort());
    for(const [name,step] of Object.entries(result.steps))assert.equal(step.status,'COMPLETE',name+' '+(step.error??step.status));
    info.completedSteps=Object.keys(result.steps).length;
    await btn(page,'Расписание').click();
    const panel=page.getByRole('region',{name:'Расписание',exact:true});
    await expect(panel.getByRole('heading',{name:'Расписание',exact:true})).toBeVisible();
    await panel.getByRole('combobox',{name:/Задание ветви/}).selectOption(record.job);
    const selector=panel.getByLabel('Этап расчёта'),wanted=record.stepNames.check??record.stepNames.schedule;
    const {outputs}=await get(job+'/calendar/outputs');
    const output=outputs.find(row=>row.step===wanted && row.available!==false)??outputs.find(row=>row.available!==false);
    assert.ok(output,'У выбранного задания нет опубликованного расписания');
    const selection=output.variant===undefined?output.step??'':JSON.stringify([output.step,output.variant]);
    if(outputs.length>1 || output.variant!==undefined)await selector.selectOption(selection);
    await btn(panel,'Открыть результат').click();
    await expect(page.getByTestId('job-result').locator('tbody tr')).toHaveCount(info.completedSteps);
    await expect(btn(page,'Сравнить экраны')).toHaveCount(snapshot==='S08'?1:0);
    await btn(page,'Скрыть панель: Выполнение').click();
    await expect(panel.getByRole('combobox',{name:/Задание ветви/})).toHaveValue(record.job);
    if(outputs.length>1 || output.variant!==undefined)await expect(selector).toHaveValue(selection);
    if(snapshot==='S02'){
      await expect(selector.locator('option[value="'+record.stepNames.schedule+'"]')).toHaveText('После планирования');
      await expect(selector.locator('option[value="'+record.stepNames.check+'"]')).toHaveText('После проверки');
      await expect(selector).toHaveValue(record.stepNames.check);
    }
    const fig=panel.locator('.aps-calendar-figure');
    await expect(fig.locator('.barlayer').first()).toBeVisible({timeout:18000});
    if(phase==='hover'){
      assert.equal(snapshot,'S05');
      const {width}=viewport;
      await expect.poll(()=>fig.evaluate(el=>el._fullLayout.width)).toBeLessThan(width);
      await expect.poll(()=>fig.evaluate(el=>el._fullLayout.width)).toBeGreaterThan(width-200);
      await fig.evaluate(el=>el.scrollIntoView({block:'center',behavior:'instant'}));
      const point=await fig.evaluate(el=>{
        const bars=el.data.find(trace=>trace.name==='Действия');
        const i=bars.meta.findIndex(row=>row.actor==='ground-a' && row.mode==='track' && row.start_s===7);
        if(i<0)throw Error('Нет ведения ground-a в 7 с');
        const {xaxis:x,yaxis:y}=el._fullLayout;
        return {x:x._offset+x.l2p(7.5),y:y._offset+y.l2p(bars.y[i])};
      });
      await fig.hover({position:point});
      const hover=fig.locator('.hoverlayer .hovertext').first();
      await expect(hover).toBeVisible();
      const text=await hover.evaluate(el=>[...el.querySelectorAll('text.nums tspan.line')].map(n=>n.textContent).join(' ')||el.textContent);
      const box=await hover.boundingBox(), area=await fig.boundingBox();
      info.hover={width,text,box,area};
      assert.match(text,/Ведение антенной/);
      assert.match(text,/Сеанс \d+, задание ground-scan, источник Цель наземного скана, Действие подтверждено L3, [0-9:]+, 1 с/);
      assert.ok(box.x>=area.x-1 && box.x+box.width<=area.x+area.width+1,'Подсказка выходит за границы расписания');
      await fig.click({position:point});
      await expect(panel.getByRole('status',{name:'Выбранная операция'})).toContainText(/Ведение антенной.*7–8 с/);
      return;
    }
    const legend=await panel.locator('.calendar-key .action-kind').evaluateAll(items=>items.map(item=>{
      const {x,top,bottom}=item.getBoundingClientRect();return {x,top,bottom};
    }));
    assert.ok(legend.length && legend.slice(1).every((item,i)=>Math.abs(item.x-legend[0].x)<2 && item.top>=legend[i].bottom-1));
    const query={...(output.step===null?{}:{step:output.step}),...(output.variant===undefined?{}:{variant:output.variant})};
    const published=await get(job+'/calendar',query);
    if(snapshot==='S05'){
      const selected=await panel.getByRole('combobox',{name:/Задание ветви/}).locator('option:checked').innerText();
      const origin=await panel.locator('.slot-origin').innerText();
      const labels=await panel.locator('.calendar-key .action-kind').allTextContents();
      const plotText=await fig.evaluate(el=>{
        const bars=el.data.find(trace=>trace.name==='Действия');
        return [...bars.text,...bars.hovertext.map(text=>text.replaceAll('<br>',' ')),...el.layout.annotations.map(note=>note.text),
          ...Array.from(el.querySelectorAll('.shapelayer title'),title=>title.textContent)];
      });
      assert.equal(published.status,'FEASIBLE');
      assert.equal(published.solver_origin.engine,'system_gds');
      const status=await panel.locator('.calendar-summary > p:first-child > strong').innerText();
      const displayed=published.actions.reduce((text,a)=>a.request_id
        ?text.replaceAll('задание '+a.request_id+',',''):text,[selected,status,origin,...labels,...plotText].join('\n'));
      assert.doesNotMatch(displayed,/\b(?:workflow|system_gds|FEASIBLE|lock|slew|dump|scan|stop|asc-gds)\b/);
      if(record.graph==='workflow')assert.match(selected,/^Расчёт \(/);
      assert.equal(status,'План допустим');
      assert.match(origin,/GDS для системы/);
      for(const name of ['Удержание ориентации КА','Ведение антенной','Поворот']){
        assert.ok(labels.includes(name) && plotText.some(text=>text?.includes(', '+name+', ')),name);
      }
    }
    const plot=job+'/calendar/series', catalog=await get(plot,query);
    const intervals=await fig.evaluate(el=>el.data.filter(v=>v.type==='bar').flatMap(v=>v.x.map((duration,i)=>[Number(v.base?.[i]),Number(duration)])).filter(([a,b])=>Number.isFinite(a)&&b>0));
    assert.ok(intervals.length,'Требуются опубликованные интервалы наблюдений');info.intervalCount=intervals.length;
    const expected=published.actions.flatMap(r=>[[r.start_s,r.duration_s],...(r.activities??[]).map(a=>[a.start_s??r.start_s,a.duration_s??r.duration_s])]);
    assert.ok(expected.some(([a,b])=>intervals.some(([x,y])=>Math.abs(a-x)<1e-5 && Math.abs(b-y)<1e-5)),'Интервал должен относиться к выбранному расчёту');
    if(phase!=='plots')await capture('schedule');
    if(snapshot==='S05' && phase==='calendar'){
      const edit=panel.getByText('Правка и проверка',{exact:true});
      const details=panel.getByText('Как рассчитано расписание (L2)',{exact:true});
      await edit.click();
      await details.click();
      const diagnostic=await details.locator('..').innerText();
      assert.doesNotMatch(diagnostic,/\b(?:system_gds|physical_check_budget|gds_finished|gds_finished_without_feasible|empty_required_domain|block_placement_rejected)\b/);
      if(published.diagnostics.stop_reason==='physical_check_budget')
        assert.match(diagnostic,/Исчерпан бюджет физических проверок/);
      await details.click();
      await edit.click();
    }
    if(snapshot==='S02' && phase==='calendar'){
      const hold=published.actions.find(a=>a.kind==='attitude_hold');
      const request=published.actions.find(a=>!a.locked);
      assert.ok(hold?.locked && request,'Удержание доступно только для просмотра');
      await panel.getByText('Правка и проверка',{exact:true}).click();
      const action=panel.getByRole('combobox',{name:/^Действие/});
      const start=panel.getByLabel('Начало, с',{exact:true});
      await expect(action).toHaveValue(request.id);
      await expect(panel.getByRole('region',{name:'Выбор времени'})).toContainText('До проверки L3');
      await action.selectOption(hold.id);
      await expect(action).toHaveValue(hold.id);
      await expect(start).toBeDisabled();
      await expect(panel.locator('.start-comparison')).toHaveCount(0);
      await action.selectOption(request.id);
      await expect(start).toBeEnabled();
      await panel.getByText('Правка и проверка',{exact:true}).click();
    }
    const chosen=[],sources=new Set(),fieldValues=[],groupCounts=[];
    const observables={
      S01:[/visibility|group_delay/,/coord_[uv]|baseline_length/],
      S02:[/channel_flux_jy/,/\["exposure_s"\]/],
      S03:[/group_delay|delay_s/,/clock|baseline_length/],
      S04:[/\["signal"\]|flux|irradiance/,/sent_bytes|delivered_bytes/],
      S05:[/sent_bytes|delivered_bytes/,/flux|irradiance/],
      S06:[/group_delay|delay_s/,/baseline_length|clock/],
      S07:[/group_delay|delay_s/,/baseline_length|clock/],
      S08:[/center_of_pressure_y/,/channel_flux_jy/],
      S09:[/visibility|group_delay/,/sent_bytes|baseline_length/],
    };
    const physical=catalog.fields.filter(f=>!f.id.includes('constraint') && f.unit);
    const groups=observables[snapshot].map(pattern=>physical.filter(f=>pattern.test(f.id)));
    const preferred=[...groups.flatMap(fields=>fields.slice(0,1)),...groups.flat()];
    const measured=physical.filter(f=>/измерен/i.test(f.source));
    for(const f of new Set([...preferred,...measured,...physical,...catalog.fields])){
      if(chosen.length===2)break;
      if(chosen.some(x=>x.id===f.id || x.label===f.label) || sources.has(f.source+' '+f.unit))continue;
      const channels=[];
      let offset=0;
      do {
        const data=await get(plot,{...query,field:f.id,line_context:true,group_offset:offset});
        channels.push(...data.groups);offset=data.next_offset;
      }while(offset!=null);
      const samples=channels.flatMap(row=>row.points??[]).filter(pair=>Array.isArray(pair)&&pair.every(Number.isFinite));
      if(!samples.length)continue;
      groupCounts.push(channels.length);fieldValues.push(samples);chosen.push(f);sources.add(f.source+' '+f.unit);
    }
    assert.equal(chosen.length,2,'Нужны два независимых числовых ряда расчёта');
    const picker=await openSelection(panel),labels=[];
    for(const field of chosen){
      await markField(picker,field.id);
      const visible=await picker.locator('input[type=checkbox]').evaluateAll((boxes,id)=>boxes.find(b=>b.value===id)?.getAttribute('aria-label'),field.id);
      assert.ok(visible);
      if(snapshot==='S02' && field.id.endsWith('/["exposure_s"]'))assert.match(visible,/^Экспозиция \(s\)/);
      if(snapshot==='S04' && field.id.endsWith('/["signal"]'))assert.match(visible,/^Измеренный сигнал/);
      labels.push(field.unit?visible.split(' ('+field.unit+')')[0]:visible.split(', '+field.source)[0]);
    }
    await checkPickerWidth(picker);
    await applySelection(picker);
    await expect(panel.getByRole('button',{name:/^Ещё каналы/})).toHaveCount(0);
    await expect.poll(()=>fig.evaluate(el=>new Set(el.data.filter(t=>t.mode==='lines+markers'&&t.y.some(Number.isFinite)).map(t=>t.yaxis)).size),{timeout:18000}).toBe(chosen.length);
    await expect.poll(()=>fig.evaluate((el,count)=>Array.from({length:count},(_,i)=>
      el.data.filter(trace=>trace.mode==='lines+markers'&&trace.yaxis==='y'+(i+2)).length),chosen.length),{timeout:18000}).toEqual(groupCounts);
    if(groupCounts.some(n=>n>1))await expect(panel.locator('.calendar-key button').first()).toBeVisible();
    const headings=await fig.evaluate(el=>(el.layout.annotations??[]).map(a=>a.text.replace(/<br\s*\/?>/gi,' ')));
    for(const label of labels)assert.ok(headings.some(heading=>heading.includes(label)),label);
    const drawn=await fig.evaluate(el=>el.data.filter(t=>t.mode==='lines+markers').flatMap(t=>t.y.filter(Number.isFinite)));
    for(const samples of fieldValues)assert.ok(samples.some(([time,value])=>drawn.includes(value)));
    info.fields=chosen.map((f,i)=>({label:f.label,unit:f.unit,channels:groupCounts[i],samples:fieldValues[i].length}));
    const clockAxis=fig.locator('text.annotation-text').filter({hasText:'Время от эпохи, с'});
    await clockAxis.evaluate(node=>node.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'}));
    const markers=await Promise.all(labels.map((label,i)=>fig.evaluate(async(el,{label,i})=>{
      const title=[...el.querySelectorAll('text.annotation-text')].find(node=>node.textContent.includes(label));
      const point=el.querySelector('.subplot.x'+(i+2)+'y'+(i+2)+' .scatterlayer path.point');
      async function visible(node){
        if(!node)return false;
        return new Promise(resolve=>{const observer=new IntersectionObserver(([entry])=>{
          observer.disconnect();resolve(entry.intersectionRatio>.95);});observer.observe(node);});
      }
      return {title:await visible(title),sample:await visible(point)};
    },{label,i})));
    assert.ok(markers.every(row=>row.title&&row.sample),JSON.stringify({labels,markers}));
    await checkAxisLabels(fig);
    await capture('plots');
  }
}
try{
  await inspect();
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify(info));
}finally{await browser.close();}
