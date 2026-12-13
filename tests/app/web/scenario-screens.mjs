import {mkdir,readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {editPreparedWorld,inspectFailedPreparation} from './edit-prepared-world.mjs';
import {openSelection,markField,applySelection} from './calendar-selection.mjs';
import {findTechnicalLabels} from './menu-labels.mjs';

const [url, fixture, view] = process.argv.slice(2);
const {scenario,project_id,branch,world,graph,nodes,job_id,fields,source,revision,seed,seed_node='measure',surface:panel,generator_edit,generator_error,step='check'} = JSON.parse(await readFile(fixture,'utf8'));
if (!/^S0[1-9]$/.test(scenario) || !['world','schedule','edit','repair-contact','delivery-refusal','network','edited-world','copy-source','edit-seed','inspect-ide','edit-collection','generator-error'].includes(view)) throw Error('Expected scenario and view');
const directory = path.resolve('build/screenshots');
await mkdir(directory,{recursive:true});
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const storageState=process.env.APS_BROWSER_STORAGE;
const page=await browser.newPage({viewport:{width:1600,height:1060}, storageState});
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
  if(!storageState){
    await page.getByLabel('Имя пользователя').fill('route-owner');
    await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
    await button(page,'Войти').click();
  }
  await page.getByLabel('Найти проект').fill(project_id);
  await page.getByLabel('Рабочая ветвь').fill(branch);
  await button(page.locator('[data-project-id="'+project_id+'"]'),'Открыть рабочую ветвь').click();
  const branchEndpoint='/api/v1/projects/'+project_id+'/branches/'+branch;
  async function checkActive(){
    await expect(button(page,'Вычисления')).toBeVisible();
    const state=await (await page.request.get(url+branchEndpoint)).json();
    expect(state.active_workflow).toBe(graph);
  }
  async function externalGenerator(){
    await checkActive();
    const base='/api/v1/projects/'+project_id+'/branches/'+branch;
    const source=await (await page.request.get(url+base+'/workflow?'+new URLSearchParams({object_name:graph}))).json();
    const manifest=source.manifest;
    if(!manifest?.parameters || !Object.values(manifest.sections.program.inputs).some(row=>row.prepared?.generator))
      throw Error('Для этой проверки нужен принятый снимок отдельно установленного генератора');
    const prepared=await (await page.request.get(url+base+'/preparation?'+new URLSearchParams({object_name:world}))).json();
    if(prepared.status!=='prepared_snapshot')throw Error('Выберите снимок, принятый из задания подготовки');
    return manifest;
  }
  const editSeed = view==='edit-seed' || (view==='edit' && scenario==='S07');
  const training = ['S06','S07'].includes(scenario);
  async function checkStages(flow){
    await expect(flow.locator('.react-flow__node')).toHaveCount(7);
    await expect(flow.locator('.react-flow__edge')).toHaveCount(scenario==='S06'?9:8);
    await expect(flow.locator('.react-flow__node[data-id="measure"]')).toHaveCount(0);
    await expect(button(flow,scenario==='S06'?'Подготовка выборки':'Обучение')).toBeVisible();
    await expect(button(flow,'Контрольный сеанс')).toBeVisible();
    expect(await findTechnicalLabels(page)).toEqual([]);
    await capture('training-stages');
  }
  if(view==='generator-error'){
    await externalGenerator();
    await inspectFailedPreparation(page,generator_error,{world});
    if(errors.length)throw Error(errors.join('\n'));
  }else if(view==='edit-collection'){
    await externalGenerator();
    const receipt=await editPreparedWorld(page,generator_edit,{world,branch,project_id});
    if(errors.length)throw Error(errors.join('\n'));
    await writeFile(path.join(path.dirname(fixture),'collection-preparation.json'),JSON.stringify(receipt));
  }else if(view==='copy-source'){
    await button(page,'Документация').click();
    await page.getByLabel('Поиск по справке').fill(path.basename(source));
    await page.locator('.reference-navigation').getByRole('button').filter({hasText:source}).click();
    await expect(page.getByLabel('Путь копии в рабочей области')).toHaveValue('main.py');
    await button(page,'Копировать в IDE').click();
    await expect(page.locator('.reference-toolbar [role=status]')).toContainText('В IDE сохранён файл main.py.');
    if(errors.length)throw Error(errors.join('\n'));
  }else if(view==='inspect-ide'){
    await button(page,'Вычисления').click();
    await checkActive();
    if(training || scenario==='S08')await button(page,'Все шаги').click();
    await page.locator('.canvas .react-flow__node[data-id="'+seed_node+'"]').click();
    await page.getByText('Все поля шага (JSON)',{exact:true}).click();
    const field=page.locator('#step-json');
    const accepted=await field.inputValue(), measurement=JSON.parse(accepted);
    if((measurement.attributes??measurement).seed!==seed)throw Error('IDE step parameters did not reach board');
    const broken=accepted.slice(0,-1);
    await field.fill(broken);
    await button(page,'Применить поля').click();
    await expect(page.getByRole('alert').filter({hasText:/SyntaxError/})).toBeVisible();
    await expect(field).toHaveValue(broken);
    await field.fill(accepted);
    const base='/api/v1/projects/'+project_id;
    const head=await (await page.request.get(url+base+'/branches/'+branch)).json();
    const run=await (await page.request.get(url+base+'/jobs/'+job_id+'/result')).json();
    if(head.revision!==revision || run.revision!==revision || run.result.data.steps[seed_node].status!=='COMPLETE')
      throw Error('Invalid board draft affected the published experiment');
    if(errors.length)throw Error(errors.join('\n'));
  }else if(view==='world'||view==='edit'||view==='repair-contact'||view==='edited-world'||editSeed){
    const objects=page.getByRole('tab',{name:'Объекты',exact:true});
    const timedGoal=view==='repair-contact' ? 'send-receiver-scan-1' : view==='edit' ? ({S05:'deliver-recording',S04:'receiver-scan-1'})[scenario] : null;
    const editCutoff=view==='edit' && scenario==='S09';
    if(view==='world' || timedGoal || editCutoff){
      await checkActive();
      if(await objects.getAttribute('aria-selected')==='true')await objects.click();
    }
    await button(page,'Мир и модели').click();
    await objects.click();
    await page.getByLabel('Сохранённый состав').selectOption(view==='edited-world'?'screen-trial-v2':world);
    await expect(page.locator('.world-canvas .react-flow__node[data-id="world"]')).toBeVisible();
    await objects.click();
    const settings=page.getByRole('tab',{name:'Настройки',exact:true});
    if(await settings.getAttribute('aria-selected')==='true')await settings.click();
    const canvas=page.locator('.world-canvas');
    await canvas.locator('.react-flow__controls-fitview').click();
    await expect.poll(()=>canvas.locator('.world-node-component').count()).toBeGreaterThan(1);
    if(view==='edited-world'){
      await canvas.locator('.react-flow__node[data-id="model:telescope-trial-v2"]').click();
      const surface=page.getByRole('region',{name:'Геометрия SOAP',exact:true});
      await surface.getByRole('combobox').selectOption('polygons/1');
      await expect(surface).toContainText('-1.025, 3.5, 0');
      await capture('surface-edited');
    }else if(view==='edit' && scenario==='S08'){
      const manifest=await externalGenerator();
      await canvas.locator('.react-flow__node[data-id="model:telescope-trial"]').click();
      const controls=page.getByRole('region',{name:'Параметры генератора'});
      await button(controls,'Параметры генератора').click();
      await expect(controls.getByLabel('Координата Y правой секции')).toHaveValue('4');
      await controls.getByLabel('Координата Y правой секции').fill('3.5');
      await expect(controls.locator('input')).toHaveCount(1);
      const response=page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/parameters'));
      await button(controls,'Сохранить параметры в код').click();
      const saved=await response;
      if(!saved.ok())throw Error(await saved.text());
      const change=await saved.json(),ws=new URL(saved.url()).pathname.slice(0,-'/parameters'.length);
      const parameter=Object.values(manifest.parameters).find(value=>value.title==='Координата Y правой секции');
      if(!parameter)throw Error('Проверяемая геометрия не объявлена во внешнем генераторе');
      const source=await (await page.request.get(url+ws+'/file?'+new URLSearchParams({path:parameter.symbol.split(':')[0]}))).json();
      if(!source.text.includes('center_y_m = 3.5') || !source.text.includes('screen-trial-v2'))
        throw Error('Physical parameter and binding missing from source');
      await writeFile(path.join(path.dirname(fixture),'edit.json'),JSON.stringify({workspace:ws.split('/').at(-1),version:change.version}));
    }else if(view==='edit'||timedGoal||editSeed){
      let edited, previousDuration, editedDuration, editedCutoff;
      if(editSeed){
        await button(page,'Вычисления').click();
        await checkActive();
        if(await objects.getAttribute('aria-selected')==='true')await objects.click();
        const flow=page.locator('.canvas[aria-label="Схема вычислений"]');
        if(training){
          await checkStages(flow);
          await button(flow,'Обучение').click();
          if(scenario==='S07')await flow.getByLabel('Шаг этапа').selectOption('adapt');
          await page.getByText('Настройки обучения',{exact:true}).click();
          const count=page.getByLabel(scenario==='S06'?'Предел шагов обучения':'Число обновлений',{exact:true});
          const initial=scenario==='S06'?48:16;
          await expect(count).toHaveValue(String(initial));
          await count.fill(String(initial+1));
          const current=async()=>JSON.parse(await page.locator('#step-json').inputValue()).attributes;
          await expect.poll(async()=>scenario==='S06'?(await current()).configuration.max_training_steps:(await current()).parameters.updates).toBe(initial+1);
          await count.fill(String(initial));
          await button(flow,'К этапам').click();
          await button(flow,'Контрольный сеанс').click();
          await expect(page.getByRole('region',{name:'Входы обучения'})).toBeVisible();
          await flow.getByLabel('Шаг этапа').selectOption('measure');
          await expect(flow.locator('.react-flow__node[data-id="measure"]')).toBeVisible();
          await capture('training-steps');
        }else{
          if(scenario==='S08')await button(flow,'Все шаги').click();
          await flow.locator('.react-flow__node[data-id="measure"]').click();
        }
        await page.locator('#operation_synthesize_seed').fill('43');
      }else if(editCutoff){
        await canvas.locator('.react-flow__node[data-id="science-profile:'+world+'"]').click();
        await button(page,'Настройки совместной модели').click();
        const cutoff=page.locator('[id$="_joint_science_config_as_of_s"]').filter({visible:true});
        const base=url+'/api/v1/projects/'+project_id+'/jobs/'+job_id+'/calendar';
        const series=await page.request.get(base+'/series',{params:{step:'check'}});
        expect(series.ok()).toBe(true);
        const [dataset]=(await series.json()).baseline_datasets;
        const participants=['second-spacecraft','transmitting-spacecraft'];
        const result=await page.request.get(base+'/baselines',{params:{step:'check',dataset,a:participants[0],b:participants[1]}});
        expect(result.ok()).toBe(true);
        const baseline=await result.json();
        await expect(cutoff).toHaveValue(String(baseline.as_of_s));
        const latest=baseline.records.toSorted((a,b)=>b.available_at_s-a.available_at_s)[0];
        const times=participants.map(name=>latest.receipts[name].received_at_s).sort((a,b)=>a-b);
        expect(times.every(Number.isFinite)).toBe(true);
        expect(times[1]).toBeGreaterThan(times[0]);
        editedCutoff=(times[0]+times[1])/2;
        await cutoff.fill(String(editedCutoff));
        await button(page,'Сохранить мир').first().click();
        await expect(page.getByText(/Мир подключён к черновику/)).toBeVisible();
        await button(page,'Вычисления').click();
        edited='as_of_s';
      }else if(timedGoal){
        await button(canvas,'Программа действий').click();
        const goals=page.getByRole('dialog',{name:'Программа действий'});
        await goals.getByRole('button',{name:'Открыть цель '+timedGoal,exact:true}).click();
        const duration=goals.locator('input[id$="_duration_s"]');
        const head=await page.request.get(url+'/api/v1/projects/'+project_id+'/branches/'+branch);
        expect(head.ok()).toBe(true);
        const data=(await head.json()).project.items[world].data;
        previousDuration=[...data.observations,...data.transfers].find(item=>item.id===timedGoal).duration_s;
        editedDuration=previousDuration+1;
        await expect(duration).toHaveValue(String(previousDuration));
        await duration.fill(String(editedDuration));
        await goals.getByRole('button',{name:'Закрыть таблицу целей'}).click();
        await button(page,'Сохранить мир').first().click();
        await expect(page.getByText(/Мир подключён к черновику/)).toBeVisible();
        await button(page,'Вычисления').click();
        edited=timedGoal;
      }else{
      const component=canvas.locator('.react-flow__node[data-id^="component:"]').first();
      await component.click();
      const title=page.locator('input[id^="world_part_components_"][id$="_title"]');
      edited=(await title.inputValue())+', новая версия';
      await title.fill(edited);
      await page.getByRole('button',{name:'Сохранить мир',exact:true}).first().click();
      await expect(page.getByText(/Мир подключён к черновику/)).toBeVisible();
      await button(page,'Вычисления').click();
      }
      const saved=page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/configure'));
      await button(page,'Сохранить вычисления').click();
      const response=await saved;
      const reply=await response.json();
      if(!reply.revision)throw Error(JSON.stringify(reply));
      if(editSeed){
        const submitted=response.request().postDataJSON().entity.steps.measure;
        if((submitted.attributes?.seed ?? submitted.seed)!==43)
          throw Error('Board submitted the wrong measurement parameters: '+JSON.stringify(submitted));
      }
      const name=response.request().postDataJSON().entity.name;
      expect(name).toBe(graph);
      const endpoint='/api/v1/projects/'+project_id+'/branches/'+branch+'/workflow?'+new URLSearchParams({
        revision:reply.revision,object_name:name});
      const published=await (await page.request.get(url+endpoint)).json();
      if(editSeed){
        if(!/planner\.synthesize\(execution,\s*seed\s*=\s*43\)/.test(published.source_text)||published.bindings.world!==world)
          throw Error('Edited seed or bound world lost from the published program: '+JSON.stringify({measure:published.entity.steps.measure,bindings:published.bindings,lines:published.source_text.split('\n').filter(line=>line.includes('planner.synthesize('))}));
      }else{
        if(published.bindings?.world===world || !published.source_text?.includes(published.bindings.world) || !published.source_map?.bind)
          throw Error('World edit missing from published source: '+JSON.stringify(reply));
        if(timedGoal){
          const head=await (await page.request.get(url+'/api/v1/projects/'+project_id+'/branches/'+branch)).json();
          const data=head.project.items[published.bindings.world].data;
          const action=[...data.observations,...data.transfers].find(row=>row.id===timedGoal);
          if(head.revision!==reply.revision || action?.duration_s!==editedDuration)throw Error('Accepted physical duration differs');
        }else if(!published.source_text.includes(edited))throw Error('Edited value missing from published source');
      }
      console.log('Board to published Python',name,published.bindings.world);
      const trainer=['S06','S07'].includes(scenario);
      if(trainer||editSeed||timedGoal||editCutoff){
        await page.getByRole('tab',{name:'Запуск',exact:true}).click();
        const settings=page.locator('.run-settings');
        await expect(settings).toContainText(trainer?'trainer':'worker');
        await settings.getByLabel('Число CPU',{exact:true}).fill('1');
        await settings.getByLabel('Память, MiB',{exact:true}).fill('580');
        await settings.getByLabel('Время задания, с',{exact:true}).fill(trainer?'450':'120');
        await settings.getByLabel('Процессорное время, с',{exact:true}).fill(trainer?'445':'115');
        const queued=page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/jobs'));
        await button(page,'Запустить').click();
        const response=await queued;
        if(!response.ok())throw Error(await response.text());
        const receipt=await response.json(), body=response.request().postDataJSON();
        if(body.operation!==(trainer?'run_training_pipeline':'run_pipeline')||body.revision!==reply.revision)throw Error('Submitted graph or revision differs');
        await writeFile(path.join(path.dirname(fixture),'board-job.json'),JSON.stringify({...receipt,graph:name,
          ...(editSeed?{measurement_seed:43}:{}),
          ...(timedGoal?{timed_goal:timedGoal,duration_s:editedDuration,previous_duration_s:previousDuration,seed_node:scenario==='S05'?'execute':'measure',seed_before:42}:{}),
          ...(editCutoff?{as_of_s:editedCutoff,seed_before:42}:{})}));
      }
    }else{
    if(scenario==='S01'){
      for(const id of ['component:space-GP3','calculation:bind','calculation:program'])
        await expect(canvas.locator('.react-flow__node[data-id="'+id+'"]')).toBeVisible();
      await expect(canvas.locator('.world-node-component').filter({hasText:'Приёмник GP3, HART15M'})).toBeVisible();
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
        await expect(canvas.locator('.react-flow__node[data-id="component:'+id+'"]')).toContainText('Экспозиция для Точечный источник GP2');
      for(const craft of ['КА-1','КА-2'])
        await expect(canvas.locator('.world-edge-link').filter({hasText:'Запись '+craft+' для ground-a'})).toHaveCount(1);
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
      const model=canvas.locator('.react-flow__node[data-id="model:'+(panel?.model ?? 'telescope-trial')+'"]');
      await expect(model).toContainText('Поверхности SOAP, 6');
      await expect(canvas.locator('.react-flow__node[data-id="calculation:search"]')).toContainText('L1');
      await expect(canvas.locator('.react-flow__node[data-id="calculation:execute_reference"]')).toHaveCount(0);
      await model.click();
      const surface=page.getByRole('region',{name:'Геометрия SOAP',exact:true});
      await expect(surface).toBeVisible();
      await surface.getByRole('combobox').selectOption('polygons/1');
      await expect(surface).toContainText((panel?.position ?? [-1.025,4,0]).join(', '));
      await expect(surface).toContainText((panel?.normal ?? [-1,0,0]).join(', '));
      await expect(surface).toContainText(String(panel?.area ?? 3.2));
      await surface.scrollIntoViewIfNeeded();
      await capture('surface');
      if(await settings.getAttribute('aria-selected')==='true')await settings.click();
    }
    if(scenario==='S05'){
      await canvas.locator('.react-flow__edge[data-id="connection:downlink"] text').first().click();
      const panel=page.locator('.panel-content').filter({hasText:'Контакты по этой линии'});
      await expect(panel).toContainText('Передающая антенна, КА-1');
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
    await button(page,'Вычисления').click();
    await checkActive();
    if(await objects.getAttribute('aria-selected')==='true')await objects.click();
    const flow=page.locator('.canvas[aria-label="Схема вычислений"]');
    if(training){
      const current=async()=>await (await page.request.get(url+branchEndpoint+'/workflow?'+new URLSearchParams({object_name:graph}))).json();
      const before=await current();
      await checkStages(flow);
      await button(flow,scenario==='S06'?'Подготовка выборки':'Обучение').click();
      const step=flow.getByLabel('Шаг этапа');
      await expect(step.locator('option')).toHaveCount(scenario==='S06'?7:3);
      if(scenario==='S07')await expect(step.locator('option')).toHaveText([/Исходная сеть/,/Обучение с нуля/,/Адаптация/]);
      await step.selectOption(scenario==='S06'?'dataset':'adapt');
      if(scenario==='S07'){
        const inputs=page.getByRole('region',{name:'Входы обучения'});
        await expect(inputs).not.toContainText('отсутствует в каталоге');
        await expect(inputs).toContainText('зарегистрирован');
      }
      await button(flow,'К этапам').click();
      await expect(page.locator('#edge-inspector')).toBeHidden();
      await checkStages(flow);
      await button(page,'IDE').click();
      await page.getByText('Принятый код вычислений',{exact:true}).click();
      const source=page.getByRole('navigation',{name:'Шаги в исходнике'});
      await button(source,'measure').click();
      await button(source,'Показать блок на доске').click();
      await expect(step).toHaveValue('measure');
      await expect(page.getByRole('heading',{name:/measure.*synthesize/})).toBeVisible();
      await expect(button(page,'Сохранить вычисления')).toBeDisabled();
      const after=await current();
      expect(after.revision).toBe(before.revision);
      expect(after.source_text).toBe(before.source_text);
      expect(after.entity).toEqual(before.entity);
    }
    if(scenario==='S08'){
      await expect(flow.locator('.react-flow__node')).toHaveCount(5);
      await expect(flow.locator('.react-flow__edge')).toHaveCount(5);
      await capture('screen-stages');
      for(const name of ['Рабочий сеанс','Опорный сеанс']){
        await button(flow,name).click();
        await expect(flow.getByLabel('Шаг этапа').locator('option')).toHaveCount(6);
        await button(flow,'К этапам').click();
      }
      await button(flow,'Все шаги').click();
    }
    for(const id of nodes)await expect(flow.locator('.react-flow__node[data-id="'+id+'"]')).toBeVisible();
    await flow.locator('.react-flow__controls-fitview').click();
    await expect.poll(()=>flow.locator('.react-flow__edge').count()).toBeGreaterThanOrEqual(nodes.length-1);
    await capture('workflow');
    }
  }else{
    await button(page,'Расписание').click();
    const dialog=page.getByRole('region',{name:'Расписание',exact:true});
    await dialog.getByRole('combobox',{name:/Задание ветви/}).selectOption(job_id);
    if(step)await dialog.getByLabel('Выход расписания').selectOption(step);
    if(view==='delivery-refusal'){
      await dialog.getByLabel('Выход расписания').selectOption('schedule');
      await dialog.getByText(/^Нарушения последнего кандидата/).click();
      const address=url+'/api/v1/projects/'+project_id+'/jobs/'+job_id+'/calendar';
      const response=await page.request.get(address,{params:{step:'schedule'}});
      expect(response.ok()).toBe(true);
      const diagnostics=(await response.json()).diagnostics;
      const failures=diagnostics.last_candidate_violations;
      const failure=failures.find(v=>/^\d{4}_SYSTEM_DELIVERY_/.test(v.code) && v.observed?.products?.length)
        ?? failures.find(v=>v.code==='1417_SYSTEM_POINTING_GAP' && v.observed?.required_s>v.observed?.available_s);
      expect(failure).toBeTruthy();
      const violation=dialog.locator('details').filter({has:page.locator('summary').filter({hasText:failure.code+', '+failure.activity_ids.join(', ') + ','})}).last();
      await violation.locator(':scope > summary').click();
      if(failure.code==='1417_SYSTEM_POINTING_GAP'){
        const data=await violation.locator('pre').innerText();
        expect(JSON.parse(data)).toEqual(failure.observed);
        expect(failures.some(v=>v.code==='1384_SYSTEM_DELIVERY_UNKNOWN' && !v.observed.products.length)).toBe(true);
      }else{
        await expect(violation).toContainText('Срок доставки '+failure.observed.deadline_s+' с');
        for(const product of failure.observed.products){
          await expect(violation).toContainText(product.observation_id);
          const prefix=product.time_is_upper_bound?'≤ ':'';
          if(product.received_at_s!=null)await expect(violation).toContainText('поступление '+prefix+product.received_at_s+' с');
        }
      }
      await capture('delivery-refusal');
    }else if(view==='network'){
      const picker=await openSelection(dialog);
      await markField(picker,'panel:network');
      await applySelection(picker);
      const toggle=dialog.getByRole('button',{name:'Решение сети GDS',exact:true});
      if(await toggle.getAttribute('aria-expanded')==='false')await toggle.click();
      const network=dialog.getByRole('region',{name:'Решение сети GDS',exact:true});
      await expect(network.getByRole('table',{name:'Назначения GDS'})).toBeVisible();
      await expect(network.getByRole('table',{name:'Назначения GDS'}).getByRole('row').nth(1)).toBeVisible();
      if(errors.length)throw Error(errors.join('\n'));
      await network.screenshot({path:path.join(directory,scenario+'-gds.png'),animations:'disabled'});
    }else{
    const fig=dialog.locator('.aps-calendar-figure');
    await expect(fig.locator('.barlayer').first()).toBeVisible({timeout:18000});
    await expect.poll(()=>fig.evaluate(el=>el.data.some(t=>t.type==='bar'&&t.x.length))).toBe(true);
    if(scenario==='S01'){
      const geometry=await fig.evaluate(el=>{
        const trace=name=>el.data.find(t=>t.name===name);
        return {rows:el.layout.yaxis.ticktext,count:new Set(trace('Действия').customdata).size,
          noHints:!trace('Окно цели') && !trace('Разрешённые старты GDS')};
      });
      if(!geometry.rows.includes('HART15M')||geometry.count<12||!geometry.noHints)throw Error(JSON.stringify(geometry));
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
        const n=rendering.names.findIndex(name=>name.includes(', '+label+', '));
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
          if(!text.includes(', Передача данных, '))return [];
          const begin=bars.base[i], end=begin+bars.x[i];
          const j=bars.hovertext.findIndex((desc,k)=>bars.customdata[k]===bars.customdata[i] &&
            desc.includes(', Сопровождение станции передатчиком, ') && bars.base[k]<=begin && end<=bars.base[k]+bars.x[k]);
          return [{contact:bars.customdata[i],actor:bars.meta[i].actor,tx:bars.y[i],drive:bars.y[j],label:el.layout.yaxis.ticktext[bars.y[j]],
            txLabel:el.layout.yaxis.ticktext[bars.y[i]],spacing:Math.abs(el._fullLayout.yaxis.l2p(bars.y[i])-el._fullLayout.yaxis.l2p(bars.y[j]))}];
        });
      });
      const schedule=await (await page.request.get(url+'/api/v1/projects/'+project_id+'/jobs/'+job_id+'/calendar',{params:{step}})).json();
      const transfers=schedule.actions.filter(a=>a.kind==='system_transfer').map(a=>a.id);
      expect(lanes.map(r=>r.contact).sort()).toEqual(transfers.sort());
      if(new Set(lanes.map(r=>r.actor)).size!==2 ||
          lanes.some(r=>r.drive!==r.tx+1 || r.label!=='Привод' || !r.txLabel.endsWith('Передача (TX)') || r.spacing<24))
        throw Error('Transmission and pointing rows: '+JSON.stringify(lanes));
      await expect(button(dialog,'Дорожки')).toBeVisible();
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
    if(scenario==='S05')await markField(picker,'panel:conditions');
    await applySelection(picker);
    await expect.poll(()=>fig.evaluate(el=>new Set(el.data.filter(t=>t.mode==='lines+markers' && t.y.some(Number.isFinite)).map(t=>t.yaxis)).size),{timeout:18000}).toBe(fields.length);
    if(scenario==='S05'||scenario==='S04'){
      const catalog=await (await page.request.get(url+'/api/v1/projects/'+project_id+'/jobs/'+job_id+'/calendar/series',{params:{step}})).json();
      const axes=await fig.evaluate(el=>el.layout.annotations.map(a=>a.text));
      for(const field of catalog.fields.filter(item=>fields.includes(item.id) && item.source.startsWith('Измерения, '))){
        const instrument='Солнечный радиометр, '+({'second-spacecraft':'КА-2','transmitting-spacecraft':'КА-1'})[field.input_ref];
        if(field.instrument_id!=='receiver' || field.participant_title!==instrument ||
          !axes.some(heading=>heading.includes(instrument) && heading.includes(field.label.replaceAll(' / ', ', '))))
          throw Error('Measurement plot does not identify its instrument: '+field.id);
      }
      for(const field of catalog.fields.filter(item=>fields.includes(item.id) && item.id.includes('transmitter_axes'))){
        const title={'second-spacecraft':'КА-2','transmitting-spacecraft':'КА-1'}[field.input_ref];
        if(!title || field.participant_title!==title || !axes.some(heading=>heading.includes(title) && heading.includes(field.label.replaceAll(' / ', ', '))))
          throw Error('Transmission plot does not identify its measured spacecraft: '+JSON.stringify({field,axes}));
      }
    }
    // Verify the ordinary screen first, then include the bottom plot and legend in the saved image.
    const height=await dialog.evaluate(el=>el.scrollHeight>el.clientHeight+2 ? Math.ceil((el.scrollHeight+60)/.9) : 0);
    if(height){
      await page.setViewportSize({width:1600,height:Math.max(1060,height)});
      await expect.poll(()=>dialog.evaluate(el=>el.scrollHeight-el.clientHeight)).toBeLessThanOrEqual(2);
    }
    await capture('plots');
    if(scenario==='S08' && step==='check' && fields.every(id=>id.startsWith('execution/')) && fields.some(id=>id.endsWith(':torque_z'))){
      const calendar=url+'/api/v1/projects/'+project_id+'/jobs/'+job_id+'/calendar';
      const samples=()=>fig.evaluate(el=>el.data.filter(t=>t.mode==='lines+markers').map(t=>t.y));
      const trial=await samples();
      await dialog.getByLabel('Выход расписания').selectOption('check_reference');
      const index=await (await page.request.get(calendar+'/series',{params:{step:'check_reference'}})).json();
      const selection=await openSelection(dialog);
      for(const id of fields){
        const suffix=id.slice(id.indexOf(':'));
        const actual=index.fields.find(f=>f.source==='Исполнение' && f.id.endsWith(suffix));
        if(!actual || actual.id===id)throw Error('Missing independent reference series: '+id);
        await markField(selection,actual.id);
      }
      await applySelection(selection);
      await expect.poll(()=>fig.evaluate(el=>new Set(el.data.filter(t=>t.mode==='lines+markers' && t.y.some(Number.isFinite)).map(t=>t.yaxis)).size)).toBe(fields.length);
      await expect.poll(async()=>JSON.stringify(await samples())!==JSON.stringify(trial)).toBe(true);
      await capture('reference-plots');
    }
    if(['S06','S07'].includes(scenario)){
      await dialog.getByText('Сравнение методов, '+(scenario==='S06'?'compare':'comparison'),{exact:true}).click();
      const section=dialog.getByRole('region',{name:'Сравнение методов на контрольных задачах'});
      const address=url+'/api/v1/projects/'+project_id+'/jobs/'+job_id+'/benchmark';
      const comparison=await page.request.get(address,{params:{step:scenario==='S06'?'compare':'comparison'}});
      expect(comparison.ok()).toBe(true);
      const evidence=await comparison.json();
      await expect(section).toContainText(evidence.passed===true?'Критерии сравнения пройдены':
        evidence.passed===false?'Критерии сравнения не пройдены':'Допуск неизвестен');
      expect(evidence.rows.length).toBeGreaterThan(0);
      await section.locator('details > summary').click();
      for(const identity of [evidence.model_hash,evidence.dataset_hash]){
        expect(identity).toMatch(/^[a-f0-9]{64}$/i);
        await expect(section).not.toContainText(identity);
      }
      const methodsByFamily=new Map();
      for(const row of evidence.rows){
        methodsByFamily.set(row.family,(methodsByFamily.get(row.family) ?? 0)+Object.keys(row.methods).length);
      }
      for(const [family,count] of methodsByFamily){
        await expect.poll(()=>section.locator('[data-family]').evaluateAll(
          (rows,name)=>rows.filter(row=>row.dataset.family===name).length,family)).toBe(count);
      }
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
      const address=url+'/api/v1/projects/'+project_id+'/jobs/'+job_id+'/calendar/baselines';
      const selected=['second-spacecraft','transmitting-spacecraft'];
      const catalogue=await page.request.get(address.replace('/baselines','/series'),{params:{step}});
      expect(catalogue.ok()).toBe(true);
      const [dataset]=(await catalogue.json()).baseline_datasets;
      expect(dataset).toBeTruthy();
      const response=await page.request.get(address,{params:{step,dataset,a:selected[0],b:selected[1],limit:12}});
      expect(response.ok()).toBe(true);
      const expected=await response.json();
      if(expected.rejection_count && expected.records.length){
        const refused=inspector.getByRole('button',{name:'Пропущенные сканы ('+expected.rejection_count+')'});
        await refused.click();
        for(const scan of expected.rejections.slice(0,12)){
          const row=inspector.getByRole('table',{name:'Пропущенные сканы'}).getByRole('row').filter({has:page.getByRole('cell',{name:scan.observation,exact:true})});
          for(const [index,name] of selected.entries()){
            const r=scan.receipts?.[name];
            if(r?.received_at_s!=null){
              const value=r.received_at_s.toLocaleString('ru-RU',{maximumSignificantDigits:8});
              const cell=row.getByRole('cell').nth(index+2);
              await expect(cell).toContainText(value+' с');
              if(r.status==='LATE')await expect(cell).toContainText('Позже отсечки');
            }
          }
        }
        await inspector.screenshot({path:path.join(directory,scenario+'-late-recording.png'),animations:'disabled'});
        await refused.click();
      }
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
      const tracks=button(dialog,'Дорожки');
      const list=dialog.getByRole('region',{name:'Дорожки расписания'});
      const drive=list.getByRole('checkbox',{name:/^Привод, Передающая антенна, КА-1$/});
      const bars=()=>fig.evaluate(el=>el.data.find(t=>t.name==='Действия').meta);
      const exported=async()=>{
        const saved=page.waitForEvent('download');
        await button(dialog,'Скачать расписание').click();
        return readFile(await (await saved).path(),'utf8');
      };
      const initial=await bars();
      const hidden=initial.filter(a=>!(a.actor==='radio' && a.derived));
      expect(hidden.length).toBeLessThan(initial.length);
      expect(hidden.some(a=>a.actor==='radio' && a.mode==='transmit')).toBe(true);
      expect(hidden.some(a=>a.actor==='second-radio' && a.mode==='mount_track')).toBe(true);
      expect(hidden.some(a=>a.mode==='receive')).toBe(true);
      const conditions=dialog.getByRole('region',{name:'Таблица условий'});
      if(scenario==='S05'){
        await button(dialog,'Таблица условий').click();
        await expect(conditions).toContainText('Длительность');
      }
      const rules=scenario==='S05' ? await conditions.innerText() : '';
      const original=await exported();
      await tracks.click();
      await expect(list.locator('input:not(:checked)')).toHaveCount(0);
      await expect(list.getByLabel('Ориентация, КА-1',{exact:true})).toBeChecked();
      await drive.uncheck();
      await expect.poll(bars).toEqual(hidden);
      await expect.poll(()=>fig.evaluate(el=>el.data.some(t=>t.mode==='lines+markers' && t.y.some(Number.isFinite)))).toBe(true);
      if(rules){
        expect(await conditions.innerText()).toBe(rules);
        await button(dialog,'Таблица условий').click();
      }
      await capture('one-drive');
      expect(await exported()).toBe(original);
      await button(page,'Вычисления').click();
      await button(page,'Расписание').click();
      if(await tracks.getAttribute('aria-expanded')==='false')await tracks.click();
      await expect(drive).not.toBeChecked();
      await expect.poll(bars).toEqual(hidden);
      const boxes=list.getByRole('checkbox');
      for(const field of await boxes.all())await field.uncheck();
      await expect.poll(bars).toEqual([]);
      await expect(fig).toContainText('Все дорожки скрыты');
      await button(list,'Показать все').click();
      await expect.poll(bars).toEqual(initial);
      await tracks.click();
      const plots=dialog.getByRole('button',{name:/^Графики \(/});
      if(await plots.getAttribute('aria-expanded')==='true')await plots.click();
      await page.setViewportSize({width:1600,height:1060});
      const contact=await fig.evaluate(el=>{
        const bars=el.data.find(t=>t.name==='Действия'), i=bars.hovertext.findIndex(t=>t.includes(', Передача данных, '));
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
            desc.includes(', '+label+', ') && bars.base[k]<=t && t<bars.base[k]+bars.x[k]);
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
      await tracks.hover();
      await expect(fig.locator('.hoverlayer .hovertext')).toHaveCount(0);
      await capture('downlink-slots');
      // Revisit the TX rectangle while it is already editable, then drag it in the local draft.
      const shape=fig.locator('.shapelayer path[data-action-id="'+contact.id+'"]').first();
      await shape.click();
      await expect(dialog.getByRole('status',{name:'Выбранная операция'})).toContainText('Передача данных');
      const pin=dialog.getByLabel('Закрепить в изменённом плане');
      if(await pin.count()){
        await pin.check();
        await expect.poll(()=>fig.evaluate((el,id)=>{
          const bars=el.data.find(t=>t.name==='Действия');
          const tx=bars.meta.findIndex(p=>p.parent===id && p.mode==='transmit' && p.basis==='draft');
          const drive=bars.meta.findIndex(p=>p.parent===id && p.mode==='mount_track' && p.derived);
          return tx>=0 && drive>=0 && bars.y[drive]>bars.y[tx];
        },contact.id)).toBe(true);
        await pin.uncheck();
      }
      const box=await shape.boundingBox();
      const x=box.x+box.width/2, y=box.y+box.height/2;
      await page.mouse.move(x,y);
      await page.mouse.down();
      await page.mouse.move(x+box.width/2,y,{steps:8});
      await page.mouse.up();
      await expect.poll(()=>fig.evaluate((el,id)=>el.data.find(t=>t.name==='Действия').meta.find(
        a=>a.parent===id && a.mode==='transmit' && a.basis==='draft')?.start_s,contact.id)).toBeGreaterThan(contact.start);
      const draft=await exported();
      expect(draft).not.toEqual(original);
      await tracks.click();
      const tx=list.getByRole('checkbox',{name:/^Передача /}).first();
      await tx.uncheck();
      expect(await exported()).toBe(draft);
      await button(dialog,'Отменить перенос').click();
      await expect(tx).not.toBeChecked();
      expect(await exported()).toBe(original);
      await fig.press('Home');
      await expect.poll(()=>fig.evaluate(el=>el._fullLayout.xaxis.range[0])).toBe(0);
      await expect(list.locator('input:not(:checked)')).toHaveCount(1);
      await button(list,'Показать все').click();
      await expect.poll(bars).toEqual(initial);
    }
    if(['S01','S02','S03'].includes(scenario)){
      const expected={S01:'Ведение антенной (lock)',S02:'Разгрузка маховиков (dump)',S03:'Поворот (slew)'}[scenario];
      const point=await fig.evaluate((el,label)=>{
        const bars=el.data.find(t=>t.name==='Действия');
        const ids=bars.hovertext.flatMap((t,i)=>t.includes(', '+label+', ')?[i]:[]);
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
