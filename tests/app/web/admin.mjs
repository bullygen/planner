import {inspectMenu,captureMenu} from './menu-icons.mjs';
// Use the private installed-wheel server fixture. Never change real accounts.
import {spawn} from 'node:child_process';
import {mkdir,mkdtemp,readFile,rm} from 'node:fs/promises';
import {setTimeout as delay} from 'node:timers/promises';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [python, width='1366'] = process.argv.slice(2);
const output=await mkdtemp('build/checks/admin-');
const server=spawn(python,['-I','tests/app/web/server.py','--output',output,'--no-worker'],{stdio:'inherit'});
let browser;
try {
  let origin;
  for(let i=0;i<120 && !origin;i++){
    try { origin=JSON.parse(await readFile(output+'/server.json','utf8')).url; }
    catch { await delay(100); }
  }
  if (!origin) throw Error('APS startup failed');
  browser=await chromium.launch({args:['--disable-dev-shm-usage']});
  const newPage=()=>browser.newPage({viewport:{width:Number(width),height:width==='1366'?768:1080}});
  const admin=await newPage(), member=await newPage();
  const button=(page,name)=>page.getByRole('button',{name,exact:true});
  async function login(page,user,password){
    await page.goto(origin+'/workbench/');
    await expect(button(page,'Войти')).toBeVisible();
    await inspectMenu(page,'.login button');
    if(page===admin)await captureMenu(page,'login');
    await page.getByLabel('Имя пользователя').fill(user);
    await page.getByLabel('Пароль',{exact:true}).fill(password);
    await button(page,'Войти').click();
    await expect(button(page,'Выйти')).toBeVisible();
  }
  await login(admin,'route-owner','bounded-browser-route-password');
  await expect(button(admin,'Администрирование')).toBeVisible();
  await inspectMenu(admin,'.projects > header > button',true);
  await button(admin,'Администрирование').click();
  await button(admin,'Добавить пользователя').click();
  const dialog=admin.getByRole('dialog');
  await dialog.getByLabel('Имя пользователя').fill('physicist');
  await dialog.getByLabel('Новый пароль').fill('initial-test-password');
  await button(dialog,'Создать').click();
  const row=admin.getByRole('row').filter({hasText:'physicist'});
  await expect(row).toBeVisible();
  await login(member,'physicist','initial-test-password');
  await expect(button(member,'Администрирование')).toHaveCount(0);
  await member.getByLabel('Название проекта').fill('Лунный эксперимент');
  const creation=member.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith('/api/v1/projects'));
  await button(member,'Создать проект').click();
  const project=await (await creation).json();
  const base='/api/v1/projects/'+project.project_id;
  async function mutation(page,path,json,method='POST') {
    return page.evaluate(async({path,json,method})=>{
      const auth=await (await fetch('/api/session')).json();
      const response=await fetch(path,{method,headers:{'Content-Type':'application/json','X-CSRF-Token':auth.csrf_token,
        'Idempotency-Key':crypto.randomUUID()},body:JSON.stringify(json)});
      if(!response.ok)throw Error('HTTP '+response.status+' '+path);
      return response.json();
    },{path,json,method});
  }
  await mutation(member,base+'/visibility',{revision:project.revision,version:0},'PUT');
  const copy=await mutation(admin,base+'/forks',{revision:project.revision,title:'Контрольный эксперимент'});
  const branch='/api/v1/projects/'+copy.project_id+'/branches';
  await mutation(admin,branch,{revision:copy.revision,branch_id:'review'});
  await mutation(admin,branch+'/review/configure',{base_revision:copy.revision,
    entity:{type:'DataProduct',name:'receiver',format_id:'observation',data:{example:4}}});
  await inspectMenu(member,'.project-list li[data-project-id] button',true);
  await captureMenu(member,'projects');
  await button(member,'Создать мой вариант').click();
  await expect(button(member,'Конструктор')).toBeVisible();
  await expect(row).toContainText('Лунный эксперимент',{timeout:14000});
  await inspectMenu(admin,'.admin nav button',true);
  await inspectMenu(admin,'.admin .actions button');
  await captureMenu(admin,'admin-users');
  await button(admin,'Проекты').click();
  await button(admin,'Контрольный эксперимент').click();
  const history=admin.getByLabel('Изменения проекта');
  await expect(history).toContainText('Создана копия проекта');
  await expect(history).toContainText('Изменены параметры');
  await expect(history).toContainText('route-owner');
  await captureMenu(admin,'admin-projects');
  if (process.env.APS_SCREENSHOT) {
    await mkdir('build/screenshots',{recursive:true});
    await admin.screenshot({path:'build/screenshots/admin-projects-'+width+'.png'});
  }
  await button(admin.locator('aside'),'Лунный эксперимент').click();
  await expect(history).toContainText('physicist');
  await expect(admin.locator('aside')).toContainText('Контрольный эксперимент');
  await button(admin,'Пользователи').click();
  await button(row,'Переименовать').click();
  await dialog.getByLabel('Имя пользователя').fill('physicist2');
  await button(dialog,'Сохранить').click();
  await expect(row).toContainText('physicist2');
  await button(row,'Сбросить пароль').click();
  await dialog.getByLabel('Новый пароль').fill('replacement-password');
  await button(dialog,'Сохранить').click();
  await expect(dialog).toHaveCount(0);
  await login(member,'physicist2','replacement-password');
  await button(row,'Удалить').click();
  await button(dialog,'Удалить').click();
  await expect(row).toHaveCount(0);
  await member.reload();
  await expect(button(member,'Войти')).toBeVisible();
  console.log('Admin route passed',width);
} finally {
  await browser?.close();
  if(server.exitCode===null){server.kill();await new Promise(r=>server.once('exit',r));}
  await rm(output,{recursive:true,force:true});
}
