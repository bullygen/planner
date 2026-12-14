// One named user connects the installed native Codex client from the workbench.
import { spawn, spawnSync } from 'node:child_process';
import { mkdir, readFile, symlink, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [interpreter, executable, destination] = process.argv.slice(2);
const python = path.resolve(interpreter), output = path.resolve(destination);
await mkdir(output, { recursive: true });
const fixtureMode = process.argv.includes('--ollama-fixture');
let provider;
const profiles = path.join(output, 'profiles.json');
if (fixtureMode) {
  provider = spawn(python, ['-I', 'tests/app/server/ollama_fixture.py', profiles], { stdio: 'ignore' });
  let ready = false;
  for (let i = 0; i < 100; i++) {
    if (provider.exitCode !== null) throw new Error('Ollama fixture exited');
    try { JSON.parse(await readFile(profiles, 'utf8')); ready = true; break; } catch { /* Wait for its socket. */ }
    await new Promise(resolve => setTimeout(resolve, 50));
  }
  if (!ready) { provider.kill(); throw new Error('Ollama fixture did not publish its origin'); }
}
const child = spawn(python, ['-I', 'tests/app/web/server.py', '--no-worker', '--output', output],
  { detached: true, stdio: ['ignore', 'ignore', 'pipe'], env: { ...process.env, APS_OLLAMA_PROFILES: fixtureMode ? profiles : '' } });
let browser, serverLog = '', secret;
child.stderr.on('data', bytes => { serverLog += bytes; });
try {
  let url;
  for (let i = 0; i < 120; i++) {
    if (child.exitCode !== null) throw new Error('API startup failed');
    try { url = JSON.parse(await readFile(path.join(output, 'server.json'), 'utf8')).url;
      if ((await fetch(url + '/health')).ok) break;
    } catch { /* Wait for this private API. */ }
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  browser = await chromium.launch({ args: ['--disable-dev-shm-usage','--host-resolver-rules=MAP 192.0.2.1 127.0.0.1'] });
  const context = await browser.newContext({ viewport:{width:1366,height:768}, permissions: ['clipboard-read', 'clipboard-write'] });
  const page = await context.newPage(), errors = [];
  page.on('pageerror', error => errors.push(error.name));
  await page.goto(url + '/workbench/');
  await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль', { exact: true }).fill('bounded-browser-route-password');
  await page.getByRole('button', { name: 'Войти', exact: true }).click();
  await page.getByLabel('Название проекта').fill('MCP access');
  await page.getByRole('button', { name: 'Создать проект', exact: true }).click();
  const desktop = page.getByRole('dialog',{name:'Codex Desktop'});
  const desktopButton = page.getByRole('button',{name:'Codex Desktop',exact:true});
  await expect(desktopButton).toBeVisible();
  await desktopButton.click();
  await expect(desktop.getByLabel('Права Codex')).toHaveValue('read');
  const createDesktop = page.waitForResponse(r=>r.url().endsWith('/api/v1/tokens/desktop')&&r.request().method()==='POST');
  await desktop.getByRole('button',{name:'Создать подключение'}).click();
  const key = await (await createDesktop).json();
  expect(key.scopes).toEqual(['read']);
  expect(key.audience).toBe('aps-desktop-v1');
  await desktop.getByRole('button',{name:'Скопировать настройку'}).click();
  const clipboard = ()=>page.evaluate(()=>navigator.clipboard.readText());
  const config = await clipboard();
  if (!key.token || !config.includes('Bearer '+key.token) || !config.includes(url+'/mcp/desktop/') || !config.includes('[mcp_servers.aps]'))
    throw Error('Wrong Desktop configuration');
  if (await desktop.evaluate((el,token)=>el.outerHTML.includes(token),key.token)) throw Error('Desktop key visible in DOM');
  for(const width of [1920,1366]){
    await page.setViewportSize({width,height:width===1366 ? 768 : 1080});
    const check = await desktop.getByRole('button',{name:'Проверить доступ к MCP'}).boundingBox();
    const firstQuery = await desktop.getByRole('button',{name:'Скопировать первый запрос'}).boundingBox();
    if(firstQuery.x<check.x+check.width+4 && firstQuery.y<check.y+check.height+4)
      throw Error('Adjacent Desktop buttons need a visible gap');
    await page.mouse.move(0,0);
    await page.screenshot({path:path.join(output,'mcp-'+width+'.png')});
  }
  const first = await page.locator('.project-list [data-project-id]').getAttribute('data-project-id');
  const session = await (await context.request.get(url+'/api/session')).json();
  const headers = {'X-CSRF-Token':session.csrf_token};
  const added = await context.request.post(url+'/api/v1/projects',{headers,data:{title:'Second chat'}});
  expect(added.ok()).toBe(true);
  const second = (await added.json()).project_id;
  const desktopClient = spawnSync(python,['-I','tests/app/mcp/codex_client.py',path.resolve(executable)],{
    encoding:'utf8',timeout:25000,
    input:JSON.stringify({desktop:true,token:key.token,configuration:config,endpoint:url+'/mcp/desktop/',projects:[first,second]})});
  if(desktopClient.status!==0) throw Error(('Desktop client: '+desktopClient.stderr).replaceAll(key.token,'[redacted]'));
  expect((await context.request.delete(url+'/api/v1/projects/'+second,{headers})).ok()).toBe(true);
  await desktop.getByText('Настроить через Add server',{exact:true}).click();
  await desktop.getByRole('button',{name:'Скопировать адрес'}).click();
  if ((await clipboard())!==url+'/mcp/desktop/') throw Error('Wrong Desktop address');
  await desktop.getByRole('button',{name:'Скопировать заголовок'}).click();
  if ((await clipboard())!=='Bearer '+key.token) throw Error('Wrong Desktop header');
  await desktop.getByRole('button',{name:'Проверить доступ к MCP'}).click();
  await expect(desktop.getByRole('status')).toContainText('Браузер получил список проектов');
  await desktop.getByRole('button',{name:'Скопировать первый запрос'}).click();
  const desktopPrompt = await clipboard();
  if (!desktopPrompt.includes('list_projects') || desktopPrompt.includes(key.token)) throw Error('Wrong Desktop prompt');
  if ((await page.evaluate(()=>JSON.stringify([localStorage,sessionStorage]))).includes(key.token)) throw Error('Persisted key');
  await page.reload();
  await desktopButton.click();
  await expect(desktop.getByRole('button',{name:'Отозвать доступ'})).toBeVisible();
  await expect(desktop.getByRole('button',{name:'Скопировать настройку'})).toHaveCount(0);
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'Создать мой вариант', exact: true }).click();
  const tab = page.getByRole('tab', { name: 'Агент', exact: true });
  const panel = page.getByRole('tabpanel', { name: 'Агент', exact: true });
  await tab.click();
  await expect(panel.getByLabel('Способ подключения')).toHaveValue('desktop');
  await expect(panel.getByRole('combobox',{name:'Терминал',exact:true})).toHaveCount(0);
  await panel.getByRole('button',{name:'Отозвать доступ'}).click();
  await expect(panel.getByRole('status')).toHaveText('Доступ отозван.');
  await panel.getByLabel('Способ подключения').selectOption('external');
  await expect(panel.getByRole('combobox',{name:'Терминал',exact:true})).toHaveValue('bash');
  await panel.getByLabel('Доступ к проекту').selectOption('custom');
  await panel.getByLabel('Редактировать', { exact: true }).check();
  const created = page.waitForResponse(r => r.url().endsWith('/api/v1/tokens') && r.request().method() === 'POST');
  await panel.getByRole('button', { name: 'Создать токен клиента' }).click();
  const granted = await (await created).json(); secret = granted.token;
  if (!secret || granted.audience !== 'aps-mcp-v1' || granted.scopes.sort().join(',') !== 'edit,read') throw new Error('Wrong grant');
  await expect(panel.getByRole('button',{name:'Скопировать команду',exact:true})).toBeVisible();
  if(await panel.evaluate((node,secret)=>node.outerHTML.includes(secret),secret))throw Error('CLI secret visible');
  const checks=[];
  page.on('request',req=>{if(req.url().endsWith('/mcp/') && req.method()==='POST') checks.push(req.postDataJSON());});
  await panel.getByRole('button', { name: 'Проверить доступ к MCP' }).click();
  await expect(panel.getByRole('status')).toContainText('Браузер прочитал ветвь work');
  expect(checks.map(r=>r.method)).toEqual(['initialize','notifications/initialized','tools/list','tools/call']);
  expect(checks.at(-1).params.name).toBe('inspect_project');
  expect(checks.at(-1).params.arguments.branch_id).toBe('work');
  await panel.getByRole('button',{name:'Скопировать команду',exact:true}).click();
  const command=await page.evaluate(()=>navigator.clipboard.readText());
  if(command.includes(secret)||!command.includes('read -rs')||!command.includes('codex -c'))throw Error('Unsafe or missing Codex command');
  const bin=path.join(output,'cli');
  await mkdir(bin,{recursive:true});
  await symlink(path.resolve(executable),path.join(bin,'codex'));
  const probeCli=spawnSync('bash',['-c',command+' mcp get aps --json'],{encoding:'utf8',input:'fake-only\n',
    env:{PATH:bin+':'+process.env.PATH,HOME:bin,CODEX_HOME:bin},timeout:8000});
  expect(probeCli.status).toBe(0);
  const parsed=JSON.parse(probeCli.stdout);
  expect(parsed.transport.url).toBe(url+'/mcp/');
  expect(parsed.transport.bearer_token_env_var).toBe('APS_MCP_TOKEN');
  await panel.getByRole('button',{name:'Скопировать первый запрос'}).click();
  const prompt=await page.evaluate(()=>navigator.clipboard.readText());
  if(prompt.includes(secret)||!prompt.includes('work')||!prompt.includes('inspect_project'))throw Error('Missing active branch');
  await panel.getByRole('combobox',{name:'Терминал',exact:true}).selectOption('powershell');
  await panel.getByRole('button',{name:'Скопировать команду',exact:true}).click();
  const powershell=await page.evaluate(()=>navigator.clipboard.readText());
  if(powershell.includes(secret)||!powershell.includes('Read-Host')||!powershell.includes('-AsSecureString'))throw Error('Unsafe PowerShell command');
  await panel.getByText('Ручная настройка',{exact:true}).click();
  await panel.getByRole('button', { name: 'Скопировать настройку Codex' }).click();
  const configuration = await page.evaluate(() => navigator.clipboard.readText());
  if (configuration.includes(secret)) throw new Error('Credential in configuration');
  await panel.getByText('Контекст проекта', { exact: true }).click();
  await panel.getByRole('button', { name: 'Скопировать контекст' }).click();
  const selected = await page.evaluate(async () => JSON.parse(await navigator.clipboard.readText()));
  if (selected.project_id !== granted.project_id || selected.branch_id !== 'work' || selected.space !== 'constructor') throw new Error('Wrong selected project');
  const native = spawn(python, ['-I', 'tests/app/mcp/codex_client.py', path.resolve(executable)], { stdio: ['pipe', 'pipe', 'pipe'] });
  let identity = '', error = '';
  native.stdout.on('data', bytes => { identity += bytes; }); native.stderr.on('data', bytes => { error += bytes; });
  native.stdin.end(JSON.stringify({ configuration, token: secret, endpoint: url + '/mcp/', project_id: selected.project_id,
    branch: selected.branch_id, revision: selected.revision }));
  if (await new Promise(resolve => native.on('close', resolve))) throw new Error(error.replaceAll(secret, '[redacted]'));
  await page.getByRole('button', { name: 'Документация', exact: true }).click();
  await page.getByRole('button', { name: 'Туториалы planner', exact: true }).click();
  await expect(panel.locator('pre')).toContainText('docs/planner/TUTORIALS.md');
  await page.getByRole('button', { name: 'IDE', exact: true }).click();
  await expect(panel.locator('pre')).toContainText('"space": "code"');
  await panel.getByLabel('Способ подключения').selectOption('external');
  await panel.getByRole('combobox', { name: /^Внешний клиент/ }).selectOption('Claude Code');
  await expect(panel.getByLabel('APS_MCP_TOKEN', { exact: true })).toHaveCount(0);
  const manual = panel.getByRole('button', { name: 'Скопировать настройку Claude Code' });
  if(!await manual.isVisible())await panel.getByText('Ручная настройка',{exact:true}).click();
  await panel.getByRole('button', { name: 'Скопировать настройку Claude Code' }).click();
  const claude = await page.evaluate(async () => JSON.parse(await navigator.clipboard.readText()));
  if (claude.mcpServers.aps.headers.Authorization !== 'Bearer ${APS_MCP_TOKEN}' || claude.mcpServers.aps.url !== url + '/mcp/') throw new Error('Unexpected Claude configuration');
  await panel.getByRole('button', { name: 'Отозвать доступ', exact:true }).click();
  await expect(panel.getByRole('status')).toHaveText('Токен отозван.');
  const probe = await fetch(url + '/mcp/', { method: 'POST', headers: { Authorization: 'Bearer ' + secret,
    'Content-Type': 'application/json', Accept: 'application/json, text/event-stream' },
    body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/list' }) });
  if (probe.status !== 401) throw new Error('Revoked credential still accepted');
  if ((await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))).includes(secret) || errors.length) throw new Error('Browser acceptance failed');
  await panel.getByLabel('Способ подключения').selectOption('ollama');
  let toolReport, chatReport;
  if (fixtureMode) {
    if (await panel.getByLabel('Сервер Ollama').isVisible()) await panel.getByLabel('Сервер Ollama').selectOption('lab');
    await panel.getByLabel('Модель Ollama').selectOption('test:small');
    const completed = page.waitForResponse(r => r.url().endsWith('/agents/ollama/lab/check'));
    await panel.getByText('Проверка подключения', { exact: true }).click();
    await panel.getByRole('button', { name: 'Проверить вызов инструмента' }).click();
    toolReport = await (await completed).json();
    if (toolReport.status !== 'VERIFIED_TOOL_ROUNDTRIP' || toolReport.calls.length !== 2) throw new Error('Provider probe failed');
    await expect(panel.getByRole('status')).toContainText('Содержимое проверено');
    const download = page.waitForEvent('download');
    await panel.getByRole('button', { name: 'Скачать протокол проверки' }).click();
    await (await download).saveAs(path.join(output, 'ollama-check.json'));
    const exported = JSON.parse(await readFile(path.join(output, 'ollama-check.json'), 'utf8'));
    if (exported.tool.sha256 !== toolReport.tool.sha256 || exported.format_id !== 'aps-ollama-tool-check-1.0') throw new Error('Wrong exported check');
    await panel.getByText('Новый диалог', { exact: true }).click();
    await panel.getByRole('button', { name: 'Начать диалог', exact: true }).click();
    const question = 'Какой SHA-256 у списка туториалов?';
    await panel.getByLabel('Вопрос модели').fill(question);
    const writes = [];
    await page.route('**/agents/chats/*/turns', async route => {
      if (route.request().method() !== 'POST') return route.continue();
      writes.push({ key: route.request().headers()['idempotency-key'], body: route.request().postDataJSON() });
      if (writes.length > 1) return route.continue();
      const reply = await route.fetch();
      if (!reply.ok()) throw new Error('Initial chat question failed');
      await route.abort();
    });
    await panel.getByRole('button', { name: 'Отправить', exact: true }).click();
    const retry = panel.getByRole('button', { name: 'Повторить неподтверждённый запрос' });
    await expect(retry).toBeVisible();
    await panel.getByLabel('Вопрос модели').fill('Следующий вопрос');
    const recovered = page.waitForResponse(r => r.url().endsWith('/turns') && r.request().method() === 'POST');
    await retry.click();
    const chat = await (await recovered).json();
    if (JSON.stringify(writes[0]) !== JSON.stringify(writes[1]) || chat.turns.length !== 1) throw new Error('Chat replay changed the original intent');
    const turn = chat.turns[0];
    if (turn.status !== 'COMPLETE' || turn.context.space !== 'code' || turn.prompt !== question ||
        turn.tools[0].tool !== 'read_document' || turn.answer !== toolReport.tool.sha256) throw new Error('Lost persisted context/tool result');
    await expect(panel.getByLabel('Вопрос модели')).toHaveValue('Следующий вопрос');
    await page.unroute('**/agents/chats/*/turns');
    await tab.click(); await tab.click();
    await panel.getByLabel('Способ подключения').selectOption('ollama');
    await expect(panel.locator('.chat-reply')).toHaveText(turn.answer);
    await panel.getByRole('button', { name: 'Закрыть диалог' }).click();
    await expect(panel.getByLabel('Вопрос модели')).toHaveCount(0);
    chatReport = { id: chat.id, turn_id: turn.id, context: turn.context, calls: turn.tools, usage: turn.usage,
      answer_sha256: turn.answer, request_count: writes.length, accepted_turns: chat.turns.length };
  } else await expect(panel).toContainText('Администратор ещё не настроил LAN-профиль');
  await page.screenshot({ path: path.join(output, 'agent-panel.png') });
  // An HTTP origin on the LAN has no Clipboard API. Use the actual keyboard clipboard.
  const lan = await browser.newPage({viewport:{width:1920,height:1080}});
  const root=url.replace('127.0.0.1','192.0.2.1');
  lan.on('pageerror',error=>errors.push(error.name));
  await lan.goto(root+'/workbench/');
  expect(await lan.evaluate(()=>!!navigator.clipboard)).toBe(false);
  await lan.getByLabel('Имя пользователя').fill('route-owner');
  await lan.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
  await lan.getByRole('button',{name:'Войти',exact:true}).click();
  await lan.getByRole('button',{name:'Codex Desktop',exact:true}).click();
  const dialog=lan.getByRole('dialog',{name:'Codex Desktop'});
  await dialog.getByLabel('Права Codex').selectOption('all');
  const post=lan.waitForResponse(r=>r.url().endsWith('/api/v1/tokens/desktop')&&r.request().method()==='POST');
  await dialog.getByRole('button',{name:'Создать подключение'}).click();
  const linked=await (await post).json();
  expect(linked.scopes.sort()).toEqual(['docs.edit','edit','fork','fork.project','read','run']);
  await dialog.getByRole('button',{name:'Скопировать настройку'}).click();
  await dialog.evaluate(el=>{const box=document.createElement('textarea');box.id='desktop-paste';el.appendChild(box);});
  const box=dialog.locator('#desktop-paste');
  await box.press('Control+v');
  const lanConfig=await box.inputValue();
  await box.evaluate(el=>el.remove());
  if(!lanConfig.includes('Bearer '+linked.token)||!lanConfig.includes(root+'/mcp/desktop/')) throw Error('Desktop clipboard on LAN');
  await dialog.getByRole('button',{name:'Отозвать доступ'}).click();
  await expect(dialog.getByRole('status')).toHaveText('Доступ отозван.');
  await lan.keyboard.press('Escape');
  await lan.getByLabel('Рабочая ветвь').fill('work');
  await lan.getByRole('button',{name:'Открыть рабочую ветвь',exact:true}).click();
  await lan.getByRole('button',{name:'IDE',exact:true}).click();
  await lan.getByRole('tab',{name:'Агент',exact:true}).click();
  const access=lan.getByRole('tabpanel',{name:'Агент',exact:true});
  await expect(access.getByLabel('Способ подключения')).toHaveValue('desktop');
  await access.getByLabel('Способ подключения').selectOption('external');
  await access.getByRole('combobox',{name:'Внешний клиент'}).selectOption('Claude Code');
  await access.getByLabel('Доступ к проекту').selectOption('all');
  await access.getByRole('combobox',{name:'Терминал',exact:true}).selectOption('bash');
  const issued=lan.waitForResponse(r=>r.url().endsWith('/api/v1/tokens')&&r.request().method()==='POST');
  await access.getByRole('button',{name:'Создать токен клиента'}).click();
  const grant=await (await issued).json();
  expect(grant.scopes.sort()).toEqual(['docs.edit','edit','fork','fork.project','read','run']);
  await lan.evaluate(()=>{const box=document.createElement('textarea');box.id='paste-test';document.body.appendChild(box);});
  const paste=async label=>{
    await access.getByRole('button',{name:label,exact:true}).click();
    const box=lan.locator('#paste-test');
    await box.fill('');await box.press('Control+v');
    return box.inputValue();
  };
  const launch=await paste('Скопировать команду');
  if(launch.includes(grant.token)||!launch.includes('claude --mcp-config')||!launch.includes(root+'/mcp/'))throw Error('Wrong LAN command');
  await access.getByRole('combobox',{name:'Терминал',exact:true}).selectOption('powershell');
  const win=await paste('Скопировать команду');
  if(win.includes(grant.token)||!win.includes('claude --mcp-config')||!win.includes('-AsSecureString'))throw Error('Unsafe Claude command');
  if(await paste('Скопировать токен')!==grant.token)throw Error('Could not copy the LAN token');
  await access.getByText('Контекст проекта',{exact:true}).click();
  const data=await paste('Скопировать контекст');
  if(data.includes(grant.token)||JSON.parse(data).branch_id!=='work')throw Error('Could not copy LAN context');
  await access.getByRole('button',{name:'Проверить доступ к MCP'}).click();
  await expect(access.getByRole('status')).toContainText('Браузер прочитал ветвь work');
  await access.getByLabel('Срок токена').selectOption('600');
  await expect(access.getByLabel('APS_MCP_TOKEN',{exact:true})).toHaveCount(0);
  await access.getByRole('button',{name:'Отозвать доступ',exact:true}).click();
  await expect(access.getByRole('status')).toHaveText('Токен отозван.');
  await access.getByRole('button',{name:'Создать токен клиента'}).click();
  await expect(access.getByRole('button',{name:'Скопировать токен'})).toBeVisible();
  await lan.getByRole('button',{name:'Сменить проект',exact:true}).click();
  await lan.getByLabel('Название проекта').fill('Second MCP project');
  await lan.getByRole('button',{name:'Создать проект',exact:true}).click();
  await lan.getByRole('listitem').filter({hasText:'Second MCP project'}).getByRole('button',{name:'Создать мой вариант',exact:true}).click();
  await lan.getByRole('tab',{name:'Агент',exact:true}).click();
  await access.getByLabel('Способ подключения').selectOption('external');
  await expect(access.getByLabel('Доступ к проекту')).toHaveValue('read');
  await expect(access.getByRole('button',{name:'Отозвать доступ',exact:true})).toHaveCount(0);
  await expect(access.getByRole('button',{name:'Скопировать токен'})).toHaveCount(0);
  expect(errors).toEqual([]);
  await lan.close();
  await writeFile(path.join(output, 'report.json'), JSON.stringify({ status: 'PASS', native: JSON.parse(identity), selected,
    scopes: granted.scopes, revoked_status: probe.status, claude_configuration_checked: true, claude_client_run: false, ollama_protocol_fixture: fixtureMode, ollama_live_model: false, toolReport, chatReport,
    browser: browser.version(), errors }, null, 2));
} finally {
  if (browser) await browser.close();
  if (provider) provider.kill();
  try { process.kill(-child.pid, 'SIGTERM'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
  if (child.exitCode === null) await Promise.race([new Promise(resolve => child.once('close', resolve)), new Promise(resolve => setTimeout(resolve, 2000))]);
  if (child.exitCode === null && child.signalCode === null) { try { process.kill(-child.pid, 'SIGKILL'); } catch {} }
  await writeFile(path.join(output, 'api.log'), secret ? serverLog.replaceAll(secret, '[redacted]') : serverLog);
}
