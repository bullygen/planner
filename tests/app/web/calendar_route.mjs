import {readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

export async function insertRoute(page,dialog,output,phase,program) {
  const button = name=>dialog.getByRole('button',{name,exact:true});
  const action = dialog.getByRole('combobox',{name:/^Действие/});
  const preview = dialog.getByRole('region',{name:'Выбор времени'});
  const start = dialog.getByLabel('Начало, с',{exact:true});
  const posted = suffix=>page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith(suffix));
  const name = (phase.startsWith('verify-')?'Проверка':'Повтор')+(phase.endsWith('gesture')?' со шкалы':' по кнопке');
  async function download() {
    const response=posted('/calendar/file');
    const event=page.waitForEvent('download');
    await button('Скачать расписание').click();
    const saved=await response;
    if(!saved.ok())throw Error(await saved.text());
    const content=await readFile(await (await event).path(),'utf8');
    expect(content).toBe((await saved.json()).content);
    return content;
  }
  const before=JSON.parse(await download());
  expect(before.time_unit).toBe('s');
  expect(before.insertions).toEqual([]);
  const fixed=before.actions.filter(a=>!program || a.goal_id!=='common-first')
    .map(({name,start_s,duration_s})=>({name,start_s,duration_s}));
  const verify=phase.startsWith('verify-');
  const block=phase.endsWith('block');
  expect(before.actions).toHaveLength(verify ? (block ? 4 : 3) : 2);
  if(phase==='verify-block'){
    const members=before.actions.filter(a=>a.block_id);
    expect(members.map(a=>a.start_s).toSorted()).toEqual([60,85]);
    await dialog.getByText('Правка и проверка',{exact:true}).click();
    for (const member of members) {
      await action.selectOption(member.name);
      await expect(action.locator('option:checked')).toHaveText(member.start_s+' с, действие блока');
      await expect(start).toBeDisabled();
      await expect(dialog.getByLabel('Длительность, с',{exact:true})).toBeDisabled();
    }
  } else if(phase==='block'){
    await button('Добавить действие').click();
    const form=dialog.getByRole('region',{name:'Новое действие'});
    await form.getByLabel('Заявка или блок').selectOption({label:'Блок, Пара сканов'});
    await form.getByLabel('Начало действия, с').fill('120');
    await expect(form.getByLabel('Длительность действия, с')).toBeDisabled();
    await expect(form.getByLabel('Длительность действия, с')).toHaveValue('45');
    const members=dialog.getByRole('region',{name:'Состав блока'});
    await expect(members).toContainText('145–165');
    await button('Вставить в черновик').click();
    await expect(preview).toContainText('Нарушений в плане');
    await start.fill('60');
    await button('Применить к черновику').click();
    await expect(members).toContainText('85–105');
    await expect(preview).toContainText('Конфликтов по условиям L2 нет');
    const content=await download();
    const [addition]=JSON.parse(content).insertions;
    expect(addition.insert.block_name).toBe('Пара сканов');
    expect(addition.patch).toEqual({start_s:60,duration_s:45});
    await button('Сбросить правки').click();
    await dialog.getByLabel('Файл расписания').setInputFiles({
      name:'study.json',mimeType:'application/json',buffer:Buffer.from(content)});
    await dialog.getByLabel('Название нового плана').fill('Из файла');
    const importing=posted('/calendar');
    await button('Сохранить из файла').click();
    const imported=await importing;
    if(!imported.ok())throw Error(await imported.text());
    await expect(members).toContainText('60–80');
    await expect(dialog).not.toContainText(addition.insert.block_hash);
    await dialog.getByText('Подобрать новое время',{exact:true}).click();
    const scope=dialog.getByLabel('Какие действия переносить');
    await expect(scope.locator('option[value="local"]')).toHaveCount(0);
    await scope.selectOption('window');
    // Include the initial antenna slew before the fixed exposure at 60 s.
    await dialog.getByLabel('Начало окна поиска, с').fill('25');
    await dialog.getByLabel('Конец окна поиска, с').fill('165');
  } else if(verify) {
    await dialog.getByText('Правка и проверка',{exact:true}).click();
    await expect(action.locator('option')).toHaveCount(3);
    const [early,late,second]=before.actions.toSorted((a,b)=>a.start_s-b.start_s);
    expect(early.start_s).toBeGreaterThanOrEqual(60);
    expect(early.start_s+early.duration_s).toBeLessThanOrEqual(late.start_s);
    expect(late.start_s+late.duration_s).toBeLessThanOrEqual(160);
    expect(second.start_s).toBeGreaterThanOrEqual(180);
    expect(second.start_s+second.duration_s).toBeLessThanOrEqual(240);
    const previous=JSON.parse(await readFile(path.join(output,phase.slice(7)+'-job.json'),'utf8'));
    for(const action of previous.fixed){
      expect(before.actions.find(a=>a.name===action.name)).toMatchObject(action);
    }
  } else {
    const template=program?'common-first':'scan-0';
    const first=before.actions.find(a=>a.goal_id===template);
    expect([60,120]).toContain(first.start_s);
    const free=first.start_s===60?120:60;
    const form=dialog.getByRole('region',{name:'Новое действие'});
    const plot=dialog.locator('.aps-calendar-figure .nsewdrag').first();
    await expect(plot).toBeVisible();
    if(phase==='gesture'){
      await plot.scrollIntoViewIfNeeded();
      const box=await plot.boundingBox();
      // The drive is still tracking at 60 s. Only the end of the session is empty.
      const empty=250;
      await page.mouse.click(box.x+box.width*empty/before.horizon_s,box.y+box.height/2);
      await expect(form.getByLabel('Начало действия, с')).toHaveValue(String(empty));
    }else{
      await button('Добавить действие').click();
      await form.getByLabel('Заявка или блок').selectOption(template);
      await form.getByLabel('Начало действия, с').fill(String(free));
      await button('Вставить в черновик').click();
      await expect(action.locator('option')).toHaveCount(3);
      await button('Отменить вставку').click();
      await expect(action.locator('option')).toHaveCount(2);
      await button('Добавить действие').click();
    }
    await form.getByLabel('Заявка или блок').selectOption(template);
    await form.getByLabel('Начало действия, с').fill(String(free));
    await expect(form.getByLabel('Длительность действия, с')).toHaveValue('25');
    await button('Вставить в черновик').click();
    await expect(action).toHaveValue('slot-1');
    await expect(preview).toContainText('Новое действие');
    await expect(dialog.locator('.shapelayer path[data-action-id="slot-1"]').first()).toBeVisible();
    await start.fill(String(first.start_s));
    await button('Применить к черновику').click();
    await expect(preview).toContainText('Нарушений в плане');
    if(program){
      await preview.getByText(/Разрешить перенос соседних заявок/).click();
      await preview.getByLabel(first.name,{exact:true}).check();
    }
    const content=await download(), data=JSON.parse(content);
    expect(data.insertions).toEqual([{action_id:'slot-1',insert:{goal_id:template},patch:{start_s:first.start_s,duration_s:25}}]);
    expect(data.movable).toEqual(program?[first.name]:[]);
    await start.fill(String(free));
    await button('Применить к черновику').click();
    const chooseFile=()=>dialog.getByLabel('Файл расписания').setInputFiles({
      name:'study.json',mimeType:'application/json',buffer:Buffer.from(content)});
    await chooseFile();
    await expect(dialog.getByText('Правки в этой вкладке будут заменены.')).toBeVisible();
    await button('Отменить загрузку').click();
    await expect(start).toHaveValue(String(free));
    await chooseFile();
    await dialog.getByLabel('Название нового плана').fill(name+'-import');
    const importing=posted('/calendar');
    await button('Сохранить из файла').click();
    const imported=await importing;
    if(!imported.ok())throw Error(await imported.text());
    expect(imported.request().postDataJSON().content).toBe(content);
    await expect(start).toHaveValue(String(first.start_s));
    await expect(preview).toContainText('Нарушений в плане');
    if(program)await expect(preview).toContainText('Разрешить перенос соседних заявок (1)');
    else {
      await dialog.getByText('Подобрать новое время',{exact:true}).click();
      await dialog.getByLabel('Начало окна поиска, с').fill('50');
      await dialog.getByLabel('Конец окна поиска, с').fill('165');
    }
  }
  await dialog.getByLabel('Название плана',{exact:true}).fill(name);
  const evaluate=phase==='verify-insert'||phase==='verify-block';
  const send=button(evaluate?'Проверить и пересчитать':verify?'Проверить в очереди':program?'Пересобрать и проверить программу':'Запустить подбор времени');
  await expect(send).toBeEnabled();
  await send.scrollIntoViewIfNeeded();
  await page.screenshot({path:path.join(output,phase+'.png')});
  const saving=posted('/calendar'), queuing=posted('/jobs');queuing.catch(()=>{});
  await send.click();
  const saved=await saving;
  if(!saved.ok())throw Error(await saved.text());
  expect((await saved.json()).kind).toBe(!verify && program?'program':'schedule');
  const queued=await queuing;
  if(!queued.ok())throw Error(await queued.text());
  const request=queued.request().postDataJSON();
  expect(request.operation).toBe(evaluate?'evaluate':verify?'check':program?'run_task':'repair');
  if(!verify && !program){
    expect(request.attributes.window_s).toEqual([block ? 25 : 50,165]);
    if(block)expect(request.attributes.goal_ids).toBeUndefined();
    else expect(request.attributes.goal_ids).toEqual(['slot-1']);
  }
  await writeFile(path.join(output,phase+'-job.json'),JSON.stringify({...await queued.json(),name,fixed},null,2));
}

if(import.meta.main)await main();
async function main(){
const [phase,url,output,project,branch,original,source,repairStart]=process.argv.slice(2);
const suffix=process.argv.includes('--suffix');
const [first,second,last]=JSON.parse(source);
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1580,height:980}});
page.setDefaultTimeout(9000);
const button=name=>page.getByRole('button',{name,exact:true});
const errors=[];page.on('pageerror',error=>errors.push(String(error)));
try {
  await page.goto(url+'/workbench/');
  await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
  await button('Войти').click();
  await page.getByLabel('Найти проект').fill(project);
  await expect(page.locator('.project-list li')).toHaveCount(1);
  await page.getByLabel('Рабочая ветвь').fill(branch);
  await button('Открыть рабочую ветвь').click();
  await expect(button('Сменить проект')).toBeVisible({timeout:22000});
  await button('Расписание').click();
  const dialog=page.getByRole('region',{name:'Расписание',exact:true});
  const phaseJob=phase.startsWith('verify-')?phase.slice(7):phase==='repair'?'check':'repair';
  const job=['edit','insert','gesture','block'].includes(phase)?original:JSON.parse(await readFile(path.join(output,phaseJob+'-job.json'),'utf8')).job_id;
  await dialog.getByRole('button',{name:'Все ветви',exact:true}).click();
  await dialog.getByLabel('Задание проекта').selectOption(job);
  if(['insert','gesture','block','verify-insert','verify-gesture','verify-block'].includes(phase)){
    await insertRoute(page,dialog,output,phase,false);
    if(errors.length)throw Error(errors.join('\n'));
    return;
  }
  if(phase==='edit') await dialog.getByLabel('Этап расчёта').selectOption('check');
  await dialog.getByText('Правка и проверка',{exact:true}).click();
  await expect(dialog.getByRole('combobox',{name:/^Действие/})).toHaveValue(first.id);
  await expect(dialog.locator('.aps-calendar-figure .barlayer').first()).toBeVisible();
  if(phase==='edit'){
    if(!suffix){
    await dialog.getByText('Период отображения',{exact:true}).click();
    await dialog.getByLabel('От, с',{exact:true}).fill('30');
    await dialog.getByLabel('До, с',{exact:true}).fill('155');
    await button('Показать период').click();
    const item=dialog.locator('.shapelayer path[data-action-id='+JSON.stringify(first.id)+']').first();
    await expect(dialog.getByRole('combobox',{name:/^Действие/}).locator('option')).toHaveCount(1);
    await expect(button('Применить к черновику')).toBeEnabled();
    await expect.poll(async()=>(await item.boundingBox())?.width ?? 0).toBeGreaterThan(80);
    await item.scrollIntoViewIfNeeded();
    const box=await item.boundingBox();
    await page.mouse.move(box.x+box.width/2,box.y+box.height/2);
    await page.mouse.down();
    await page.mouse.move(box.x+box.width/2+55,box.y+box.height/2,{steps:12});
    await page.mouse.up();
    await expect.poll(async()=>Number(await dialog.getByLabel('Начало, с',{exact:true}).inputValue())).toBeGreaterThan(first.start_s);
    const dragged=await dialog.getByLabel('Начало, с',{exact:true}).inputValue();
    await expect.poll(async()=>(await item.boundingBox())?.x??0).toBeGreaterThan(box.x+30);
    const moved=await item.boundingBox();
    const x=moved.x+moved.width-7,y=moved.y+moved.height/2;
    await page.mouse.move(x,y);await page.mouse.down();
    await page.mouse.move(x+22,y,{steps:10});await page.mouse.up();
    await expect.poll(async()=>Number(await dialog.getByLabel('Длительность, с',{exact:true}).inputValue())).toBeGreaterThan(first.duration_s);
    await writeFile(path.join(output,'gestures.json'),JSON.stringify({source_start_s:first.start_s,moved_start_s:Number(dragged),
      resized_duration_s:Number(await dialog.getByLabel('Длительность, с',{exact:true}).inputValue())},null,2));
    if(!await dialog.getByLabel('От, с',{exact:true}).isVisible()) await dialog.getByText('Период отображения',{exact:true}).click();
    await dialog.getByLabel('От, с',{exact:true}).fill('0'); await dialog.getByLabel('До, с',{exact:true}).fill('1280');
    await button('Показать период').click();
    await expect(dialog.getByRole('combobox',{name:/^Действие/}).locator('option')).toHaveCount(8);
    if(await dialog.getByLabel('От, с',{exact:true}).isVisible()) await dialog.getByText('Период отображения',{exact:true}).click();
    }
    await dialog.getByRole('combobox',{name:/^Действие/}).selectOption(last.id);
    await dialog.getByLabel('Закрепить в изменённом плане').check();
    await dialog.getByRole('combobox',{name:/^Действие/}).selectOption(suffix?second.id:first.id);
    await dialog.getByLabel('Начало, с',{exact:true}).fill(suffix?'255':'95');
    await dialog.getByLabel('Длительность, с',{exact:true}).fill('30');
    await button('Применить к черновику').click();
    await expect(dialog.locator('.shapelayer path[data-action-id]').first()).toBeVisible();
    await expect(dialog.getByText(/Изменено действий: 2/)).toBeVisible();
    await page.screenshot({path:path.join(output,'edit.png')});
  }
  if(phase==='repair'){
    await expect(dialog.getByRole('region',{name:'Нарушения расписания'})).toContainText('WINDOW');
    await dialog.getByText('Подобрать новое время',{exact:true}).click();
    if(suffix){
      await dialog.getByRole('combobox',{name:/^Какие действия переносить/}).selectOption('suffix');
      await dialog.getByLabel('Начало окна поиска, с').fill(repairStart);
    }else{
      await dialog.getByLabel('Начало окна поиска, с').fill(repairStart);
      await dialog.getByLabel('Конец окна поиска, с').fill('145');
    }
    await page.screenshot({path:path.join(output,'repair.png')});
  }
  const name=phase==='edit'?'calendar-draft':phase==='repair'?'calendar-checked':'calendar-accepted';
  await dialog.getByLabel('Название плана').fill(name);
  const command=button(phase==='edit'?'Проверить в очереди':phase==='repair'?'Запустить подбор времени':'Сохранить план');
  await expect(command).toBeEnabled({timeout:18000});
  const response=page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/calendar'),{timeout:18000});
  response.catch(()=>{});
  const submitting=phase==='accept'?null:page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/jobs'));
  if(submitting) submitting.catch(()=>{});
  await command.click();
  const saved=await response;
  if(!saved.ok()) throw Error('Calendar publication '+saved.status()+' '+await saved.text());
  if(submitting){
    const job=await submitting;
    if(!job.ok()) throw Error('Job rejected '+job.status()+' '+await job.text());
    await writeFile(path.join(output,(phase==='edit'?'check':'repair')+'-job.json'),JSON.stringify(await job.json(),null,2));
  }else{
    await expect(dialog.getByRole('status').filter({hasText:'План «calendar-accepted» сохранён.'})).toBeVisible();
    await page.screenshot({path:path.join(output,'accepted.png')});
  }
  if(errors.length) throw Error(errors.join('\n'));
} catch(e) {
  await writeFile(path.join(output,phase+'-errors.json'), JSON.stringify(errors,null,2));
  await writeFile(path.join(output,phase+'-failure.txt'),await page.locator('body').innerText());
  await page.screenshot({path:path.join(output,phase+'-failure.png')});throw e;
}finally{await browser.close();}
}
