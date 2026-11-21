import {readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [url,source,directory]=process.argv.slice(2);
const experiment=JSON.parse(await readFile(source,'utf8'));
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1580,height:980}});
const button=name=>page.getByRole('button',{name,exact:true});
const errors=[];page.on('pageerror',e=>errors.push(String(e)));
try {
  await page.goto(url+'/workbench/');
  await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
  await button('Войти').click();
  await page.getByLabel('Найти проект').fill(experiment.project_id);
  await expect(page.locator('.project-list li')).toHaveCount(1);
  await page.getByLabel('Рабочая ветвь').fill(experiment.branch);
  await button('Открыть рабочую ветвь').click();
  await button('Календарь').click();
  const dialog=page.getByRole('dialog',{name:'Календарь расписания'});
  await dialog.getByRole('combobox',{name:/Задание ветви/}).selectOption(experiment.job_id);
  const variants=dialog.getByLabel('Выход расписания',{exact:true});
  await expect(variants).toHaveValue('');
  await expect(dialog.getByRole('combobox',{name:/^Действие/})).toHaveCount(0);
  const selected=experiment.choices[1];
  await variants.selectOption(JSON.stringify([selected.step,selected.variant]));
  await dialog.getByText('Правка и проверка',{exact:true}).click();
  const duration=dialog.getByLabel('Длительность, с',{exact:true});
  await expect.poll(async()=>Number(await duration.inputValue())).toBeCloseTo(selected.objectives.exposure,5);
  await page.screenshot({path:path.join(directory,'front.png')});
  await duration.fill('20');
  await button('Применить к черновику').click();
  const name='l1-calendar-'+Date.now();
  await dialog.getByLabel('Имя версии плана').fill(name);
  const requests=[];
  await page.route('**/branches/*/jobs',async route=>{
    if(route.request().method()!=='POST') return route.continue();
    requests.push({key:route.request().headers()['idempotency-key'],body:route.request().postData()});
    if(requests.length!==1) return route.continue();
    const accepted=await route.fetch();
    if(!accepted.ok()) throw Error(await accepted.text());
    requests[0].id=(await accepted.json()).job_id;
    await route.abort();
  });
  await button('Проверить в очереди').click();
  await expect(dialog.getByRole('alert')).toBeVisible();
  await button('Закрыть календарь').click();
  await button('Календарь').click();
  await expect(variants).toHaveValue(JSON.stringify([selected.step,selected.variant]));
  const second=page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/jobs'));
  await button('Повторить неподтверждённое действие').click();
  const answer=await second,job=await answer.json();
  if(!answer.ok() || requests.length!==2 || requests[0].id!==job.job_id || requests[0].key!==requests[1].key ||
     requests[0].body!==requests[1].body || !job.reused) throw Error('Calendar retry changed job identity');
  const root=url+'/api/v1/projects/'+experiment.project_id;
  const view=await(await page.request.get(root+'/branches/'+experiment.branch)).json();
  const draft=view.project.items[name];
  if(draft.status!=='DRAFT' || draft.checked_hash!==null || draft.provenance.calendar_overlay.source.variant!==selected.variant || errors.length) throw Error('Wrong branch plan');
  await writeFile(path.join(directory,'front-browser.json'),JSON.stringify({project:experiment.project_id,source:experiment.job_id,
    chosen:selected,accepted:job,branch:experiment.branch,revision:view.revision,name,retry_reused:true,errors},null,2));
}finally{await browser.close();}
