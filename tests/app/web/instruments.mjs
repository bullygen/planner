// Installed planner + separately installed instrument provider + the ordinary app queue.
import { spawn } from 'node:child_process';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [python, fixture, destination, galleryFlag] = process.argv.slice(2);
const gallery = galleryFlag === '--gallery';
const goalStudy = process.argv.includes('--goals');
const twinStudy = process.argv.includes('--twins');
if (!python || !fixture || !destination) throw new Error('usage: instruments.mjs INSTALLED_PYTHON FIXTURE FRESH_OUTPUT');
const output = path.resolve(destination), inputs = JSON.parse(await readFile(fixture, 'utf8'));
await mkdir(output, { recursive: true });
const child = spawn(path.resolve(python), ['-I', 'tests/app/web/server.py', '--output', output, '--run-options'],
  { detached: true, stdio: ['ignore', 'pipe', 'pipe'] });
let serverLog = '', browser, resultPath;
child.stdout.on('data', data => { serverLog += data; });
child.stderr.on('data', data => { serverLog += data; });
const errors = [], requests = [], started = performance.now();
try {
  let url;
  for (let index = 0; index < 120; index++) {
    if (child.exitCode !== null) throw new Error('Server exited: ' + serverLog);
    try {
      url = JSON.parse(await readFile(path.join(output, 'server.json'), 'utf8')).url;
      if ((await fetch(url + '/health')).ok) break;
    } catch { /* Wait for this fixture's actual listener. */ }
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  if (!url) throw new Error('Server did not announce a URL');
  browser = await chromium.launch({ headless: true, args: ['--disable-dev-shm-usage'] });
  const context = await browser.newContext({ viewport: gallery ? { width: 1366, height: 768 } : { width: 1440, height: 900 } });
  const page = await context.newPage();
  page.setDefaultTimeout(10000);
  page.on('pageerror', error => errors.push(String(error)));
  page.on('response', response => {
    if (response.url().includes('/api/v1/')) requests.push({ url: new URL(response.url()).pathname, status: response.status() });
    if (response.url().endsWith('/result')) resultPath = new URL(response.url()).pathname;
  });
  try {
    await page.goto(url + (twinStudy ? '/' : '/workbench/'));
    if (twinStudy) await expect(page).toHaveURL(url + '/workbench/');
    await page.getByLabel('Имя пользователя').fill('route-owner');
    await page.getByLabel('Пароль', { exact: true }).fill('bounded-browser-route-password');
    await page.getByRole('button', { name: 'Войти', exact: true }).click();
    await page.getByLabel('Название проекта').fill('Отдельные приборы');
    const created = page.waitForResponse(response => response.url().endsWith('/api/v1/projects') && response.request().method() === 'POST');
    await page.getByRole('button', { name: 'Создать проект', exact: true }).click();
    const initial = await (await created).json();
    const session = await (await context.request.get(url + '/api/session')).json();
    const headers = { 'X-CSRF-Token': session.csrf_token };
    const projectURL = url + '/api/v1/projects/' + initial.project_id;
    const fork = await context.request.post(projectURL + '/branches', { headers, data: { revision: initial.revision, branch_id: 'work' } });
    if (!fork.ok()) throw new Error(await fork.text());
    let revision = initial.revision;
    // The fixture is an open user program, loaded before the editor captures its base revision.
    const many = structuredClone(inputs.world);
    many.name = 'many-goals';
    many.data.observations = Array.from({ length: 1000 }, (_, index) => ({ ...structuredClone(inputs.world.data.observations[0]), id: 'goal-' + String(index).padStart(5, '0') }));
    for (const entity of [inputs.source, inputs.world, inputs.pipeline, ...(goalStudy ? [many] : [])]) {
      const saved = await context.request.post(projectURL + '/branches/work/configure', { headers, data: { base_revision: revision, entity } });
      if (!saved.ok()) throw new Error(await saved.text());
      revision = (await saved.json()).revision;
    }
    await page.getByRole('button', { name: 'Открыть рабочую ветвь', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Конструктор', exact: true })).toBeVisible({ timeout: 15000 });
    await page.getByRole('tab', { name: 'Объекты', exact: true }).click();
    await page.locator('.object-list').getByRole('button', { name: inputs.pipeline.name + ' PipelineDefinition', exact: true }).click();
    await page.getByLabel('Объект', { exact: true }).selectOption(inputs.world.name);
    await page.getByLabel('Имя входа', { exact: true }).fill('world');
    await page.getByRole('button', { name: 'Добавить вход', exact: true }).click();
    await page.getByRole('button', { name: 'Мир и модели', exact: true }).click();
    await page.getByLabel('Сохранённый состав', { exact: true }).selectOption(inputs.world.name);
    await page.getByRole('tab', { name: 'Объекты', exact: true }).click();
    await expect(page.locator('.world-node-component')).toHaveCount(3);
    await expect(page.locator('.react-flow__node[data-id="component:target"]')).toHaveCount(0);
    await expect(page.locator('.world-node-model')).toHaveCount(1);
    await expect(page.locator('.world-node-instrument_model')).toHaveCount(2);
    await expect(page.locator('.world-edge-measurement')).toHaveCount(2);
    await expect(page.locator('.window-panel:visible')).toHaveCount(0);
    const zoomIcons = await page.locator('.react-flow__controls-button svg').evaluateAll(nodes => nodes.map(node => node.getBoundingClientRect().width));
    if (!zoomIcons.length || zoomIcons.some(width => width < 12)) throw new Error('Zoom icons collapsed under button padding');
    await page.screenshot({ path: path.join(output, 'world.png'), fullPage: true });
    if (twinStudy) {
      await page.locator('.react-flow__node[data-id="model:' + inputs.source.name + '"]').click();
      const connection = page.locator('#edge-inspector').getByRole('note', { name: 'Подключение цифрового двойника' });
      await expect(connection).toContainText('Внешний цифровой двойник динамики');
      await expect(connection).toContainText('общей кинематики planner');
      await page.screenshot({ path: path.join(output, 'antenna-twin.png'), fullPage: true });
      await page.getByRole('button', { name: 'Скрыть панель: Настройки', exact: true }).click();
    }
    await page.locator('.react-flow__node[data-id="instrument-model:receiver_a"]').click();
    await expect(page.locator('#edge-inspector')).toContainText('example-mounted-radiometer');
    await expect(page.locator('#edge-inspector')).toContainText('carrier-and-instruments');
    if (gallery) await page.screenshot({ path: path.join(output, 'instrument-inspector.png'), fullPage: true });
    await page.getByRole('button', { name: 'Скрыть панель: Настройки', exact: true }).click();
    await page.locator('.react-flow__node[data-id="calculation:measure_a"]').click();
    await page.getByLabel('Seed реализации измерений', { exact: false }).fill('19');
    await page.getByLabel('Имя версии графа', { exact: true }).fill('instruments-edited');
    const saved = page.waitForResponse(response => response.url().endsWith('/configure') && response.request().method() === 'POST');
    await page.getByRole('button', { name: 'Сохранить граф', exact: true }).click();
    const savedResponse = await saved;
    if (!savedResponse.ok()) throw new Error(await savedResponse.text());
    await expect(page.locator('.status-strip')).toContainText('Граф сохранён');
    const accepted = await (await context.request.get(projectURL + '/branches/work')).json();
    if (accepted.project.items['instruments-edited'].steps.measure_a.seed !== 19) throw new Error('Inspector edit was not saved');
    if (accepted.project.items[inputs.pipeline.name].steps.measure_a.seed !== 17) throw new Error('Original graph was overwritten');
    if (gallery) {
      await page.getByRole('button', { name: 'Скрыть панель: Настройки', exact: true }).click();
      await page.getByRole('button', { name: 'Вычисления', exact: true }).click();
      await expect(page.locator('.canvas[aria-label="Схема вычислений"]')).toBeVisible();
      await page.locator('.react-flow__controls-fitview').click();
      await page.screenshot({ path: path.join(output, 'pipeline.png'), fullPage: true });
    }
    await page.getByRole('button', { name: 'Запустить', exact: true }).click();
    await expect(page.getByTestId('job-result')).toBeVisible({ timeout: 25000 });
    if (!resultPath) throw new Error('No saved worker result');
    const result = await (await context.request.get(url + resultPath)).json();
    for (const id of Object.keys(inputs.pipeline.steps)) if (result.result.data.steps[id].status !== 'COMPLETE') throw new Error('Step failed: ' + id);
    await writeFile(path.join(output, 'result.json'), JSON.stringify(result, null, 2));
    await page.screenshot({ path: path.join(output, 'execution.png'), fullPage: true });
    if (gallery) {
      await page.getByRole('button', { name: 'Код', exact: true }).click();
      await page.getByText('Просмотр принятой декларации графа', { exact: true }).click();
      await expect(page.getByRole('textbox', { name: 'workflow.py', exact: true })).toHaveValue(/PipelineDefinition/);
      await page.screenshot({ path: path.join(output, 'code.png'), fullPage: true });
      await page.getByRole('button', { name: 'Знания', exact: true }).click();
      await page.getByRole('button', { name: 'Туториалы planner', exact: true }).click();
      await page.getByRole('link', { name: /19\. Одна динамическая антенна/ }).click();
      await expect(page.getByTestId('reference-code')).toContainText('attach_observing_instrument');
      await page.screenshot({ path: path.join(output, 'knowledge.png'), fullPage: true });
    }
    if (twinStudy) {
      const before = await (await context.request.get(projectURL + '/branches/work')).json();
      const hideExecution = page.getByRole('button', { name: 'Скрыть панель: Выполнение', exact: true });
      if (await hideExecution.isVisible()) await hideExecution.click();
      await page.getByRole('tab', { name: 'Объекты', exact: true }).click();
      await page.getByText('Добавить конфигурацию', { exact: true }).click();
      await page.getByLabel('Форма конфигурации').selectOption('input:spacecraft_model');
      await page.locator('#edge-palette .module-panel > summary').click();
      const connection = page.locator('#edge-palette').getByRole('note', { name: 'Подключение цифрового двойника' });
      await connection.scrollIntoViewIfNeeded();
      await expect(connection).toContainText('L2 ↔ внешний двойник');
      await page.screenshot({ path: path.join(output, 'spacecraft-twin.png'), fullPage: true });
      const after = await (await context.request.get(projectURL + '/branches/work')).json();
      if (before.revision !== after.revision) throw new Error('Opening the twin menu changed the accepted project');
    }
    if (goalStudy) {
      await page.getByRole('button', { name: 'Конструктор', exact: true }).click();
      await page.getByRole('button', { name: 'Мир и модели', exact: true }).click();
      await page.getByRole('tab', { name: 'Объекты', exact: true }).click();
      await page.getByLabel('Сохранённый состав', { exact: true }).selectOption('many-goals');
      await page.getByRole('tab', { name: 'Объекты', exact: true }).click();
      await expect(page.locator('.world-node-goals')).toHaveCount(1);
      await expect(page.locator('.world-node-goals')).toContainText('Задания: 1000 · Источники: 1');
      await page.locator('.react-flow__node[data-id="goal-collection"]').click();
      const table = page.getByRole('dialog', { name: 'Программа действий', exact: true });
      await expect(table.locator('tbody tr')).toHaveCount(50);
      await page.screenshot({ path: path.join(output, 'goals-table.png'), fullPage: true });
      await table.getByRole('button', { name: 'Источник target', exact: true }).first().click();
      await expect(table.getByRole('tab', { name: 'Источники', exact: true })).toHaveAttribute('aria-selected', 'true');
      await expect(table.locator('tbody tr')).toHaveCount(1);
      await expect(table.locator('tbody')).toContainText('source:target');
      await expect(table.getByRole('button', { name: 'Задания источника target', exact: true })).toHaveText('1000');
      await page.screenshot({ path: path.join(output, 'program-sources.png'), fullPage: true });
      await table.getByRole('button', { name: 'Задания источника target', exact: true }).click();
      await expect(table.getByRole('tab', { name: 'Задания', exact: true })).toHaveAttribute('aria-selected', 'true');
      await table.getByRole('button', { name: 'Снять фильтр источника: target', exact: true }).click();
      await table.getByRole('button', { name: 'Следующие 50', exact: true }).click();
      await expect(table.getByRole('button', { name: 'Открыть цель goal-00050', exact: true })).toBeVisible();
      await table.getByLabel('Поиск целей', { exact: true }).fill('goal-00999');
      await expect(table.locator('tbody tr')).toHaveCount(1);
      await table.getByRole('button', { name: 'Открыть цель goal-00999', exact: true }).click();
      await table.locator('input[id$="_duration_s"]').fill('22');
      await page.screenshot({ path: path.join(output, 'goal-details.png'), fullPage: true });
      const downloadEvent = page.waitForEvent('download');
      await table.getByRole('button', { name: 'Скачать выбранную таблицу JSON', exact: true }).click();
      await (await downloadEvent).saveAs(path.join(output, 'filtered-goals.json'));
      const exported = JSON.parse(await readFile(path.join(output, 'filtered-goals.json'), 'utf8'));
      if (exported.rows.length !== 1 || exported.rows[0].value.duration_s !== 22) throw new Error('Filtered export lost the row edit');
      await page.keyboard.press('Escape');
      await expect(table).toHaveCount(0);
      const publishing = page.waitForResponse(response => response.url().endsWith('/configure') && response.request().method() === 'POST');
      await page.getByRole('button', { name: 'Сохранить мир', exact: true }).click();
      if (!(await publishing).ok()) throw new Error('Edited collection was not published');
      const state = await (await context.request.get(projectURL + '/branches/work')).json();
      if (state.project.items['many-goals'].data.observations[999].duration_s !== 20
          || state.project.items['many-goals_copy'].data.observations[999].duration_s !== 22) throw new Error('Collection publication changed original or lost new value');
      if (!state.project.items['many-goals_copy'].data.components.some(row => row.id === 'target')
          || !state.project.items['many-goals_copy'].data.model_bindings.some(row => row.component_id === 'target' && row.object_id === 'source:target')) throw new Error('Hiding a catalog node changed its canonical source');
      await page.screenshot({ path: path.join(output, 'goals-world.png'), fullPage: true });
    }
    if (errors.length) throw new Error(errors.join('\n'));
    await writeFile(path.join(output, 'report.json'), JSON.stringify({ status: 'PASS', browser: browser.version(),
      duration_ms: performance.now() - started, source_revision: revision, accepted_revision: accepted.revision,
      project_id: initial.project_id, errors, requests, viewport: page.viewportSize(), gallery, goalStudy, twinStudy,
      scientific_acceptance: false, target_acceptance: false }, null, 2));
  } finally {
    await page.screenshot({ path: path.join(output, 'last.png'), fullPage: true });
    await writeFile(path.join(output, 'page.txt'), await page.locator('body').innerText());
  }
} finally {
  if (browser) await browser.close();
  try { process.kill(-child.pid, 'SIGTERM'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
  await Promise.race([new Promise(resolve => child.on('exit', resolve)), new Promise(resolve => setTimeout(resolve, 3000))]);
  try { process.kill(-child.pid, 'SIGKILL'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
  child.stdout.destroy(); child.stderr.destroy();
  await writeFile(path.join(output, 'server.log'), serverLog);
}
