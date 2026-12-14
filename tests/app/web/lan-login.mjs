// Exercise the shipped application with a dark desktop and an expired anonymous session.
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import assert from 'node:assert/strict';

const origin = process.argv[2] ?? 'http://127.0.0.1:8080';
const browser = await chromium.launch({ args: ['--disable-dev-shm-usage'] });
try {
  for (const width of [1366, 1920]) {
    const page = await browser.newPage({colorScheme:'dark', viewport:{width,height:width===1366?768:1080}});
    await page.clock.install();
    let loggedIn = false;
    const session = {user:{username:'Example',user_id:'example',role:'member'}, csrf_token:'fixture'};
    await page.route('**/api/session', route => route.fulfill(loggedIn ? {json:session} : {status:401,json:{}}));
    await page.route('**/api/session/login', route => {loggedIn=true; return route.fulfill({json:session});});
    await page.route('**/api/v1/projects?*', route => route.fulfill({json:[
      {id:'sample',title:'Длинное название наблюдательного эксперимента '.repeat(5),is_owner:true,can_read_inputs:true}
    ]}));
    await page.goto(origin+'/workbench/');
    await page.getByLabel('Имя пользователя').fill('Example');
    const password=page.getByLabel('Пароль',{exact:true});
    await password.fill('incomplete');
    await page.clock.fastForward(31000);
    await page.waitForTimeout(150);
    const stable=await password.evaluate(input => input===document.activeElement && input.value==='incomplete');
    await page.getByLabel('Имя пользователя').fill('Example');
    await password.fill('example-password');
    await page.getByRole('button',{name:'Войти',exact:true}).click();
    const actions=page.locator('.project-list li button');
    await expect(actions).toHaveCount(7);
    const rows=await actions.evaluateAll(buttons => new Set(buttons.map(b=>b.offsetTop)).size);
    console.log({width,stable,rows});
    assert.ok(stable && rows===1);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.close();
  }
} finally { await browser.close(); }
