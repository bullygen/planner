import {readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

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
  await button('Календарь').click();
  const dialog=page.getByRole('dialog',{name:'Календарь расписания'});
  const job=phase==='edit'?original:JSON.parse(await readFile(path.join(output,(phase==='repair'?'check':'repair')+'-job.json'),'utf8')).job_id;
  await dialog.getByText('Задание из другой ветви',{exact:true}).click();
  await dialog.getByLabel('ID задания',{exact:true}).fill(job);
  await button('Открыть задание').click();
  if(phase==='edit') await dialog.getByLabel('Выход расписания').selectOption('check');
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
    await dialog.getByLabel('Закрепить в новой версии').check();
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
    await dialog.getByText('Ремонт расписания',{exact:true}).click();
    if(suffix){
      await dialog.getByRole('combobox',{name:/^Область ремонта/}).selectOption('suffix');
      await dialog.getByLabel('Начало ремонта, с').fill(repairStart);
    }else{
      await dialog.getByLabel('Начало ремонта, с').fill(repairStart);
      await dialog.getByLabel('Конец ремонта, с').fill('145');
    }
    await page.screenshot({path:path.join(output,'repair.png')});
  }
  const name=phase==='edit'?'calendar-draft':phase==='repair'?'calendar-checked':'calendar-accepted';
  await dialog.getByLabel('Имя версии плана').fill(name);
  const command=button(phase==='edit'?'Проверить в очереди':phase==='repair'?'Ремонт в очереди':'Сохранить версию');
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
    await expect(dialog.getByRole('status').filter({hasText:'Версия calendar-accepted сохранена'})).toBeVisible();
    await page.screenshot({path:path.join(output,'accepted.png')});
  }
  if(errors.length) throw Error(errors.join('\n'));
} catch(e) {
  await writeFile(path.join(output,phase+'-errors.json'), JSON.stringify(errors,null,2));
  await writeFile(path.join(output,phase+'-failure.txt'),await page.locator('body').innerText());
  await page.screenshot({path:path.join(output,phase+'-failure.png')});throw e;
}finally{await browser.close();}
