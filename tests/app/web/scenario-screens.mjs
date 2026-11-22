import {mkdir,readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {openSelection,markField,applySelection} from './calendar-selection.mjs';

const [url, fixture, view] = process.argv.slice(2);
const {scenario,project_id,branch,world,graph,nodes,job_id,fields,step='check'} = JSON.parse(await readFile(fixture,'utf8'));
if (!/^S0[1-9]$/.test(scenario) || !['world','schedule','edit','network','edited-world'].includes(view)) throw Error('Expected scenario and view');
const directory = path.resolve('build/screenshots');
await mkdir(directory,{recursive:true});
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1600,height:1060}});
page.setDefaultTimeout(15000);
const errors=[];
page.on('pageerror',e=>errors.push(e.message));
const button=(root,name)=>root.getByRole('button',{name,exact:true});
async function capture(name){
  if(errors.length)throw Error(errors.join('\n'));
  await page.screenshot({path:path.join(directory,scenario+'-'+name+'.png'),animations:'disabled'});
}
try{
  await page.goto(url+'/workbench/');
  await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
  await button(page,'Войти').click();
  await page.getByLabel('Найти проект').fill(project_id);
  await page.getByLabel('Рабочая ветвь').fill(branch);
  await button(page.locator('[data-project-id="'+project_id+'"]'),'Открыть рабочую ветвь').click();
  if(view==='world'||view==='edit'||view==='edited-world'){
    const objects=page.getByRole('tab',{name:'Объекты',exact:true});
    if(view==='world'){
      await button(page,'Вычисления').click();
      if(await objects.getAttribute('aria-selected')!=='true')await objects.click();
      await button(page.locator('.object-list'),graph+' PipelineDefinition').click();
      await expect(page.getByLabel('Имя версии графа')).toHaveValue(graph);
      if(await objects.getAttribute('aria-selected')==='true')await objects.click();
    }
    await button(page,'Мир и модели').click();
    await objects.click();
    await page.getByLabel('Сохранённый состав').selectOption(view==='edited-world'?'screen-edited':world);
    await expect(page.locator('.world-canvas .react-flow__node[data-id="world"]')).toBeVisible();
    await objects.click();
    const settings=page.getByRole('tab',{name:'Настройки',exact:true});
    if(await settings.getAttribute('aria-selected')==='true')await settings.click();
    const canvas=page.locator('.world-canvas');
    await canvas.locator('.react-flow__controls-fitview').click();
    await expect.poll(()=>canvas.locator('.world-node-component').count()).toBeGreaterThan(1);
    if(view==='edited-world'){
      await canvas.locator('.react-flow__node[data-id="model:telescope-edited"]').click();
      const surface=page.getByRole('region',{name:'Геометрия SOAP',exact:true});
      await surface.getByRole('combobox').selectOption('polygons/1');
      await expect(surface).toContainText('-1.025, 3.5, 0');
      await capture('surface-edited');
    }else if(view==='edit' && scenario==='S08'){
      await canvas.locator('.react-flow__node[data-id="model:telescope-trial"]').click();
      const controls=page.getByRole('region',{name:'Параметры генератора'});
      await button(controls,'Параметры генератора').click();
      await expect(controls.getByLabel('Координата Y правой секции')).toHaveValue('4');
      await controls.getByLabel('Координата Y правой секции').fill('3.5');
      await controls.getByLabel('Имя версии аппарата').fill('telescope-edited');
      await controls.getByLabel('Имя версии мира').fill('screen-edited');
      const response=page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/parameters'));
      await button(controls,'Сохранить параметры в код').click();
      const saved=await response;
      if(!saved.ok())throw Error(await saved.text());
      const change=await saved.json(),ws=new URL(saved.url()).pathname.slice(0,-'/parameters'.length);
      const source=await (await page.request.get(url+ws+'/file?path=main.py')).json();
      if(!source.text.includes('center_y_m = 3.5') || !source.text.includes('screen-edited'))
        throw Error('Physical parameter and binding missing from source');
      await writeFile(path.join(path.dirname(fixture),'edit.json'),JSON.stringify({workspace:ws.split('/').at(-1),version:change.version}));
    }else if(view==='edit'){
      let edited;
      if(scenario==='S07'){
        await button(page,'Вычисления').click();
        if(await objects.getAttribute('aria-selected')!=='true')await objects.click();
        await button(page.locator('.object-list'),graph+' PipelineDefinition').click();
        if(await objects.getAttribute('aria-selected')==='true')await objects.click();
        const flow=page.locator('.canvas[aria-label="Схема вычислений"]');
        await flow.locator('.react-flow__node[data-id="measure"]').click();
        await page.getByText('Все поля шага (JSON)',{exact:true}).click();
        const field=page.locator('#step-json'), step=JSON.parse(await field.inputValue());
        (step.attributes ?? step).seed=43;
        await field.fill(JSON.stringify(step,null,2));
        await button(page,'Применить поля').click();
      }else{
      const component=canvas.locator('.react-flow__node[data-id^="component:"]').first();
      await component.click();
      const title=page.locator('input[id^="world_part_components_"][id$="_title"]');
      edited=(await title.inputValue())+' · новая версия';
      await title.fill(edited);
      await page.getByRole('button',{name:'Сохранить мир',exact:true}).first().click();
      await expect(page.getByText(/Новая версия мира привязана/)).toBeVisible();
      await button(page,'Вычисления').click();
      }
      const saved=page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/configure'));
      await button(page,'Сохранить граф').click();
      const reply=await (await saved).json();
      if(!reply.revision)throw Error(JSON.stringify(reply));
      const name=await page.getByLabel('Имя версии графа').inputValue();
      const endpoint='/api/v1/projects/'+project_id+'/branches/'+branch+'/workflow?'+new URLSearchParams({
        revision:reply.revision,object_name:name});
      const published=await (await page.request.get(url+endpoint)).json();
      if(scenario==='S07'){
        if(!/planner\.synthesize\(execution,\s*seed\s*=\s*43\)/.test(published.source_text)||published.bindings.world!==world)
          throw Error('Edited seed or bound world lost from the published program');
      }else{
        if(published.bindings?.world===world || !published.source_text?.includes(edited) ||
          !published.source_text.includes(published.bindings.world) || !published.source_map?.bind)throw Error('World edit missing from published source: '+JSON.stringify(reply));
      }
      console.log('Board → published Python',name,published.bindings.world);
      if(['S06','S07'].includes(scenario)){
        await page.getByRole('tab',{name:'Запуск',exact:true}).click();
        const settings=page.locator('.run-settings');
        await expect(settings).toContainText('trainer');
        await settings.getByLabel('Число CPU',{exact:true}).fill('1');
        await settings.getByLabel('Память, MiB',{exact:true}).fill('580');
        await settings.getByLabel('Время задания, с',{exact:true}).fill('450');
        await settings.getByLabel('Процессорное время, с',{exact:true}).fill('445');
        const queued=page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/jobs'));
        await button(page,'Запустить').click();
        const response=await queued;
        if(!response.ok())throw Error(await response.text());
        const receipt=await response.json(), body=response.request().postDataJSON();
        if(body.operation!=='run_training_pipeline'||body.revision!==reply.revision)throw Error('Trainer revision missing');
        await writeFile(path.join(path.dirname(fixture),'board-job.json'),JSON.stringify(receipt));
      }
    }else{
    if(scenario==='S01'){
      for(const id of ['component:space-GP3','calculation:bind','calculation:program'])
        await expect(canvas.locator('.react-flow__node[data-id="'+id+'"]')).toBeVisible();
      await expect(canvas.locator('.world-node-component').filter({hasText:'Приёмник GP3 · HART15M'})).toBeVisible();
      await expect(canvas.locator('.world-edge-mount')).toHaveCount(2);
      await expect(canvas.locator('.react-flow__node[data-id="ground-drive:svlbi-demo"]')).toBeVisible();
      const receiver=canvas.locator('.react-flow__node[data-id="component:space-GP3"]');
      const carrier=canvas.locator('.react-flow__node[data-id="component:spacecraft"]');
      if((await receiver.boundingBox()).y <= (await carrier.boundingBox()).y)throw Error('Mount layout');
    }
    if(scenario==='S05'){
      for(const id of ['component:receiver','component:second-receiver','component:feed-ground-a','calculation:bind','calculation:delivery'])
        await expect(canvas.locator('.react-flow__node[data-id="'+id+'"]')).toBeVisible();
      await expect(canvas.locator('.world-edge-mount')).toHaveCount(7);
      const components=await canvas.locator('.react-flow__node[data-id^="component:"]').evaluateAll(nodes=>Object.fromEntries(
        nodes.map(node=>[node.dataset.id.slice(10),node.getBoundingClientRect().toJSON()])));
      const upper=['body','receiver','radio','second-body','second-receiver','second-radio'];
      if(Math.max(...upper.map(k=>components[k].bottom)) >= Math.min(...['ground-a','ground-b','ground-c'].map(k=>components[k].top)))
        throw Error('Spacecraft and antennas must be above the ground network');
      for(const id of ['receiver','second-receiver'])
        await expect(canvas.locator('.react-flow__node[data-id="component:'+id+'"]')).toContainText('Экспозиция → Точечный источник GP2');
      for(const craft of ['КА-1','КА-2'])
        await expect(canvas.locator('.world-edge-link').filter({hasText:'Запись '+craft+' → ground-a'})).toHaveCount(1);
    }
    if(scenario==='S04'){
      for(const [id,step] of [['receiver','measure'],['second-receiver','auxiliary']]){
        await expect(canvas.locator('.react-flow__node[data-id="instrument-model:'+id+'"]')).toContainText('solar_observation');
        await expect(canvas.locator('.react-flow__edge[data-id="profile-step:'+step+'"]')).toHaveCount(1);
        await expect(canvas.locator('.react-flow__node[data-id="component:'+id+'"]')).toContainText('Диск Солнца');
      }
      for(const step of ['estimate','auxiliary_events'])
        await expect(canvas.locator('.react-flow__node[data-id="calculation:'+step+'"]')).toContainText('solar_events');
    }
    if(scenario==='S09'){
      const model=canvas.locator('.react-flow__node[data-id="science-profile:'+world+'"]');
      await expect(model).toContainText('Совместные видности');
      await expect(model).toContainText('ARIADNA');
      await expect(canvas.locator('.react-flow__edge[data-id="profile-step:measure"]')).toHaveCount(1);
      await expect(canvas.locator('.react-flow__node[data-id="calculation:estimate"]')).toContainText('array_point_flux');
      for(const feed of ['receiver','second-receiver']){
        const node=canvas.locator('.react-flow__node[data-id="component:'+feed+'"]');
        await expect(node).toContainText('Калибратор потока');
        await expect(node).toContainText('Исследуемый точечный источник');
      }
    }
    if(scenario==='S07'){
      await expect(canvas.locator('.react-flow__node[data-id="calculation:adapt"]')).toContainText('vlbi-decision-transformer');
      await expect(canvas.locator('.react-flow__node[data-id="calculation:proposal"]')).toContainText('L5 propose');
      await expect(canvas.locator('.react-flow__node[data-id="calculation:estimate"]')).toContainText('fisher');
      await expect(canvas.locator('.react-flow__edge[data-id="profile-step:measure"]')).toHaveCount(1);
    }
    if(scenario==='S06'){
      await expect(canvas.locator('.react-flow__node[data-id="calculation:proposal"]')).toContainText('L2 propose');
      await expect(canvas.locator('.react-flow__node[data-id="calculation:train"]')).toContainText('L5 train');
      await expect(canvas.locator('.react-flow__node[data-id="calculation:estimate"]')).toContainText('fisher');
      await expect(canvas.locator('.react-flow__edge[data-id="profile-step:measure"]')).toHaveCount(1);
    }
    if(scenario==='S03'){
      const model=canvas.locator('.react-flow__node[data-id="science-profile:earth-rotation-session"]');
      await expect(model).toContainText('Межстанционные задержки');
      await expect(model).toContainText('ARIADNA');
      await expect(canvas.locator('.react-flow__edge[data-id^="profile-feed:"]')).toHaveCount(3);
      await expect(canvas.locator('.react-flow__edge[data-id="profile-step:measure"]')).toHaveCount(1);
      await expect(canvas.locator('.react-flow__node[data-id="calculation:estimate"]')).toContainText('fisher');
    }
    await capture('world');
    if(scenario==='S08'){
      const model=canvas.locator('.react-flow__node[data-id="model:telescope-trial"]');
      await expect(model).toContainText('Поверхности SOAP · 6');
      await expect(canvas.locator('.react-flow__node[data-id="calculation:search"]')).toContainText('L1');
      await expect(canvas.locator('.react-flow__node[data-id="calculation:execute_reference"]')).toHaveCount(0);
      await model.click();
      const surface=page.getByRole('region',{name:'Геометрия SOAP',exact:true});
      await expect(surface).toBeVisible();
      await surface.getByRole('combobox').selectOption('polygons/1');
      await expect(surface).toContainText('-1.025, 4, 0');
      await expect(surface).toContainText('3.2');
      await surface.scrollIntoViewIfNeeded();
      await capture('surface');
      if(await settings.getAttribute('aria-selected')==='true')await settings.click();
    }
    if(scenario==='S05'){
      await canvas.locator('.react-flow__edge[data-id="connection:downlink"] text').first().click();
      const panel=page.locator('.panel-content').filter({hasText:'Контакты по этой линии'});
      await expect(panel).toContainText('Передающая антенна · КА-1');
      await expect(panel).toContainText('deliver-recording');
      await expect(panel.locator('.contract-form')).toBeVisible();
      await capture('downlink');
      await canvas.locator('.react-flow__node[data-id="component:receiver"]').click();
      const exposures=page.locator('.panel-content').filter({hasText:'Цели экспозиций'});
      await expect(exposures).toContainText('Точечный источник GP2');
      await expect(exposures).toContainText('record-signal');
      await expect(exposures.locator('.contract-form')).toBeVisible();
      await capture('receiver');
      const settings=page.getByRole('tab',{name:'Настройки',exact:true});
      if(await settings.getAttribute('aria-selected')==='true')await settings.click();
    }
    if(scenario==='S03'){
      await canvas.locator('.react-flow__node[data-id="science-profile:earth-rotation-session"]').click();
      const panel=page.locator('.panel-content').filter({has:page.getByRole('heading',{name:'Межстанционные задержки'})});
      await expect(panel).toContainText('Приёмник BADARY');
      await expect(panel).toContainText('Приёмник KALYAZIN');
      await expect(panel).toContainText('Приёмник HART15M');
      await expect(panel).toContainText('fisher');
      await expect(panel).toContainText('UT1');
      await capture('measurement');
      await page.getByRole('tab',{name:'Настройки',exact:true}).click();
    }
    await objects.click();
    await button(page.locator('.object-list'),graph+' PipelineDefinition').click();
    if(await objects.getAttribute('aria-selected')==='true')await objects.click();
    const flow=page.locator('.canvas[aria-label="Схема вычислений"]');
    for(const id of nodes)await expect(flow.locator('.react-flow__node[data-id="'+id+'"]')).toBeVisible();
    await flow.locator('.react-flow__controls-fitview').click();
    await expect.poll(()=>flow.locator('.react-flow__edge').count()).toBeGreaterThanOrEqual(nodes.length-1);
    await capture('workflow');
    }
  }else{
    await button(page,'Календарь').click();
    const dialog=page.getByRole('dialog',{name:'Календарь расписания'});
    await dialog.getByRole('combobox',{name:/Задание ветви/}).selectOption(job_id);
    if(step)await dialog.getByLabel('Выход расписания').selectOption(step);
    if(view==='network'){
      const picker=await openSelection(dialog);
      await markField(picker,'panel:network');
      await applySelection(picker);
      const toggle=dialog.getByRole('button',{name:'Сеть и веса',exact:true});
      if(await toggle.getAttribute('aria-expanded')==='false')await toggle.click();
      await dialog.getByLabel('Цель сети').selectOption('deliver-recording');
      const network=dialog.getByRole('region',{name:'Сеть и веса',exact:true});
      await expect(network.getByRole('table',{name:'Варианты всей программы'})).toBeVisible();
      await expect(network.getByRole('table',{name:'Варианты всей программы'}).getByRole('row').nth(1)).toBeVisible();
      if(errors.length)throw Error(errors.join('\n'));
      await network.screenshot({path:path.join(directory,scenario+'-gds.png'),animations:'disabled'});
    }else{
    const fig=dialog.locator('.aps-calendar-figure');
    await expect(fig.locator('.barlayer').first()).toBeVisible({timeout:18000});
    await expect.poll(()=>fig.evaluate(el=>el.data.some(t=>t.type==='bar'&&t.x.length))).toBe(true);
    if(scenario==='S01'){
      const geometry=await fig.evaluate(el=>{
        const trace=name=>el.data.find(t=>t.name===name);
        const bars=trace('Действия'),windows=trace('Окно цели'),domains=trace('Разрешённые старты GDS');
        return {rows:el.layout.yaxis.ticktext,count:new Set(bars.customdata).size,
          disjoint:windows.y.every(y=>bars.y.every(b=>Math.abs(y-b)>(windows.width+bars.width)/2))
            && domains.y.every(y=>bars.y.every(b=>Math.abs(y-b)>(domains.width+bars.width)/2))};
      });
      if(!geometry.rows.includes('HART15M')||geometry.count<12||!geometry.disjoint)throw Error(JSON.stringify(geometry));
    }
    if(['S01','S02','S03','S05'].includes(scenario)){
      const routes={S01:['Удержание ориентации КА (lock)','Ведение антенной (lock)','Экспозиция','Калибровочная экспозиция','Поворот (slew)','Успокоение антенны'],
        S02:['Удержание ориентации КА (lock)','Разгрузка маховиков (dump)','Поворот (slew)','Стабилизация КА','Опорная экспозиция (OFF)','Экспозиция источника (ON)'],
        S03:['Ведение антенной (lock)','Поворот (slew)','Успокоение антенны','Экспозиция'],
        S05:['Удержание ориентации КА (lock)','Ведение антенной (lock)','Поворот (slew)','Наведение передающей антенны','Сопровождение станции передатчиком','Экспозиция','Передача данных','Приём данных']};
      const rendering=await fig.evaluate(el=>{
        const b=el.data.find(t=>t.name==='Действия');
        return {names:b.hovertext,colors:b.marker.color,rows:b.y.map(y=>el.layout.yaxis.ticktext[y])};
      });
      const colors=new Set();
      for(const label of routes[scenario]){
        const n=rendering.names.findIndex(name=>name.includes(' · '+label+' · '));
        if(n===-1)throw Error('Missing '+scenario+' '+label+': '+JSON.stringify(rendering));
        colors.add(rendering.colors[n]);
        if((label.includes('экспозиция')||label.startsWith('Экспозиция')) && !/риёмник|адиометр/i.test(rendering.rows[n]))
          throw Error('Exposure on the wrong actor: '+rendering.rows[n]);
      }
      if(colors.size!==routes[scenario].length)throw Error('Indistinguishable activity colors');
    }
    if(['S04','S05','S09'].includes(scenario)){
      const lanes=await fig.evaluate(el=>{
        const bars=el.data.find(t=>t.name==='Действия');
        return bars.hovertext.flatMap((text,i)=>{
          if(!text.includes(' · Передача данных · '))return [];
          const begin=bars.base[i], end=begin+bars.x[i];
          const j=bars.hovertext.findIndex((desc,k)=>bars.customdata[k]===bars.customdata[i] &&
            desc.includes(' · Сопровождение станции передатчиком · ') && bars.base[k]<=begin && end<=bars.base[k]+bars.x[k]);
          return [{contact:bars.customdata[i],actor:bars.meta[i].actor,tx:bars.y[i],drive:bars.y[j],label:el.layout.yaxis.ticktext[bars.y[j]],
            txLabel:el.layout.yaxis.ticktext[bars.y[i]],spacing:Math.abs(el._fullLayout.yaxis.l2p(bars.y[i])-el._fullLayout.yaxis.l2p(bars.y[j]))}];
        });
      });
      if(new Set(lanes.map(r=>r.actor)).size!==2 || (scenario==='S05' && lanes.length!==6) ||
          lanes.some(r=>r.drive!==r.tx+1 || r.label!=='↳ Привод' || !r.txLabel.endsWith('Передача (TX)') || r.spacing<24))
        throw Error('Transmission and pointing rows: '+JSON.stringify(lanes));
    }
    if(scenario==='S06'){
      const origin=dialog.locator('.slot-origin');
      await expect(origin).toContainText('Предложение Transformer с ремонтом GDS');
    }
    if(scenario==='S07'){
      await expect(dialog.locator('.slot-origin')).toContainText('vlbi-decision-transformer');
      await expect(dialog.locator('.slot-origin')).toContainText('выполнен ремонт');
    }
    await capture('schedule');
    const picker=await openSelection(dialog);
    for(const field of fields)await markField(picker,field);
    await applySelection(picker);
    await expect.poll(()=>fig.evaluate(el=>new Set(el.data.filter(t=>t.mode==='lines+markers' && t.y.some(Number.isFinite)).map(t=>t.yaxis)).size),{timeout:18000}).toBe(fields.length);
    // Verify the ordinary screen first, then include the bottom plot and legend in the saved image.
    const height=await dialog.evaluate(el=>el.scrollHeight>el.clientHeight+2 ? Math.ceil((el.scrollHeight+60)/.9) : 0);
    if(height){
      await page.setViewportSize({width:1600,height:Math.max(1060,height)});
      await expect.poll(()=>dialog.evaluate(el=>el.scrollHeight-el.clientHeight)).toBeLessThanOrEqual(2);
    }
    await capture('plots');
    if(['S06','S07'].includes(scenario)){
      await dialog.getByText('Сравнение методов · '+(scenario==='S06'?'compare':'comparison'),{exact:true}).click();
      const section=dialog.getByRole('region',{name:'Сравнение методов на контрольных задачах'});
      await expect(section).toContainText(scenario==='S06'?'Критерии сравнения не пройдены':'Допуск неизвестен');
      for(const family of ['west-loop','interleaved','long-slow-drive','long-repeat-session'])
        await expect(section.getByRole('row').filter({hasText:family})).toHaveCount(scenario==='S06'?2:4);
      await expect(section).toContainText(scenario==='S06'?'OUT_OF_DISTRIBUTION':'SEQUENCE_LONGER_THAN_TRAINING');
      if(errors.length)throw Error(errors.join('\n'));
      await section.screenshot({path:path.join(directory,scenario+'-benchmark.png'),animations:'disabled'});
    }
    if(scenario==='S09'){
      const selection=await openSelection(dialog);
      await markField(selection,'panel:baselines');
      await applySelection(selection);
      await dialog.getByRole('button',{name:'Базы РСДБ',exact:true}).click();
      const inspector=dialog.getByRole('region',{name:'Инспектор базы РСДБ'});
      const choices=inspector.getByLabel('База B−A');
      await choices.selectOption(JSON.stringify(['second-spacecraft','transmitting-spacecraft']));
      await expect(inspector).toContainText('record-signal');
      await expect(inspector).toContainText('GP2');
      await expect(inspector).toContainText('Interferometer_Delay_Model');
      if(await choices.locator('option').count()>1){
        await choices.selectOption(JSON.stringify(['HART15M','second-spacecraft']));
        await expect(inspector).toContainText('record-signal');
        await expect(inspector.getByText('HART15M',{exact:true}).first()).toBeVisible();
      }
      if(errors.length)throw Error(errors.join('\n'));
      await inspector.screenshot({path:path.join(directory,scenario+'-baseline.png'),animations:'disabled'});
      await dialog.getByRole('button',{name:'Базы РСДБ',exact:true}).click();
    }
    if(['S04','S05','S09'].includes(scenario)){
      const plots=dialog.getByRole('button',{name:/^Графики \(/});
      if(await plots.getAttribute('aria-expanded')==='true')await plots.click();
      await page.setViewportSize({width:1600,height:1060});
      const contact=await fig.evaluate(el=>{
        const bars=el.data.find(t=>t.name==='Действия'), i=bars.hovertext.findIndex(t=>t.includes(' · Передача данных · '));
        return {id:bars.customdata[i],start:bars.base[i],end:bars.base[i]+bars.x[i]};
      });
      const start=Math.max(0,contact.start-3), end=contact.end+8;
      await dialog.getByText('Период отображения',{exact:true}).click();
      await dialog.getByLabel('От, с',{exact:true}).fill(String(start));
      await dialog.getByLabel('До, с',{exact:true}).fill(String(end));
      await button(dialog,'Показать период').click();
      await dialog.getByText('Период отображения',{exact:true}).click();
      await expect.poll(()=>fig.evaluate(el=>el._fullLayout.xaxis.range)).toEqual([start,end]);
      await expect(dialog.getByText('Загрузка действий выбранного интервала…',{exact:true})).toHaveCount(0);
      await expect.poll(()=>fig.evaluate((el,[left,right])=>{
        const bars=el.data.find(t=>t.name==='Действия');
        return bars.meta.filter(a=>!a.derived).every(a=>a.start_s<right && a.start_s+a.duration_s>left);
      },[start,end])).toBe(true);
      for(const label of ['Передача данных','Сопровождение станции передатчиком']){
        const point=await fig.evaluate((el,{label,contact})=>{
          const bars=el.data.find(t=>t.name==='Действия'), t=(contact.start+contact.end)/2;
          const i=bars.hovertext.findIndex((desc,k)=>bars.customdata[k]===contact.id &&
            desc.includes(' · '+label+' · ') && bars.base[k]<=t && t<bars.base[k]+bars.x[k]);
          if(i<0)throw Error('Missing '+label+' at '+t);
          const x=el._fullLayout.xaxis,y=el._fullLayout.yaxis;
          return {x:x._offset+x.l2p(t),y:y._offset+y.l2p(bars.y[i])};
        },{label,contact});
        await fig.click({position:point});
        await expect(dialog.getByRole('status',{name:'Выбранная операция'})).toContainText(label);
        if(label==='Передача данных'){
          // Two independent single clicks; a double click resets the shared time range.
          await expect(fig.locator('path[data-action-id="'+contact.id+'"]').first()).toBeAttached();
          await page.waitForTimeout(await fig.evaluate(el=>el._context.doubleClickDelay+30));
        }
      }
      await expect.poll(()=>fig.evaluate(el=>el._fullLayout.xaxis.range)).toEqual([start,end]);
      await expect(dialog.getByText('Загрузка действий выбранного интервала…',{exact:true})).toHaveCount(0);
      await dialog.getByRole('heading',{name:'Календарь расписания'}).hover();
      await expect(fig.locator('.hoverlayer .hovertext')).toHaveCount(0);
      await capture('downlink-slots');
      // Revisit the TX rectangle while it is already editable, then drag it in the local draft.
      const shape=fig.locator('.shapelayer path[data-action-id="'+contact.id+'"]').first();
      await shape.click();
      await expect(dialog.getByRole('status',{name:'Выбранная операция'})).toContainText('Передача данных');
      const pin=dialog.getByLabel('Закрепить в новой версии');
      await pin.check();
      await expect.poll(()=>fig.evaluate((el,id)=>{
        const bars=el.data.find(t=>t.name==='Действия');
        const tx=bars.meta.findIndex(p=>p.parent===id && p.mode==='transmit' && p.basis==='draft');
        const drive=bars.meta.findIndex(p=>p.parent===id && p.mode==='mount_track' && p.derived);
        return tx>=0 && drive>=0 && bars.y[drive]>bars.y[tx];
      },contact.id)).toBe(true);
      await pin.uncheck();
      const box=await shape.boundingBox();
      const x=box.x+box.width/2, y=box.y+box.height/2;
      await page.mouse.move(x,y);
      await page.mouse.down();
      await page.mouse.move(x+box.width/2,y,{steps:8});
      await page.mouse.up();
      await expect.poll(()=>fig.evaluate((el,id)=>el.data.find(t=>t.name==='Действия').meta.find(
        a=>a.parent===id && a.mode==='transmit' && a.basis==='draft')?.start_s,contact.id)).toBeGreaterThan(contact.start);
    }
    if(['S01','S02','S03'].includes(scenario)){
      const expected={S01:'Ведение антенной (lock)',S02:'Разгрузка маховиков (dump)',S03:'Поворот (slew)'}[scenario];
      const point=await fig.evaluate((el,label)=>{
        const bars=el.data.find(t=>t.name==='Действия');
        const ids=bars.hovertext.flatMap((t,i)=>t.includes(' · '+label+' · ')?[i]:[]);
        const i=ids.sort((a,b)=>bars.x[b]-bars.x[a])[0];
        const ax=el._fullLayout.xaxis,ay=el._fullLayout.yaxis;
        return {x:ax._offset+ax.l2p(bars.base[i]+bars.x[i]/2),y:ay._offset+ay.l2p(bars.y[i])};
      },expected);
      await fig.click({position:point});
      await expect(dialog.getByRole('status',{name:'Выбранная операция'})).toContainText(expected);
      if(scenario==='S03'){
        await dialog.getByRole('button',{name:/^Графики \(/}).click();
        await dialog.getByText('Период отображения',{exact:true}).click();
        await dialog.getByLabel('От, с',{exact:true}).fill('0');
        await dialog.getByLabel('До, с',{exact:true}).fill('90');
        await button(dialog,'Показать период').click();
        await dialog.getByText('Период отображения',{exact:true}).click();
        await expect.poll(()=>fig.evaluate(el=>el._fullLayout.xaxis.range)).toEqual([0,90]);
        await expect(dialog.getByText('Загрузка действий выбранного интервала…',{exact:true})).toHaveCount(0);
        await expect.poll(()=>fig.evaluate(el=>new Set(el.data.find(t=>t.name==='Действия').customdata).size)).toBeLessThan(8);
        await capture('drive-detail');
      }
    }
    }
  }
}finally{await browser.close();}
