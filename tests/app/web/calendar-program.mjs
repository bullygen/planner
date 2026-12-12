import {readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
const [url,folder]=process.argv.slice(2),src=JSON.parse(await readFile(path.join(folder,'compiled-job.json'),'utf8'));
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1560,height:960}});
const button=name=>page.getByRole('button',{name,exact:true});
try{
  await page.goto(url+'/workbench/');await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');await button('Войти').click();
  await page.getByLabel('Найти проект').fill(src.project);await expect(page.locator('.project-list li')).toHaveCount(1);
  await page.getByLabel('Рабочая ветвь').fill(src.branch);await button('Открыть рабочую ветвь').click();await button('Расписание').click();
  const dialog=page.getByRole('region',{name:'Расписание',exact:true});
  await dialog.getByRole('combobox',{name:/Задание ветви/}).selectOption(src.job_id);
  await dialog.getByText('Правка и проверка',{exact:true}).click();
  await expect(dialog).toContainText(src.name);
  await dialog.getByRole('combobox',{name:/^Действие/}).selectOption({label:'common-first'});
  await dialog.getByLabel('Начало, с',{exact:true}).fill('65');await dialog.getByLabel('Длительность, с',{exact:true}).fill('25');
  await button('Применить к черновику').click();
  const name='user-program-'+Date.now();await dialog.getByLabel('Название плана').fill(name);
  const save=page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/calendar'));
  const queued=page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/jobs'));queued.catch(()=>{});
  await page.screenshot({path:path.join(folder,'compiled-edit.png')});await button('Пересобрать и проверить программу').click();
  const result=await save;if(!result.ok()||(await result.json()).kind!=='program')throw Error(await result.text());
  const job=await queued;if(!job.ok())throw Error(await job.text());
  await writeFile(path.join(folder,'compiled-return.json'),JSON.stringify({...await job.json(),name},null,2));
} catch(e){await writeFile(path.join(folder,'compiled-browser-failure.txt'),await page.locator('body').innerText());throw e;}finally{await browser.close();}
