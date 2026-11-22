import {mkdir,readFile} from 'node:fs/promises';
import path from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {openSelection,markField,applySelection} from './calendar-selection.mjs';

const [url, fixture, view] = process.argv.slice(2);
const {scenario,project_id,branch,world,graph,nodes,job_id,fields,step='check'} = JSON.parse(await readFile(fixture,'utf8'));
if (!/^S0[1-9]$/.test(scenario) || !['world','schedule'].includes(view)) throw Error('Expected scenario and view');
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
  if(view==='world'){
    const objects=page.getByRole('tab',{name:'Объекты',exact:true});
    await button(page,'Мир и модели').click();
    await objects.click();
    await page.getByLabel('Сохранённый состав').selectOption(world);
    await expect(page.locator('.world-canvas .react-flow__node[data-id="world"]')).toBeVisible();
    await objects.click();
    const settings=page.getByRole('tab',{name:'Настройки',exact:true});
    if(await settings.getAttribute('aria-selected')==='true')await settings.click();
    const canvas=page.locator('.world-canvas');
    await canvas.locator('.react-flow__controls-fitview').click();
    await expect.poll(()=>canvas.locator('.world-node-component').count()).toBeGreaterThan(1);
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
    if(scenario==='S03'){
      const model=canvas.locator('.react-flow__node[data-id="science-profile:earth-rotation-session"]');
      await expect(model).toContainText('Межстанционные задержки');
      await expect(model).toContainText('ARIADNA');
      await expect(canvas.locator('.react-flow__edge[data-id^="profile-feed:"]')).toHaveCount(3);
      await expect(canvas.locator('.react-flow__edge[data-id="profile-step:measure"]')).toHaveCount(1);
      await expect(canvas.locator('.react-flow__node[data-id="calculation:estimate"]')).toContainText('fisher');
    }
    await capture('world');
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
  }else{
    await button(page,'Календарь').click();
    const dialog=page.getByRole('dialog',{name:'Календарь расписания'});
    await dialog.getByRole('combobox',{name:/Задание ветви/}).selectOption(job_id);
    if(step)await dialog.getByLabel('Выход расписания').selectOption(step);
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
    if(['S01','S02','S03'].includes(scenario)){
      const routes={S01:['Удержание ориентации КА (lock)','Ведение антенной (lock)','Экспозиция','Калибровочная экспозиция','Поворот (slew)','Успокоение антенны'],
        S02:['Удержание ориентации КА (lock)','Разгрузка маховиков (dump)','Поворот (slew)','Стабилизация КА','Опорная экспозиция (OFF)','Экспозиция источника (ON)'],
        S03:['Ведение антенной (lock)','Поворот (slew)','Успокоение антенны','Экспозиция']};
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
}finally{await browser.close();}
