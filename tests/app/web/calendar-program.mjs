import {readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {insertRoute} from './calendar_route.mjs';
await main();
async function main(){
const [url,folder,phase]=process.argv.slice(2),src=JSON.parse(await readFile(path.join(folder,'compiled-job.json'),'utf8'));
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1560,height:960}});
const button=name=>page.getByRole('button',{name,exact:true});
try{
  await page.goto(url+'/workbench/');await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');await button('Войти').click();
  await page.getByLabel('Найти проект').fill(src.project);await expect(page.locator('.project-list li')).toHaveCount(1);
  await page.getByLabel('Рабочая ветвь').fill(src.branch);await button('Открыть рабочую ветвь').click();await button('Расписание').click();
  const dialog=page.getByRole('region',{name:'Расписание',exact:true});
  const jobId=phase?.startsWith('verify-')?JSON.parse(await readFile(path.join(folder,phase.slice(7)+'-job.json'),'utf8')).job_id:src.job_id;
  await dialog.getByRole('combobox',{name:/Задание ветви/}).selectOption(jobId);
  if(phase){
    await insertRoute(page,dialog,folder,phase,true);
    return;
  }
  await dialog.getByText('Правка и проверка',{exact:true}).click();
  await expect(dialog).toContainText(src.name);
  await dialog.getByRole('combobox',{name:/^Действие/}).selectOption({label:'common-first'});
  const local=dialog.getByRole('region',{name:'Выбор времени'});
  const start=dialog.getByLabel('Начало, с',{exact:true});
  await expect(local).toContainText('До проверки L3');
  const old=await start.inputValue();
  await start.fill('125');
  await expect(local).toContainText('common-second');
  await expect(local).toContainText('не помещается');
  await local.scrollIntoViewIfNeeded();
  await page.screenshot({path:path.join(folder,'conflict.png')});
  await start.fill('65');
  await local.getByRole('button',{name:'Начать в 60 с',exact:true}).click();
  await expect(start).toHaveValue('60');
  await button('Применить к черновику').click();
  await button('Отменить перенос').click();
  await expect(start).toHaveValue(old);
  await start.fill('65');await dialog.getByLabel('Длительность, с',{exact:true}).fill('25');
  await button('Применить к черновику').click();
  const name='user-program-'+Date.now();await dialog.getByLabel('Название плана').fill(name);
  await expect(local).toContainText('Конфликтов по условиям L2 нет');
  await local.getByText(/Разрешить перенос соседних заявок/).click();
  expect((await local.getByLabel('common-second').boundingBox()).width).toBeLessThan(32);
  await local.getByLabel('common-second').check();
  await local.getByLabel('common-second').uncheck();
  const contributions=local.getByText('Вклад условий',{exact:true});
  if(await contributions.isVisible())await contributions.click();
  await local.scrollIntoViewIfNeeded();
  const save=page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/calendar'));
  const queued=page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/jobs'));queued.catch(()=>{});
  await page.screenshot({path:path.join(folder,'compiled-edit.png')});await button('Пересобрать и проверить программу').click();
  const result=await save;if(!result.ok()||(await result.json()).kind!=='program')throw Error(await result.text());
  const job=await queued;if(!job.ok())throw Error(await job.text());
  await writeFile(path.join(folder,'compiled-return.json'),JSON.stringify({...await job.json(),name},null,2));
} catch(e){await writeFile(path.join(folder,'compiled-browser-failure.txt'),await page.locator('body').innerText());throw e;}finally{await browser.close();}
}
