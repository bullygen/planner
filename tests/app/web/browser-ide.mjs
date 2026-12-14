// Browser editing with the installed APS API, no gateway, no server terminal.
import {spawn} from 'node:child_process';
import {mkdtemp, readFile, rm} from 'node:fs/promises';
import {resolve, sep} from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';
import {chromium, expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {readJson} from './browser-read.mjs';

const [python, dist] = process.argv.slice(2);
const output = await mkdtemp('build/checks/browser-ide-');
const server = spawn(python, ['-I', 'tests/app/web/server.py', '--output', output, '--no-worker'], {stdio:'inherit'});
let browser;
try {
  let origin;
  for (let i=0; i<120; ++i) {
    if (server.exitCode !== null) throw Error('APS failed to start');
    try { origin = JSON.parse(await readFile(output+'/server.json','utf8')).url; break; }
    catch { await delay(100); }
  }
  if (!origin) throw Error('APS timeout');
  browser = await chromium.launch({args:['--disable-dev-shm-usage']});
  const page = await browser.newPage({viewport:{width:1366,height:768}});
  page.setDefaultTimeout(7000);
  const errors = [];
  page.on('pageerror',error=>errors.push(String(error)));
  await page.addInitScript(()=>Object.defineProperty(crypto,'randomUUID',{value:undefined}));
  if (dist) await page.route(origin+'/workbench/**', route => {
    const path = resolve(dist, new URL(route.request().url()).pathname.slice('/workbench/'.length) || 'index.html');
    return path.startsWith(resolve(dist)+sep) ? route.fulfill({path}) : route.abort();
  });
  const button = name => page.getByRole('button',{name, exact:true});
  const posted = suffix => page.waitForResponse(r => r.request().method()==='POST' && r.url().endsWith(suffix));
  let attempts = 0;
  page.on('request', r => { if (r.url().endsWith('/open')) attempts++; });
  await page.goto(origin+'/workbench/');
  await button('Создать аккаунт').click();
  await page.getByLabel('Имя пользователя').fill('browser-ide');
  await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
  await button('Зарегистрироваться').click();
  await button('Загрузить готовый сценарий').click();
  const creating = posted('/api/v1/projects');
  await page.getByRole('dialog').getByRole('button',{name:/^S02\./}).click();
  const project = await (await creating).json();
  const opening = posted('/workspaces');
  await button('IDE').click();
  const ws = await (await opening).json();
  expect(ws.runtime.state).toBe('NOT_CONFIGURED');
  await expect(page.locator('.hosted-ide')).toContainText('code-server не подключён');
  await expect(page.locator('.hosted-ide .cm-content')).toHaveCount(0);
  await button('Открыть редактор').click();
  await expect(page.locator('.hosted-ide .cm-content, .hosted-ide [role=alert]').first()).toBeVisible();
  expect(attempts).toBe(0);
  const scope = '/api/v1/projects/'+project.project_id;
  const base = scope+'/workspaces/'+ws.id;
  const read = async path => (await readJson(page,base+'/file',{path})).text;
  const editor = page.locator('.hosted-ide .cm-content');
  const edit = async (path, code) => {
    await page.getByLabel('Файл Python').selectOption(path);
    await expect(editor).toHaveAttribute('aria-label',path);
    await editor.focus();
    await page.keyboard.press('Control+a');
    await page.keyboard.insertText(code);
  };
  const initial = await read('world.py');
  expect(initial).toContain('1000.0 * u.Jy');
  const changed = initial.replace('1000.0 * u.Jy','1.8 * u.kJy') + '\n# Комментарий физика\n';
  await edit('world.py',changed);
  const old = await read('main.py');
  await edit('main.py',old+'\n# Первая правка\n');
  await button('Сохранить файлы').click();
  await expect.poll(()=>read('world.py')).toContain('# Комментарий физика');
  expect(await read('main.py')).toContain('# Первая правка');
  await button('Проверить код').click();
  await expect(page.locator('.hosted-ide [role=status]')).toContainText('Проверка пройдена');
  const applying = posted('/apply');
  await button('Применить вычисления').click();
  const result = await (await applying).json();
  expect(result.status).toBe('accepted');
  const branch = await readJson(page,scope+'/branches/'+project.branch_id);
  expect(branch.revision).toBe(result.revision);
  const {bindings} = await readJson(page,scope+'/branches/'+project.branch_id+'/workflow-bindings',
    {object_name:branch.active_workflow,revision:branch.revision});
  const items = branch.project.items;
  const detector = items[bindings.world].data.model_bindings.find(row=>row.object_id==='instrument:radiometer').input_ref;
  const parameters = items[detector].scenario.config.science.radiometer.parameter_registry.parameters;
  expect(parameters.find(p=>p.parameter_id==='sefd').value).toBeCloseTo(1800);
  expect(await read('world.py')).toContain('# Комментарий физика');
  await button('Конструктор').click();
  await expect(page.locator('.world-canvas .react-flow__node[data-id="model:'+detector+'"]')).toBeVisible();
  await page.setViewportSize({width:1920,height:1080});
  await button('IDE').click();
  await button('Открыть редактор').click();
  await edit('main.py', (await read('main.py')) + '\n# Личный черновик\n');
  const {csrf_token} = await readJson(page,'/api/session');
  const otherEdit = await page.request.post(origin+base+'/files',{
    headers:{'X-CSRF-Token':csrf_token,'Idempotency-Key':crypto.randomUUID()},
    data:{version:(await readJson(page,base)).version, changes:{'main.py':(await read('main.py'))+'\n# Вторая вкладка\n'}},
  });
  expect(otherEdit.ok()).toBe(true);
  await button('Сохранить файлы').click();
  await expect(page.locator('.hosted-ide [role=alert]')).toContainText('в другом окне');
  expect(await read('main.py')).toContain('# Вторая вкладка');
  await editor.press('Control+End');
  await expect(editor).toContainText('# Личный черновик');
  const viewer = await browser.newContext();
  const login = await viewer.request.post(origin+'/api/session/login',{
    data:{username:'route-other',password:'bounded-browser-route-password'}});
  expect(login.ok()).toBe(true);
  expect([403,404]).toContain((await viewer.request.get(origin+base+'/file?path=main.py')).status());
  expect(errors).toEqual([]);
  console.log('S02. Проверены world.py и main.py, Git, 1800 Ян, доска, конфликт и права доступа.');
} finally {
  await browser?.close();
  if (server.exitCode===null) { server.kill(); await new Promise(resolve=>server.once('exit',resolve)); }
  await rm(output,{recursive:true,force:true});
}
