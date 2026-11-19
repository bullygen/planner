// Real browser, installed app and planner, existing queue and a child executor.
import { spawn } from 'node:child_process';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [python, destination] = process.argv.slice(2);
if (!python || !destination) throw new Error('usage: node route.mjs INSTALLED_PYTHON FRESH_OUTPUT');
const output = path.resolve(destination);
await mkdir(output, { recursive: true });
const child = spawn(path.resolve(python), ['-I', 'tests/app/web/server.py', '--output', output], { detached: true, stdio: ['ignore', 'pipe', 'pipe'] });
let serverLog = '';
child.stdout.on('data', data => { serverLog += data; });
child.stderr.on('data', data => { serverLog += data; });
let browser;
const problems = [];
const requests = [];
const start = performance.now();
try {
  let url;
  for (let index = 0; index < 100; index++) {
    if (child.exitCode !== null) throw new Error('Server exited: ' + serverLog);
    try {
      url = JSON.parse(await readFile(path.join(output, 'server.json'), 'utf8')).url;
      const response = await fetch(url + '/health'); if (response.ok) break;
    } catch { /* server not listening yet */ }
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  if (!url) throw new Error('Server did not announce a URL');
  browser = await chromium.launch({ headless: true, args: ['--disable-dev-shm-usage'] });
  const context = await browser.newContext({ viewport: { width: 1366, height: 768 } });
  const page = await context.newPage();
  page.setDefaultTimeout(8000);
  page.on('pageerror', error => problems.push(String(error)));
  page.on('console', event => { if (event.type() === 'error' && !event.text().includes('401')) problems.push(event.text()); });
  page.on('response', response => {
    if (response.url().includes('/api/v1/')) requests.push({ url: new URL(response.url()).pathname, status: response.status() });
  });
  try {
    await page.goto(url + '/workbench/');
    await page.getByLabel('Имя пользователя').fill('route-owner');
    await page.getByLabel('Пароль', { exact: true }).fill('bounded-browser-route-password');
    await page.getByRole('button', { name: 'Войти', exact: true }).click();
    await page.getByLabel('Название проекта').fill('Browser route');
    await page.getByRole('button', { name: 'Создать проект', exact: true }).click();
    await page.getByRole('button', { name: 'Создать мой вариант', exact: true }).click();
    await expect(page.getByText('Конструктор', { exact: true })).toBeVisible();
    await page.getByText('Добавить конфигурацию', { exact: true }).click();
    await page.getByLabel('Описание объекта (JSON)').fill(JSON.stringify({ type: 'DataProduct', name: 'input', format_id: 'browser-explicit-input', data: { value: 4 } }));
    await page.getByRole('button', { name: 'Сохранить объект', exact: true }).click();
    await expect(page.getByRole('option', { name: 'input', exact: true })).toBeAttached();
    await page.getByLabel('Объект', { exact: true }).selectOption('input');
    await page.getByRole('button', { name: 'Добавить вход', exact: true }).click();
    await page.getByLabel('Поиск операции').fill('inspect');
    await page.getByRole('button', { name: 'inspect object → object', exact: true }).click();
    await page.getByLabel('Поле объекта', { exact: true }).fill('data');
    await expect(page.locator('.react-flow__node')).toHaveCount(2);
    await page.getByRole('button', { name: 'Сохранить граф', exact: true }).click();
    await expect(page.getByText('Граф сохранён в новой ревизии.', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Запустить', exact: true }).click();
    await expect(page.getByTestId('job-result')).toContainText('"value": 4', { timeout: 20000 });
    const resultPath = requests.findLast(item => item.url.endsWith('/result'))?.url;
    if (!resultPath) throw new Error('No saved result request');
    const result = await (await context.request.get(url + resultPath)).json();
    await expect(page.getByRole('row', { name: /step_1 COMPLETE/ })).toBeVisible();
    const canvasBounds = await page.locator('.canvas').boundingBox();
    for (const node of await page.locator('.react-flow__node').all()) {
      const bounds = await node.boundingBox();
      if (!bounds || bounds.x < canvasBounds.x || bounds.y < canvasBounds.y || bounds.x + bounds.width > canvasBounds.x + canvasBounds.width
        || bounds.y + bounds.height > canvasBounds.y + canvasBounds.height) throw new Error('Graph node is clipped outside its panel');
    }
    if (result.result.data.steps.step_1.output.value.value !== 4) throw new Error('Wrong result');
    const project = result.manifest.provenance.experiment_revision.project_id;
    if (typeof project !== 'string' || !project.startsWith('aps_')) throw new Error('Missing pinned project identity');
    const outsider = await browser.newContext();
    await outsider.request.post(url + '/api/session/login', { data: { username: 'route-other', password: 'bounded-browser-route-password' } });
    const denied = await outsider.request.get(url + '/api/v1/projects/' + project + '/branches/work');
    if (denied.status() !== 404) throw new Error('Foreign project was not denied');
    await outsider.close();
    if (problems.length) throw new Error('Browser errors: ' + problems.join('\n'));
    await page.screenshot({ path: path.join(output, 'result.png'), fullPage: true });
    // Reopen from a cached branch: a draft keeps the exact base revision and IDs.
    await page.getByLabel('Имя версии графа').fill('unsaved_graph_version');
    await page.getByRole('button', { name: 'Проекты', exact: true }).click();
    await page.getByRole('button', { name: 'Открыть рабочую ветвь', exact: true }).click();
    await expect(page.getByLabel('Имя версии графа')).toHaveValue('unsaved_graph_version');
    await expect(page.locator('.react-flow__node')).toHaveCount(2);
    await writeFile(path.join(output, 'result.json'), JSON.stringify(result, null, 2));
    await writeFile(path.join(output, 'report.json'), JSON.stringify({ status: 'PASS', url,
      route: 'browser graph -> revision -> queue -> separate worker -> saved result',
      duration_ms: performance.now() - start, foreign_project_http: denied.status(), browser_errors: problems, requests,
      draft_restored: true,
      scientific_acceptance: false, container_acceptance: false }, null, 2));
  } finally {
    await page.screenshot({ path: path.join(output, 'workbench.png'), fullPage: true });
    await writeFile(path.join(output, 'page.txt'), await page.locator('body').innerText());
    await writeFile(path.join(output, 'browser-errors.json'), JSON.stringify(problems, null, 2));
  }
} finally {
  if (browser) await browser.close();
  try { process.kill(-child.pid, 'SIGTERM'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
  await Promise.race([new Promise(resolve => child.on('exit', resolve)), new Promise(resolve => setTimeout(resolve, 7000))]);
  // The fixture's process group includes its supervisor; close inherited pipes
  // only after the whole fixture has been told to stop.
  try { process.kill(-child.pid, 'SIGKILL'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
  child.stdout.destroy(); child.stderr.destroy();
  await writeFile(path.join(output, 'server.log'), serverLog);
}
