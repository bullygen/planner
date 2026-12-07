// One named user connects the installed native Codex client from the workbench.
import { spawn } from 'node:child_process';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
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
  browser = await chromium.launch({ args: ['--disable-dev-shm-usage'] });
  const context = await browser.newContext({ permissions: ['clipboard-read', 'clipboard-write'] });
  const page = await context.newPage(), errors = [];
  page.on('pageerror', error => errors.push(error.name));
  await page.goto(url + '/workbench/');
  await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль', { exact: true }).fill('bounded-browser-route-password');
  await page.getByRole('button', { name: 'Войти', exact: true }).click();
  await page.getByLabel('Название проекта').fill('MCP access');
  await page.getByRole('button', { name: 'Создать проект', exact: true }).click();
  await page.getByRole('button', { name: 'Создать мой вариант', exact: true }).click();
  const tab = page.getByRole('tab', { name: 'Агент', exact: true });
  const panel = page.getByRole('tabpanel', { name: 'Агент', exact: true });
  await tab.click();
  await panel.getByLabel('Редактировать', { exact: true }).check();
  const created = page.waitForResponse(r => r.url().endsWith('/api/v1/tokens') && r.request().method() === 'POST');
  await panel.getByRole('button', { name: 'Создать токен клиента' }).click();
  const granted = await (await created).json(); secret = granted.token;
  if (!secret || granted.audience !== 'aps-mcp-v1' || granted.scopes.sort().join(',') !== 'edit,read') throw new Error('Wrong grant');
  await panel.getByRole('button', { name: 'Проверить доступ к MCP' }).click();
  await expect(panel.getByRole('status')).toContainText('Браузер подключился к APS MCP');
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
  await panel.getByText('Настроить внешний клиент', { exact: true }).click();
  await panel.getByRole('combobox', { name: /^Внешний клиент/ }).selectOption('Claude Code');
  await expect(panel.getByLabel('APS_MCP_TOKEN', { exact: true })).toHaveCount(0);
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
