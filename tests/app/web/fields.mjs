// Complete physical inputs and native InputForm relationships in the real browser.
import { spawn } from 'node:child_process';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [python, fixture, destination, mode = 'physical'] = process.argv.slice(2);
const output = path.resolve(destination);
const inputs = JSON.parse(await readFile(fixture, 'utf8'));
await mkdir(output, { recursive: true });
const child = spawn(path.resolve(python), ['-I', 'tests/app/web/server.py', '--output', output, ...(mode === 'world' ? [] : ['--no-worker'])],
  { detached: true, stdio: ['ignore', 'pipe', 'pipe'] });
let serverLog = '', browser;
child.stdout.on('data', data => { serverLog += data; });
child.stderr.on('data', data => { serverLog += data; });
const errors = [], responses = [];
const started = performance.now();
try {
  let url;
  for (let index = 0; index < 120; index++) {
    if (child.exitCode !== null) throw new Error(serverLog);
    try { url = JSON.parse(await readFile(path.join(output, 'server.json'), 'utf8')).url;
      if ((await fetch(url + '/health')).ok) break; } catch { /* startup */ }
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  if (!url) throw new Error('No server URL');
  browser = await chromium.launch({ headless: true, args: ['--disable-dev-shm-usage'] });
  const context = await browser.newContext({ viewport: { width: 1366, height: 768 } });
  const page = await context.newPage();
  page.setDefaultTimeout(5000);
  page.on('pageerror', error => errors.push(String(error)));
  page.on('console', event => { if (event.type() === 'error' && !event.text().includes('401')) errors.push(event.text()); });
  page.on('response', response => { if (response.url().includes('/api/v1/')) responses.push({ url: new URL(response.url()).pathname, status: response.status() }); });
  try {
    await page.goto(url + '/workbench/');
    await page.getByLabel('Имя пользователя').fill('route-owner');
    await page.getByLabel('Пароль', { exact: true }).fill('bounded-browser-route-password');
    await page.getByRole('button', { name: 'Войти', exact: true }).click();
    await page.getByLabel('Название проекта').fill('Domain fields');
    const creation = page.waitForResponse(response => new URL(response.url()).pathname === '/api/v1/projects' && response.request().method() === 'POST');
    await page.getByRole('button', { name: 'Создать проект', exact: true }).click();
    const created = await (await creation).json();
    if (['system', 'world'].includes(mode)) {
      const base = url + '/api/v1/projects/' + created.project_id;
      const session = await (await context.request.get(url + '/api/session')).json();
      const source = await (await context.request.get(base + '/branches/main')).json();
      const forked = await context.request.post(base + '/branches', { headers: { 'X-CSRF-Token': session.csrf_token },
        data: { revision: source.revision, branch_id: 'work' } });
      if (!forked.ok()) throw new Error('Fixture branch failed');
      const configured = await context.request.post(base + '/branches/work/configure', {
        headers: { 'X-CSRF-Token': session.csrf_token }, data: { base_revision: source.revision, entity: inputs.model_input },
      });
      if (!configured.ok()) throw new Error('Source fixture rejected: ' + await configured.text());
      if (mode === 'world') {
        const result = await context.request.post(base + '/branches/work/configure', {
          headers: { 'X-CSRF-Token': session.csrf_token }, data: { base_revision: (await configured.json()).revision, entity: inputs.linked_system },
        });
        if (!result.ok()) throw new Error('World fixture rejected: ' + await result.text());
      }
      await page.getByRole('button', { name: 'Открыть рабочую ветвь', exact: true }).click();
    } else await page.getByRole('button', { name: 'Создать мой вариант', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Конструктор', exact: true })).toBeVisible({ timeout: 15000 });
    await expect(page.locator('.window-panel:visible')).toHaveCount(0);
    await expect(page.locator('.canvas')).toBeVisible();
    const canvasBefore = await page.locator('.canvas').boundingBox();
    await page.getByRole('tab', { name: 'Объекты', exact: true }).click();
    const canvasWithPanel = await page.locator('.canvas').boundingBox();
    if (Math.abs(canvasBefore.width - canvasWithPanel.width) > 1 || Math.abs(canvasBefore.height - canvasWithPanel.height) > 1) throw new Error('Edge panel resized the graph');
    await page.getByRole('button', { name: 'Закрепить панель', exact: true }).click();
    await expect.poll(async () => (await page.locator('.canvas').boundingBox()).width).toBeLessThan(canvasBefore.width - 250);
    await page.getByRole('button', { name: 'Открепить панель', exact: true }).click();
    const separator = page.getByRole('separator', { name: 'Размер панели: Объекты', exact: true });
    const panelBefore = await page.locator('#edge-palette').boundingBox();
    await separator.focus(); await page.keyboard.press('ArrowLeft');
    await expect.poll(async () => (await page.locator('#edge-palette').boundingBox()).width).toBeLessThan(panelBefore.width);
    await page.keyboard.press('ArrowRight');
    const project = responses.find(item => /\/branches\/work$/.test(item.url))?.url.replace(/\/branches\/work$/, '');
    if (!project) throw new Error('No branch identity');
    const branchURL = url + project + '/branches/work';
    async function branch() { return (await context.request.get(branchURL)).json(); }
    async function importForm(id, value) {
      const details = page.locator('details').filter({ has: page.locator(':scope > summary', { hasText: /^Добавить конфигурацию$/ }) });
      if (!(await details.getAttribute('open')) && !(await details.evaluate(element => element.open))) await details.locator(':scope > summary').click();
      await page.getByLabel('Форма конфигурации').selectOption(id);
      await page.getByLabel('Описание объекта (JSON)').fill(JSON.stringify(value));
      await page.getByRole('button', { name: 'Открыть JSON в форме', exact: true }).click();
      await expect(page.locator('.rjsf').first()).not.toContainText('Форма недоступна');
    }
    async function saveForm(name) {
      await page.getByRole('button', { name: 'Сохранить конфигурацию', exact: true }).click();
      await expect(page.getByLabel('Объект', { exact: true }).getByRole('option', { name, exact: true })).toBeAttached();
    }
    if (mode === 'physical') {
      const body = inputs.cases.find(item => item.id === 'input:spacecraft_model').data;
      await importForm('input:spacecraft_model', body);
      const vector = page.locator('#input_spacecraft_model_scenario_config_soap_payload_spacecraft_state_vector_0');
      await expect(vector).toHaveValue(String(body.scenario.config.soap_payload.spacecraft.state_vector[0]));
      await expect(page.locator('.required:visible')).toHaveCount(0);
      await vector.scrollIntoViewIfNeeded();
      const width = await vector.evaluate(element => element.getBoundingClientRect().width);
      if (width < 300) throw new Error('Nested menus still squeeze the physical fields');
      const overflow = await page.locator('#edge-palette .panel-content').evaluate(element => element.scrollWidth - element.clientWidth);
      if (overflow > 2) throw new Error('Form overflows the drawer horizontally: ' + overflow);
      await page.screenshot({ path: path.join(output, 'wide-form.png'), fullPage: true });
      await page.keyboard.press('Escape');
      await expect(page.locator('.window-panel:visible')).toHaveCount(0);
      await expect(page.getByRole('tab', { name: 'Объекты', exact: true })).toBeFocused();
      await page.getByRole('tab', { name: 'Объекты', exact: true }).click();
      await expect(vector).toHaveValue(String(body.scenario.config.soap_payload.spacecraft.state_vector[0]));
      await saveForm(body.name);
      const original = (await branch()).project.items[body.name];
      await page.getByRole('button', { name: 'Изменить ' + body.name, exact: true }).click();
      await expect(page.locator('#input_spacecraft_model_name')).toHaveValue(body.name + '_copy');
      await page.locator('#input_spacecraft_model_seed').fill('73');
      await saveForm(body.name + '_copy');
      const afterCopy = await branch();
      if (JSON.stringify(afterCopy.project.items[body.name]) !== JSON.stringify(original)) throw new Error('Copy changed original');
      if (afterCopy.project.items[body.name + '_copy'].seed !== 73) throw new Error('Edited copy was not saved');
      await writeFile(path.join(output, 'copy.json'), JSON.stringify({ original, copy: afterCopy.project.items[body.name + '_copy'] }, null, 2));
      const ground = inputs.cases.find(item => item.id === 'input:antenna_model').data;
      await importForm('input:antenna_model', ground);
      await saveForm(ground.name);
      const network = structuredClone(inputs.cases.find(item => item.id === 'input:antennaarray').data);
      network.name = 'network-fields';
      network.goals.items['my-scan'].target_id = 'missing-source';
      await importForm('input:antennaarray', network);
      const mapping = page.getByRole('group', { name: 'Наблюдения', exact: true });
      await expect(mapping.getByRole('alert')).toContainText('Сохранённое значение недоступно');
      await mapping.getByLabel('Имя элемента', { exact: true }).fill('renamed-scan');
      await mapping.getByLabel('Источник', { exact: false }).selectOption('"my-source"');
      await saveForm(network.name);
      const saved = (await branch()).project.items[network.name];
      if (saved.goals.items['renamed-scan'].name !== 'renamed-scan' || saved.goals.items['renamed-scan'].target_id !== 'my-source') throw new Error('Mapping key/reference did not survive');
      await writeFile(path.join(output, 'network.json'), JSON.stringify(saved, null, 2));
    } else if (mode === 'system') {
      await expect(page.getByRole('option', { name: inputs.model_input.name, exact: true })).toBeAttached();
      const linked = inputs.linked_system;
      await importForm('input:experiment_system', linked);
      const form = page.locator('.rjsf').first();
      const inputChoice = form.getByLabel('Сохранённый вход модели', { exact: false }).first();
      await expect(inputChoice).toHaveValue(JSON.stringify(inputs.model_input.name));
      const objectChoice = form.getByLabel('Объект внутри модели', { exact: false }).first();
      await expect(objectChoice).toBeEnabled();
      // Other stations already belong to their own components. Sources cannot serve as stations.
      const currentBinding = linked.data.model_bindings[0];
      await expect(objectChoice.locator('option')).toHaveText([
        'Выберите значение', 'Учебная станция 1, ' + currentBinding.object_id,
      ]);
      await expect(form.getByLabel('Поле модели', { exact: false }).first()).toBeEnabled();
      await form.getByLabel('Способ задания', { exact: false }).selectOption('"formula"');
      await form.getByLabel('Формула', { exact: false }).first().fill('v_1 >= 5');
      await form.getByRole('button', { name: 'Добавить элемент: Переменные и поля модели', exact: true }).click();
      await form.getByLabel('Поле модели', { exact: false }).first().selectOption('"el_deg"');
      await form.getByLabel('Результат поиска', { exact: false }).selectOption('"extrema"');
      const parameter = form.getByLabel(/^Параметр(?: \*)?$/);
      await parameter.selectOption(JSON.stringify(['observations', 0, 'duration_s']));
      const fileReady=page.waitForEvent('download');
      await page.getByRole('button', { name: 'Скачать описание модели для IDE', exact: true }).click();
      const draft=JSON.parse(await readFile(await (await fileReady).path(),'utf8'));
      const expression = draft.data.state_conditions[0].expression;
      if (expression.kind !== 'formula' || expression.state_fields.v_1 !== 'el_deg' || expression.units.v_1 !== 'deg'
          || ['field', 'operator', 'value', 'unit'].some(key => key in expression)) throw new Error('Variant or declared unit was not updated atomically');
      if (draft.data.optimization.mode !== 'extrema') throw new Error('Module mode was not edited');
      await saveForm(linked.name);
      const saved = (await branch()).project.items[linked.name];
      if (saved.data.state_conditions[0].expression.units.v_1 !== 'deg') throw new Error('State unit was not preserved by configure');
      await writeFile(path.join(output, 'system.json'), JSON.stringify(saved, null, 2));
    } else if (mode === 'world') {
      await page.getByLabel('Сохранённый состав', { exact: true }).selectOption(inputs.linked_system.name);
      await expect(page.locator('.world-node-component')).toHaveCount(inputs.linked_system.data.components.length);
      await expect(page.locator('.world-node-model')).toHaveCount(1);
      await page.getByRole('button', { name: '+ Космический аппарат', exact: true }).click();
      await page.getByRole('tab', { name: 'Объекты', exact: true }).click();
      await page.getByRole('button', { name: '+ Космический аппарат', exact: true }).click();
      await page.getByRole('tab', { name: 'Объекты', exact: true }).click();
      await page.getByRole('button', { name: '+ Прибор / сенсор', exact: true }).click();
      await expect(page.locator('.world-node-component')).toHaveCount(inputs.linked_system.data.components.length + 3);
      await page.getByRole('button', { name: 'Удалить объект и его связи', exact: true }).click();
      const createdNodes = await page.locator('.react-flow__node[data-id^="component:spacecraft_"]').evaluateAll(nodes => nodes.map(node => node.getAttribute('data-id')));
      if (new Set(createdNodes).size !== 2) throw new Error('Two spacecraft do not have separate identities');
      for (const id of createdNodes) {
        await page.locator('.react-flow__node[data-id=' + JSON.stringify(id) + ']').click();
        await page.getByRole('button', { name: 'Удалить объект и его связи', exact: true }).click();
      }
      await expect(page.locator('.world-node-component')).toHaveCount(inputs.linked_system.data.components.length);
      await page.getByRole('tab', { name: 'Настройки', exact: true }).click();
      await page.locator('.react-flow__node[data-id="component:antenna-0"]').click();
      const inspector = page.locator('#edge-inspector');
      await inspector.getByLabel(/^Название/).fill('Антенна А');
      await page.getByRole('button', { name: 'Сохранить мир', exact: true }).click();
      await expect(page.locator('.status-strip')).toContainText('Мир сохранён');
      const savedWorld = (await branch()).project.items[inputs.linked_system.name + '_copy'];
      if (savedWorld.data.components[0].id !== inputs.linked_system.data.components[0].id || savedWorld.data.components[0].title !== 'Антенна А') throw new Error('World component identity or edit lost');
      await page.getByRole('tab', { name: 'Объекты', exact: true }).click();
      await page.getByRole('button', { name: 'Добавить планирование и исполнение', exact: true }).click();
      await expect(page.locator('.world-node-operation')).toHaveCount(3);
      await page.getByRole('tab', { name: 'Объекты', exact: true }).click();
      await expect(page.locator('.required:visible')).toHaveCount(0);
      await page.screenshot({ path: path.join(output, 'world-board.png'), fullPage: true });
      const before = await branch();
      await page.getByRole('button', { name: 'Вычисления', exact: true }).click();
      const saving = page.waitForResponse(r => r.url().endsWith('/configure') && r.request().method() === 'POST');
      await page.getByRole('button', { name: 'Сохранить вычисления', exact: true }).click();
      const response = await saving;
      expect(response.ok(), await response.text()).toBe(true);
      const after = await branch();
      expect(after.revision).toBe((await response.json()).revision);
      expect(after.revision).not.toBe(before.revision);
      expect(after.active_workflow).toBe(before.active_workflow ?? 'workflow');
      const acceptedSteps = after.project.items[after.active_workflow].steps;
      expect(acceptedSteps).toHaveProperty('plan_L2');
      expect(acceptedSteps).toHaveProperty('execute_L3');
      await page.getByRole('tab', { name: 'Запуск', exact: true }).click();
      await page.getByLabel('Время задания, с', { exact: false }).fill('25');
      await page.getByLabel('Процессорное время, с', { exact: false }).fill('25');
      await page.getByLabel('Память, MiB', { exact: false }).fill('512');
      await page.getByLabel('Вызовы симулятора', { exact: false }).fill('100');
      await page.getByRole('tab', { name: 'Запуск', exact: true }).click();
      await page.getByRole('button', { name: 'Запустить', exact: true }).click();
      await expect(page.getByTestId('job-result')).toBeVisible({ timeout: 30000 });
      const resultPath = responses.findLast(item => item.url.endsWith('/result'))?.url;
      if (!resultPath) throw new Error('No world pipeline result');
      const published = await (await context.request.get(url + resultPath)).json();
      const steps = published.result.data.steps;
      if (steps.plan_L2.status !== 'COMPLETE' || steps.execute_L3.status !== 'COMPLETE') throw new Error('L2/L3 did not finish');
      await writeFile(path.join(output, 'world-result.json'), JSON.stringify(published, null, 2));
      await page.getByRole('button', { name: 'Скрыть панель: Выполнение', exact: true }).click();
      const current = await branch();
      if (current.project.items[inputs.linked_system.name].data.components[0].title !== inputs.linked_system.data.components[0].title) throw new Error('Original world was overwritten');
    } else {
      throw new Error('Unknown fixture mode: ' + mode);
    }
    const runs = await (await context.request.get(branchURL + '/runs')).json();
    if (runs.runs.length !== (mode === 'world' ? 1 : 0)) throw new Error('Unexpected job count');
    if (errors.length) throw new Error(errors.join('\n'));
    await page.evaluate(() => document.fonts.ready);
    const style = await page.evaluate(() => ({ family: getComputedStyle(document.body).fontFamily,
      labelWeight: getComputedStyle(document.querySelector('label')).fontWeight,
      loaded: [...document.fonts].some(face => face.family.includes('Inter') && face.status === 'loaded') }));
    if (!style.loaded || !style.family.includes('Inter') || Number(style.labelWeight) < 600) throw new Error('New font was not applied');
    await writeFile(path.join(output, 'report.json'), JSON.stringify({ status: 'PASS', mode, browser_version: browser.version(), duration_ms: performance.now() - started,
      collapsed_by_default: true, canvas_size_preserved: true, style,
      errors, responses, jobs: runs.runs.length, scientific_acceptance: false, container_acceptance: false }, null, 2));
  } finally {
    await page.screenshot({ path: path.join(output, 'fields.png'), fullPage: true });
    await writeFile(path.join(output, 'page.txt'), await page.locator('body').innerText());
    await writeFile(path.join(output, 'errors.json'), JSON.stringify(errors, null, 2));
    await writeFile(path.join(output, 'responses.json'), JSON.stringify(responses, null, 2));
  }
} finally {
  if (browser) await browser.close();
  try { process.kill(-child.pid, 'SIGTERM'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
  await Promise.race([new Promise(resolve => child.on('exit', resolve)), new Promise(resolve => setTimeout(resolve, 3000))]);
  try { process.kill(-child.pid, 'SIGKILL'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
  child.stdout.destroy(); child.stderr.destroy();
  await writeFile(path.join(output, 'server.log'), serverLog);
}
