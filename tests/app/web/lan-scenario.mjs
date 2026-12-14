// Run on a local APS server. Keep a private checkpoint for jobs that span two bounded checks.
import {randomBytes} from 'node:crypto';
import {readFile, writeFile, rm} from 'node:fs/promises';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import assert from 'node:assert/strict';

const [origin='http://127.0.0.1:8080',scenario='S03',width='1366',checkpoint] = process.argv.slice(2);
let saved;
if(checkpoint) {
  try {saved=JSON.parse(await readFile(checkpoint,'utf8'));} catch(error){if(error.code!=='ENOENT')throw error;}
}
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
try {
  const page=await browser.newPage({colorScheme:'dark',storageState:saved?.storage,
    viewport:{width:Number(width),height:width==='1366'?768:1080}});
  page.setDefaultTimeout(9000);
  const errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  await page.addInitScript(()=>Object.defineProperty(crypto,'randomUUID',{value:undefined}));
  const button=name=>page.getByRole('button',{name,exact:true});
  await page.goto(origin+'/workbench/');
  if (!saved) {
    await button('Создать аккаунт').click();
    await page.getByLabel('Имя пользователя').fill('lan-'+randomBytes(6).toString('hex'));
    await page.getByLabel('Пароль',{exact:true}).fill(randomBytes(24).toString('hex'));
    await button('Зарегистрироваться').click();
    await button('Загрузить готовый сценарий').click();
    const created=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith('/api/v1/projects'));
    await page.getByRole('button',{name:new RegExp('^'+scenario+'\\.')}).click();
    const response=await created;
    assert.ok(response.ok(), (await response.text()).slice(0,200));
    const {project_id,branch_id}=await response.json();
    saved={origin,scenario,project_id,branch_id,storage:await page.context().storageState()};
    if(checkpoint)await writeFile(checkpoint,JSON.stringify(saved),{mode:0o600});
  } else {
    assert.equal(origin,saved.origin);
    assert.equal(scenario,saved.scenario);
    await page.getByLabel('Рабочая ветвь').fill(saved.branch_id);
    await page.locator('[data-project-id="'+saved.project_id+'"]').getByRole('button',{name:'Открыть рабочую ветвь'}).click();
  }
  async function checkBoard(){
    const board=page.locator('.canvas .react-flow:visible');
    await expect(board.locator('.react-flow__node').first()).toBeVisible();
    await expect(board).toHaveCSS('background-color','rgb(247, 247, 247)');
  }
  await checkBoard();
  await button('Вычисления').click();
  await checkBoard();
  console.log(scenario,width,'light boards');
  if(!saved.job_id) {
    await expect(button('Запустить')).toBeEnabled();
    const submitted=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith('/jobs'));
    await button('Запустить').click();
    const response=await submitted;
    console.log('jobs',response.status());
    assert.ok(response.ok(), (await response.text()).slice(0,200));
    saved.job_id=(await response.json()).job_id;
    if(checkpoint)await writeFile(checkpoint,JSON.stringify(saved),{mode:0o600});
  }
  const endpoint=origin+'/api/v1/projects/'+saved.project_id+'/jobs/'+saved.job_id;
  await expect.poll(async()=>{
    const job=await (await page.request.get(endpoint)).json();
    if(/FAILED|CANCEL/.test(job.status))throw Error(JSON.stringify(job.error).slice(0,360));
    return job.status;
  },{timeout:30000,intervals:[1000,2000]}).toBe("COMPLETE");
  await button('Расписание').click();
  const region=page.getByRole('region',{name:'Расписание',exact:true});
  await region.getByRole('combobox',{name:/Задание ветви/}).selectOption(saved.job_id);
  const chart=region.locator('.aps-calendar-figure');
  await expect(chart.locator('.barlayer').first()).toBeVisible();
  const bars=await chart.evaluate(el=>el.data.filter(t=>t.type==='bar').reduce((n,t)=>n+t.x.length,0));
  assert.ok(bars>0);
  assert.deepEqual(errors,[]);
  console.log('Rendered schedule',scenario,bars);
  if(checkpoint)await rm(checkpoint);
}finally{await browser.close();}
