// Real browser, installed app and planner, existing queue and a child executor.
import assert from 'node:assert/strict';
import { execFile, spawn } from 'node:child_process';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { promisify } from 'node:util';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [python, destination, mode] = process.argv.slice(2);
if (!python || !destination) throw new Error('usage: node route.mjs INSTALLED_PYTHON FRESH_OUTPUT');
const output = path.resolve(destination);
await mkdir(output, { recursive: true });
const child = spawn(path.resolve(python), ['-I', 'tests/app/web/server.py', '--output', output,
  ...(mode === '--submission' ? ['--run-options'] : []), ...(mode === '--concurrent' ? ['--paired-submit'] : [])], { detached: true, stdio: ['ignore', 'pipe', 'pipe'] });
let serverLog = '';
child.stdout.on('data', data => { serverLog += data; });
child.stderr.on('data', data => { serverLog += data; });
let browser;
const problems = [];
const requests = [];
const transportErrors = [];
let expectedTransportFailure = false;
let lostSubmission;
const lostSubmissions = [];
let lossCount = 0;
let finishLoss;
let lossError;
const lossComplete = new Promise(resolve => { finishLoss = resolve; });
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
  page.on('console', event => { if (event.type() === 'error' && !event.text().includes('401')) {
    if (expectedTransportFailure && transportErrors.length < 2 && event.text().includes('net::ERR_FAILED')) transportErrors.push(event.text());
    else problems.push(event.text());
  } });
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
    if (mode === '--forms') {
      const branch = page.getByLabel('Рабочая ветвь', {exact:true});
      const create = page.getByRole('button', {name:'Создать мой вариант', exact:true});
      await branch.fill('test/one');
      assert.equal(await branch.evaluate(input => input.validity.patternMismatch), true);
      await expect(create).toBeDisabled();
      await branch.fill('test-one_2');
      await expect(create).toBeEnabled();
      await branch.fill('work');
    }
    await page.getByRole('button', { name: 'Создать мой вариант', exact: true }).click();
    await page.getByRole('button', { name: 'Вычисления', exact: true }).click();
    const objects = page.getByRole('tab', { name: 'Объекты', exact: true });
    if (await objects.getAttribute('aria-selected') !== 'true') await objects.click();
    if (!(await page.getByText('Добавить конфигурацию', { exact: true }).evaluate(element => element.parentElement.open)))
      await page.getByText('Добавить конфигурацию', { exact: true }).click();
    if (mode === '--forms') {
      await page.getByLabel('Тип объекта').selectOption('input:analysis_workflow');
      await page.getByLabel('Название обработки', { exact: false }).fill('processing_form');
      await page.getByLabel('Название канала', { exact: false }).fill('explicit_nominal_channel');
      await page.getByRole('button', { name: 'Сохранить конфигурацию', exact: true }).click();
      await expect(page.getByRole('option', { name: 'processing_form', exact: true })).toBeAttached();
      // OneOf/nested arrays use the same precompiled Ajv without unsafe-eval.
      await page.getByLabel('Тип объекта').selectOption('input:experiment_system');
      await expect(page.locator('.rjsf')).toContainText('Состав и связи эксперимента');
      await expect(page.locator('.rjsf')).not.toContainText('Форма недоступна');
      const processing = page.getByLabel('Обработка результата', { exact: true });
      await processing.selectOption({label:'processing_form'});
      await expect(processing).toHaveValue(JSON.stringify('processing_form'));
      await page.getByLabel('Тип объекта').selectOption('input:analysis_workflow');
      await page.getByLabel('Название обработки', { exact: false }).fill('unfinished_form');
      await page.getByRole('button', { name: 'Сменить проект', exact: true }).click();
      await page.getByRole('button', { name: 'Открыть рабочую ветвь', exact: true }).click();
      await page.getByRole('tab', { name: 'Объекты', exact: true }).click();
      if (!(await page.getByText('Добавить конфигурацию', { exact: true }).evaluate(element => element.parentElement.open)))
        await page.getByText('Добавить конфигурацию', { exact: true }).click();
      await expect(page.getByLabel('Название обработки', { exact: false })).toHaveValue('unfinished_form');
    }
    await page.getByLabel('Тип объекта').selectOption('');
    async function saveInput(name, value) {
      await page.getByLabel('Описание объекта (JSON)').fill(JSON.stringify({
        type: 'DataProduct', name, format_id: 'browser-explicit-input', data: { value }
      }));
      const saved = page.waitForResponse(r => r.url().endsWith('/configure') && r.request().method() === 'POST');
      await page.getByRole('button', { name: 'Сохранить объект', exact: true }).click();
      const response = await saved;
      assert.ok(response.ok(), await response.text());
      await expect(page.getByLabel('Объект', { exact:true }).locator('option').filter({hasText:new RegExp('^'+name+'$')})).toBeAttached();
    }
    if (mode === '--concurrent') await saveInput('python-input', 9);
    await saveInput('input', 4);
    if(!await page.locator('#input-object').isVisible())await page.getByText('Настроить вход вручную',{exact:true}).click();
    await page.getByLabel('Объект', { exact: true }).selectOption(mode === '--concurrent' ? 'python-input' : 'input');
    await page.getByRole('button', { name: 'Добавить вход', exact: true }).click();
    await page.getByLabel('Поиск операции').fill('inspect');
    await page.locator('[data-operation="inspect"]').click();
    const settings = page.getByRole('tab', { name:'Настройки', exact:true });
    if (await settings.getAttribute('aria-selected') !== 'true') await settings.click();
    await page.getByLabel('get (JSON)', { exact: true }).fill('"data"');
    if (mode === '--forms') {
      await page.getByRole('button', { name: 'Подключить данные', exact: true }).click();
      await expect(page.locator('.connection-check')).toContainText('COMPATIBLE');
    }
    await expect(page.locator('.react-flow__node')).toHaveCount(2);
    await expect(page.locator('.canvas .react-flow__edge')).toHaveAttribute('aria-label', /Шаг 1 inspect/);
    async function saveCalculations() {
      const saving = page.waitForResponse(r => r.url().endsWith('/configure') && r.request().method() === 'POST');
      const response = await saving;
      assert.ok(response.ok(), await response.text());
      await expect(page.locator('.status-strip')).toContainText('Схема вычислений сохранена');
      return response;
    }
    const firstSave = await saveCalculations();
    const branchURL = firstSave.url().replace(/\/configure$/, '');
    async function readBranch(revision) {
      const response = await context.request.get(branchURL, revision ? { params: { revision } } : {});
      assert.ok(response.ok(), await response.text());
      return response.json();
    }
    const first = await readBranch();
    assert.equal(first.active_workflow, 'workflow');
    if (mode === '--forms')
      assert.equal(first.project.items.processing_form.steps.analysis.channels[0].channel_id, 'explicit_nominal_channel');
    assert.equal(first.revision, (await firstSave.json()).revision);
    if (['--source', '--workspace'].includes(mode)) {
      await page.getByRole('button', { name: 'IDE', exact: true }).click();
      await page.getByRole('button', { name: 'Инструменты IDE', exact: true }).click();
      await page.getByText('Принятый код вычислений', { exact: true }).click();
      const source = page.getByLabel('main.py', { exact: true });
      await expect(source).toHaveValue(/with MissionPlanner\(project\) as planner:/);
      await expect(source).not.toHaveValue(/PipelineDefinition\.from_dict/);
      await expect(source).toHaveAttribute('readonly', '');
      await expect(page.locator('.source-fallback')).not.toContainText(/граф(?!ик)/i);
      await page.getByRole('navigation', { name: 'Шаги в исходнике' }).getByRole('button', { name: 'Шаг 1', exact: true }).click();
      await expect(source).toBeFocused();
      const selectedSource = await source.evaluate(element => element.value.slice(element.selectionStart, element.selectionEnd));
      if (!selectedSource.includes('planner.inspect(') || !selectedSource.includes('data')) throw new Error('SourceMap did not select the operation span');
      if (mode === '--workspace') {
        await page.getByText('Внешний редактор', { exact: true }).click();
        await page.locator('.workspace-controls > summary').click();
        await page.getByRole('button', { name: 'Создать или открыть рабочую область', exact: true }).click();
        await expect(page.getByRole('link', { name: 'Скачать рабочие файлы', exact: true })).toBeVisible();
        const archive = await context.request.get(url + await page.getByRole('link', { name: 'Скачать рабочие файлы', exact: true }).getAttribute('href'));
        if (!archive.ok() || archive.headers()['content-type'] !== 'application/zip') throw new Error('Workspace export failed');
        await page.getByRole('button', { name: 'Подключить редактор', exact: true }).click();
        await expect(page.getByLabel('Подключение редактора', { exact: true })).toHaveAttribute('type', 'password');
        const connection = JSON.parse(await page.getByLabel('Подключение редактора', { exact: true }).inputValue());
        assert.equal(connection.project, first.project_id);
        assert.ok(connection.workspace && connection.token);
        await page.screenshot({ path: path.join(output, 'workspace.png'), fullPage: true });
        await page.getByRole('button', { name: 'Скрыть данные подключения', exact: true }).click();
        await expect(page.locator('.workspace-connection')).toHaveCount(0);
      }
      await page.screenshot({ path: path.join(output, 'source.png'), fullPage: true });
      await page.getByRole('button', { name: 'Показать блок на доске', exact: true }).click();
      await expect(page.locator('.react-flow__node')).toHaveCount(2);
      const field = page.getByLabel('get (JSON)', { exact: true });
      const preview = request => request.method() === 'POST' && request.url().endsWith('/live-preview');
      if (mode === '--workspace') {
        await page.route('**/live-preview', async route => {
          if (preview(route.request())) {
            await expect(page.getByRole('button', {name:'Сохранить вычисления', exact:true})).toHaveCount(0);
          }
          await route.continue();
        });
      }
      const sending = mode === '--workspace' && page.waitForRequest(preview);
      await field.fill('"name"');
      if (sending) await sending;
      const edit = await saveCalculations();
      if (sending) {
        await page.unroute('**/live-preview');
        assert.ok((await (await sending).response())?.ok());
      }
      const second = await readBranch();
      assert.equal(edit.request().postDataJSON().source_origin, first.active_workflow);
      assert.equal(second.active_workflow, first.active_workflow);
      assert.notEqual(second.revision, first.revision);
      const originalSteps = first.project.items[first.active_workflow].steps;
      assert.notDeepEqual(second.project.items[second.active_workflow].steps, originalSteps);
      const original = await readBranch(first.revision);
      assert.deepEqual(original.project.items[original.active_workflow].steps, originalSteps);
      await field.fill('"data"');
      await saveCalculations();
      const restored = await readBranch();
      assert.notEqual(restored.revision, second.revision);
      assert.deepEqual(restored.project.items[restored.active_workflow].steps, originalSteps);
    }
    if (mode === '--submission') {
      await page.locator('.activity-tab[aria-label="Запуск"]').click();
      await page.getByLabel('Вычислительное окружение').selectOption('browser-current:1');
      await expect(page.getByRole('option', { name: /Другой runtime/ })).toBeDisabled();
      await expect(page.getByRole('option', { name: /Отключённое окружение/ })).toBeDisabled();
      await page.getByLabel('Время задания, с', { exact: false }).fill('31');
      await expect(page.getByRole('button', { name: 'Запустить', exact: true })).toBeDisabled();
      await page.getByLabel('Время задания, с', { exact: false }).fill('20');
      await page.getByLabel('Процессорное время, с', { exact: false }).fill('20');
      await page.getByLabel('Память, MiB', { exact: false }).fill('256');
      await page.getByLabel('Вызовы симулятора', { exact: false }).fill('0');
      await page.screenshot({ path: path.join(output, 'run-settings.png'), fullPage: true });
      await page.locator('.activity-tab[aria-label="Запуск"]').click();
      await page.route('**/api/v1/projects/*/branches/work/jobs', async route => {
        try {
          const response = await route.fetch();
          if (!response.ok()) throw new Error('Submit rejected before simulated lost acknowledgement: ' + await response.text());
          lostSubmission = { response: await response.json(), body: route.request().postDataJSON(), key: route.request().headers()['idempotency-key'] };
          lostSubmissions.push(lostSubmission);
          expectedTransportFailure = true;
          await route.abort('failed');
        } catch (error) { lossError = error; }
        finally { lossCount++; finishLoss(); }
      });
    }
    let paired, browserRevision;
    if (mode === '--concurrent') {
      if (await objects.getAttribute('aria-selected') !== 'true') await objects.click();
      if(!await page.locator('#input-object').isVisible())await page.getByText('Настроить вход вручную',{exact:true}).click();
      await page.getByLabel('Объект', { exact: true }).selectOption('input');
      await page.getByRole('button', { name: 'Изменить вход', exact: true }).click();
      browserRevision = (await (await saveCalculations()).json()).revision;
      assert.notEqual(browserRevision, first.revision);
      assert.equal((await readBranch()).active_workflow, first.active_workflow);
      const project = first.project_id;
      const root = url + '/api/v1/projects/' + project;
      const session = await (await context.request.get(url + '/api/session')).json();
      const grant = await context.request.put(root + '/members/route-other', {
        headers: {'X-CSRF-Token':session.csrf_token}, data:{role:'operator'},
      });
      assert.equal(grant.status(), 200, await grant.text());
      paired = promisify(execFile)(python, ['-I', 'tests/app/web/concurrent_client.py', url, project, first.revision],
        { timeout: 28000 }).then(({stdout}) => JSON.parse(stdout), error => ({error: String(error)}));
    }
    await page.getByRole('button', { name: 'Запустить', exact: true }).click();
    if (mode === '--submission') {
      await lossComplete;
      if (lossError) throw lossError;
      await expect(page.locator('.status-strip')).toContainText('Failed to fetch');
      await expect(page.getByRole('heading', { name: 'Нет подтверждения отправки' })).toBeVisible();
      await expect(page.locator('.pending-submission')).toHaveCount(1);
      await page.locator('.activity-tab[aria-label="Запуск"]').click();
      await page.getByLabel('Время задания, с', { exact: false }).fill('12');
      const prepared = await page.evaluate(() => Object.keys(localStorage).filter(key => key.startsWith('aps-submission:'))
        .map(key => JSON.parse(localStorage.getItem(key))));
      if (prepared.length !== 1 || prepared[0].body.attributes.compute_budget.wall_time_s !== 20) throw new Error('Pending body was changed by the settings form');
      await page.locator('.activity-tab[aria-label="Запуск"]').click();
      await page.getByRole('tab', { name: 'Выполнение', exact: true }).click();
      await page.getByRole('button', { name: 'Повторить исходную заявку', exact: true }).click();
      await expect.poll(() => lossCount).toBe(2);
      if (lossError) throw lossError;
      if (lostSubmissions[0].key !== lostSubmissions[1].key || !lostSubmissions[1].response.reused
          || JSON.stringify(lostSubmissions[0].body) !== JSON.stringify(lostSubmissions[1].body)) throw new Error('Retry did not preserve request identity');
      await expect(page.locator('.status-strip')).toContainText('Failed to fetch');
      await page.unroute('**/api/v1/projects/*/branches/work/jobs');
      await page.reload();
      await page.getByRole('button', { name: 'Открыть рабочую ветвь', exact: true }).click();
      await expect(page.locator('.pending-submission')).toHaveCount(0);
      await expect(page.locator('.status-strip')).toContainText('Восстановлено подтверждение');
    }
    await expect(page.getByTestId('job-result')).toContainText('"value": 4', { timeout: 20000 });
    const resultPath = requests.findLast(item => item.url.endsWith('/result'))?.url;
    if (!resultPath) throw new Error('No saved result request');
    const result = await (await context.request.get(url + resultPath)).json();
    if (paired) {
      const sdk = await paired;
      assert.ok(!sdk.error, sdk.error);
      const projectRoot = url + resultPath.split('/jobs/')[0];
      const runs = await (await context.request.get(projectRoot + '/branches/work/runs')).json();
      const browserId = result.manifest.name;
      assert.notEqual(browserId, sdk.job);
      assert.deepEqual(runs.runs.map(r => r.id).sort(), [browserId, sdk.job].sort());
      assert.equal(result.revision, browserRevision);
      assert.equal(sdk.revision, first.revision);
      assert.deepEqual(sdk.value, {value:9});
      assert.deepEqual(result.result.data.steps.step_1.output.value, {value:4});
      const events = await (await context.request.get(projectRoot + '/events')).json();
      for (const id of [browserId, sdk.job]) {
        const jobEvents = events.events.filter(e => e.run_id === id);
        assert.equal(jobEvents.filter(e => e.kind === 'job.submitted').length, 1);
        assert.equal(jobEvents.filter(e => e.payload.status === 'COMPLETE').length, 1);
      }
      const session = await (await context.request.get(url + '/api/session')).json();
      const revoked = await context.request.delete(projectRoot + '/members/route-other', {
        headers: {'X-CSRF-Token':session.csrf_token}
      });
      assert.equal(revoked.status(), 200, await revoked.text());
      console.log('Browser', browserId, result.revision, 'RemotePlanner', sdk.job, sdk.revision);
    }
    if (['--source', '--workspace'].includes(mode) && !result.manifest.provenance.experiment_revision.workflow_source?.source_hash)
      throw new Error('Worker result did not preserve the pinned workflow source');
    if (mode === '--submission') {
      if (result.manifest.provenance.environment.id !== 'browser-current' || result.manifest.provenance.environment.revision !== 1) throw new Error('Selected environment was not pinned');
      const state = await (await context.request.get(url + resultPath.replace(/\/result$/, ''))).json();
      if (state.compute_budget.wall_time_s !== 20 || state.compute_budget.rss_bytes !== 256 * 1024 ** 2 || state.compute_budget.simulator_calls !== 0) throw new Error('Budget was not pinned');
      const runs = await (await context.request.get(url + resultPath.replace(/\/jobs\/[^/]+\/result$/, '/branches/work/runs'))).json();
      if (runs.runs.length !== 1 || runs.runs[0].id !== lostSubmission.response.job_id) throw new Error('Lost response produced a duplicate');
      await writeFile(path.join(output, 'lost-submission.json'), JSON.stringify({ requests: lostSubmissions, state }, null, 2));
    }
    await expect(page.getByRole('row', { name: /Шаг 1 COMPLETE/ })).toBeVisible();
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
    await page.getByRole('button', { name: 'Скрыть панель: Выполнение', exact: true }).click();
    await expect(page.locator('.window-panel:visible')).toHaveCount(0);
    await page.screenshot({ path: path.join(output, 'graph-unobstructed.png'), fullPage: true });
    // Keep an unsaved operation edit when the same project is opened again.
    const accepted = await readBranch();
    await page.getByRole('button', { name: 'Вычисления', exact: true }).click();
    const step = page.locator('.react-flow__node[data-id="step_1"]');
    const field = page.getByLabel('get (JSON)', { exact: true });
    const nodes = page.locator('.react-flow__node');
    const ids = () => nodes.evaluateAll(elements => elements.map(el => el.getAttribute('data-id')).sort());
    await step.click();
    await expect(field).toHaveValue('"data"');
    await field.fill('"name"');
    const draftNodeIds = await ids();
    await page.getByRole('button', { name: 'Сменить проект', exact: true }).click();
    await page.getByRole('button', { name: 'Открыть рабочую ветвь', exact: true }).click();
    await page.getByRole('button', { name: 'Вычисления', exact: true }).click();
    await expect(nodes).toHaveCount(2);
    await step.click();
    await expect(field).toHaveValue('"name"');
    const restoredNodeIds = await ids();
    assert.deepEqual(restoredNodeIds, draftNodeIds);
    assert.equal((await readBranch()).revision, accepted.revision);
    if (mode === '--submission') {
      const session = await (await context.request.get(url + '/api/session')).json();
      const grant = await context.request.put(url + '/api/v1/projects/' + project + '/members/route-other', {
        headers: { 'X-CSRF-Token': session.csrf_token }, data: { role: 'operator' },
      });
      if (!grant.ok()) throw new Error('Operator membership failed: ' + await grant.text());
      const operator = await browser.newContext({ viewport: { width: 1366, height: 768 } });
      const operatorLogin = await (await operator.request.post(url + '/api/session/login', { data: { username: 'route-other', password: 'bounded-browser-route-password' } })).json();
      const branchAddress = url + '/api/v1/projects/' + project + '/branches/work';
      const branchBefore = await (await operator.request.get(branchAddress)).json();
      const deniedEdit = await operator.request.post(branchAddress + '/configure', {
        headers: { 'X-CSRF-Token': operatorLogin.csrf_token }, data: { base_revision: branchBefore.revision,
          entity: { type: 'DataProduct', name: 'operator-denied', format_id: 'fixture', data: {} } },
      });
      if (deniedEdit.status() !== 403) throw new Error('Operator edit was not denied by server');
      const screen = await operator.newPage();
      screen.on('pageerror', error => problems.push('operator: ' + error));
      await screen.goto(url + '/workbench/');
      await screen.getByRole('button', { name: 'Открыть рабочую ветвь', exact: true }).click();
      await screen.getByRole('button', { name: 'Вычисления', exact: true }).click();
      await screen.locator('.react-flow__node[data-id="step_1"]').click();
      await expect(screen.getByLabel('get (JSON)', { exact: true })).toHaveValue('"data"');
      await expect(screen.getByRole('button', { name: 'Сохранить вычисления', exact: true })).toHaveCount(0);
      await screen.getByRole('button', { name: 'Запустить', exact: true }).click();
      await expect(screen.getByTestId('job-result')).toContainText('"value": 4', { timeout: 15000 });
      const branchAfter = await (await operator.request.get(branchAddress)).json();
      if (branchAfter.revision !== branchBefore.revision || JSON.stringify(branchAfter.project) !== JSON.stringify(branchBefore.project)) throw new Error('Operator run rewrote the accepted configuration');
      await writeFile(path.join(output, 'operator.json'), JSON.stringify({ denied_edit_http: deniedEdit.status(),
        input_revision: branchBefore.revision, revision_after: branchAfter.revision, draftNodeIds, restoredNodeIds }, null, 2));
      await screen.screenshot({ path: path.join(output, 'operator.png'), fullPage: true });
      await operator.close();
      if (problems.length) throw new Error('Browser errors: ' + problems.join('\n'));
    }
    await writeFile(path.join(output, 'result.json'), JSON.stringify(result, null, 2));
    await writeFile(path.join(output, 'report.json'), JSON.stringify({ status: 'PASS', url, browser_version: browser.version(),
      route: 'The browser saves a revision and queues a job. A separate worker runs it and stores the result.',
      duration_ms: performance.now() - start, foreign_project_http: denied.status(), browser_errors: problems, requests,
      draft_restored: true,
      contract_forms: mode === '--forms',
      source_preview_and_selection: ['--source', '--workspace'].includes(mode),
      workspace_files_and_credential: mode === '--workspace',
      pinned_submission_recovered: mode === '--submission', transportErrors,
      operator_runs_without_edit: mode === '--submission', switched_graph_draft_preserved: mode === '--submission',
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
