// Installed planner + separately installed instrument provider + the ordinary app queue.
import { spawn } from 'node:child_process';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import { runPreparation } from './preparation-route.mjs';

const [python, fixture, destination, galleryFlag] = process.argv.slice(2);
const gallery = galleryFlag === '--gallery';
const goalStudy = process.argv.includes('--goals');
const collectionStudy = process.argv.includes('--collections');
const controlsStudy = process.argv.includes('--controls-submit');
const dependencyStudy = process.argv.includes('--dependencies') || controlsStudy;
const submittedOnly = Symbol('submitted preparation');
const generatorStudy = process.argv.includes('--generators') || collectionStudy || dependencyStudy;
const parameterStudy = process.argv.includes('--parameters') || generatorStudy;
const preparedInputs = process.argv.includes('--prepare') || parameterStudy;
const twinStudy = process.argv.includes('--twins') || preparedInputs;
if (!python || !fixture || !destination) throw new Error('usage: instruments.mjs INSTALLED_PYTHON FIXTURE FRESH_OUTPUT');
const output = path.resolve(destination), inputs = JSON.parse(await readFile(fixture, 'utf8'));
await mkdir(output, { recursive: true });
const child = spawn(path.resolve(python), ['-I', 'tests/app/web/server.py', '--output', output, '--run-options', ...(preparedInputs ? ['--script-environment'] : [])],
  { detached: true, stdio: ['ignore', 'pipe', 'pipe'] });
let serverLog = '', browser, resultPath, preparationJob, preparationInfo;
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
    const branchURL = projectURL + '/branches/work';
    const fork = await context.request.post(projectURL + '/branches', { headers, data: { revision: initial.revision, branch_id: 'work' } });
    if (!fork.ok()) throw new Error(await fork.text());
    let revision = initial.revision;
    if (preparedInputs) {
      const workspaceResponse = await context.request.post(projectURL + '/workspaces', { headers, data: { branch_id: 'work', revision, graph_name: '' } });
      if (!workspaceResponse.ok()) throw new Error(await workspaceResponse.text());
      const workspace = await workspaceResponse.json(), wsURL = projectURL + '/workspaces/' + workspace.id;
      let source = await readFile('tutorials/antenna/19_instruments.py', 'utf8');
      const files = {};
      if (parameterStudy) {
        source = source.replace("    epoch = '2026-10-09T00:00:00Z'", "    # aps:parameter physical-name\n    physical_name = 'carrier-and-instruments'\n    # aps:parameter world-name\n    world_name = 'user-program'\n    # aps:parameter horizon\n    horizon_s = 180.  # preserve my horizon comment\n    epoch = '2026-10-09T00:00:00Z'")
          .replaceAll('horizon_s=180.', 'horizon_s=horizon_s')
          .replace("name='carrier-and-instruments'", 'name=physical_name')
          .replace("compose_experiment('user-program',", 'compose_experiment(world_name,')
          .replace("'entities': [item.to_dict() for item in project.get_items()]", "'entities': [item.to_dict() for item in project.get_items()], 'bindings': {'physical': project.get_items()[0].name, 'world': project.get_items()[1].name}");
        const description = { format_id: 'aps-project-code-2.0', entrypoint: 'main.py:main', sections: {
          world: { symbol: 'main.py:build_world', projection: 'snapshot' },
          program: { symbol: 'main.py:run_experiment', projection: 'regions', region: 'simulation', planner_parameter: 'planner',
            project_parameter: 'project', inputs: { system: { entity: 'user-program' } } } }, parameters: {
          'physical-name': { symbol: 'main.py:build_world', title: 'Версия входа модели', targets: [{ binding: 'physical', path: ['name'] }] },
          'world-name': { symbol: 'main.py:build_world', title: 'Версия мира', targets: [{ binding: 'world', path: ['name'] }] },
          horizon: { symbol: 'main.py:build_world', title: 'Горизонт генератора', unit: 's', targets: [
            { binding: 'physical', path: ['scenario', 'horizon_s'] }, { binding: 'world', path: ['data', 'horizon_s'] }] },
        } };
        if (collectionStudy) {
          source = source.replace('from planner import MissionPlanner', 'from planner import MissionPlanner\nfrom planner.domain.collection_overrides import apply_record_overrides')
            .replace('def build_inputs(*, count=1):', 'def goal_changes():\n    # aps:parameter goal-edits\n    changes = []  # Keep my row edits separate from the generator.\n    return changes\n\n\ndef build_inputs(*, count=1):')
            .replace("system.data['observations'] = rows", "system.data['observations'] = apply_record_overrides(rows, goal_changes())")
            .replace("'bindings': {'physical':", "'collections': {'goal-edits': build_goals()}, 'bindings': {'physical':");
          description.parameters['goal-edits'] = { symbol: 'main.py:goal_changes', title: 'Переопределения заданий',
            overrides: { binding: 'world', path: ['data', 'observations'], id_field: 'id' } };
        }
        if (generatorStudy) {
          description.generators = { instruments: { entrypoint: 'main.py', files: ['main.py'], parameters: Object.keys(description.parameters) } };
          description.sections.program.inputs.system.prepared = { generator: 'instruments', binding: 'world' };
        }
        if (dependencyStudy) {
          source = source.replace('def build_world():', "def tuning():\n    import os\n    from pathlib import Path\n    context = json.loads(Path(os.environ['APS_SCRIPT_CONTEXT']).read_text())\n    return json.loads((Path(context['code_directory']) / 'tuning.json').read_text())\n\n\ndef build_world():")
            .replace("'settle_s': 2.", "'settle_s': tuning()['settle_s']");
          files['tuning.json'] = JSON.stringify({ settle_s: 2 });
          const runtime = JSON.parse(await readFile(path.join(output, 'script-environment.json'), 'utf8'));
          description.generators.instruments.data_files = ['tuning.json'];
          description.generators.instruments.execution = { argv: ['--prepare-output', 'prepared-project.json'],
            environment: {}, inputs: {}, seed: 42, runtime_digest: runtime.digest };
        }
        source = source.replace('def build_world():', 'PROJECT_CODE = ' + JSON.stringify(description, null, 2) + '\n\n\ndef build_world():');
      }
      files['main.py'] = source;
      const saved = await context.request.post(wsURL + '/files', { headers: { ...headers, 'Idempotency-Key': 'prepare-code' },
        data: { version: workspace.version, changes: files } });
      if (!saved.ok()) throw new Error(await saved.text());
      const schema = { type: 'object', required: ['format_id', 'entities'], additionalProperties: false,
        properties: { format_id: { const: 'aps-prepared-configurations-1.0' }, entities: { type: 'array', minItems: 1,
          items: { type: 'object', required: ['name', 'type'] } }, bindings: { type: 'object' }, collections: { type: 'object' } } };
      const configuration = { files: Object.keys(files), entrypoint: 'main.py', argv: ['--prepare-output', 'prepared-project.json'],
        environment: {}, inputs: {}, outputs: { project: { path: 'prepared-project.json', media_type: 'application/json',
          max_bytes: 524288, json_schema: schema } }, seed: 42, network: 'none', disk_bytes: 33554432, log_bytes: 8192 };
      preparationInfo = { request: context.request, python, output, workspaceURL: wsURL, projectURL, headers, configuration };
      const adopted = await runPreparation({ ...preparationInfo, label: 'prepare-world' });
      revision = adopted.revision; preparationJob = adopted.job_id;
      const origin = await (await context.request.get(projectURL + '/branches/work/preparation?object_name=' + encodeURIComponent(inputs.world.name))).json();
      if (origin.job_id !== preparationJob || origin.scientific_validation !== 'not_performed') throw new Error('Missing preparation provenance');
      await writeFile(path.join(output, 'preparation-origin.json'), JSON.stringify(origin, null, 2));
    }
    // The fixture is an open user program, loaded before the editor captures its base revision.
    const many = structuredClone(inputs.world);
    many.name = 'many-goals';
    many.data.observations = Array.from({ length: 1000 }, (_, index) => ({ ...structuredClone(inputs.world.data.observations[0]), id: 'goal-' + String(index).padStart(5, '0') }));
    for (const entity of [...(preparedInputs ? [] : [inputs.source, inputs.world]), inputs.pipeline, ...(goalStudy ? [many] : [])]) {
      const saved = await context.request.post(projectURL + '/branches/work/configure', { headers, data: { base_revision: revision, entity } });
      if (!saved.ok()) throw new Error(await saved.text());
      revision = (await saved.json()).revision;
    }
    await page.getByRole('button', { name: 'Открыть рабочую ветвь', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Конструктор', exact: true })).toBeVisible({ timeout: 15000 });
    expect((await (await context.request.get(branchURL)).json()).active_workflow).toBe(inputs.pipeline.name);
    await page.getByRole('button', { name: 'Вычисления', exact: true }).click();
    await page.getByRole('tab', { name: 'Объекты', exact: true }).click();
    if(!await page.locator('#input-object').isVisible())await page.getByText('Настроить вход вручную',{exact:true}).click();
    await page.getByLabel('Объект', { exact: true }).selectOption(inputs.world.name);
    {
      const input=page.getByLabel('Имя входа',{exact:true});
      if(await input.evaluate(el=>el.tagName==='SELECT'))await input.selectOption('world');
      else await input.fill('world');
    }
    await page.getByRole('button', { name: 'Добавить вход', exact: true }).click();
    await page.getByRole('button', { name: 'Мир и модели', exact: true }).click();
    await page.getByLabel('Мир проекта', { exact: true }).selectOption(inputs.world.name);
    await page.getByRole('tab', { name: 'Объекты', exact: true }).click();
    await expect(page.locator('.world-node-component')).toHaveCount(3);
    await expect(page.locator('.react-flow__node[data-id="component:target"]')).toHaveCount(0);
    await expect(page.locator('.world-node-model')).toHaveCount(1);
    await expect(page.locator('.world-node-instrument_model')).toHaveCount(2);
    const measurements = page.locator('.world-edge-measurement');
    await expect(measurements).toHaveCount(4);
    expect(await measurements.evaluateAll(edges => edges.map(edge => edge.dataset.id).sort())).toEqual([
      'measurement:receiver_a', 'measurement:receiver_b', 'profile-step:measure_a', 'profile-step:measure_b'
    ]);
    await expect(page.locator('.window-panel:visible')).toHaveCount(0);
    const zoomIcons = await page.locator('.react-flow__controls-button svg').evaluateAll(nodes => nodes.map(node => node.getBoundingClientRect().width));
    if (!zoomIcons.length || zoomIcons.some(width => width < 12)) throw new Error('Zoom icons collapsed under button padding');
    await page.screenshot({ path: path.join(output, 'world.png'), fullPage: true });
    if (twinStudy) {
      await page.locator('.react-flow__node[data-id="model:' + inputs.source.name + '"]').click();
      const connection = page.locator('#edge-inspector').getByRole('note', { name: 'Подключение цифрового двойника' });
      await expect(connection).toContainText('Внешний цифровой двойник динамики');
      await expect(connection).toContainText('общей кинематики planner');
      if (preparedInputs) await expect(page.locator('#edge-inspector .prepared-origin')).toContainText('Подготовлено пользовательским Python');
      if (generatorStudy) await expect(page.locator('#edge-inspector .prepared-origin')).toContainText('генератор instruments');
      if (dependencyStudy) {
        const origin = page.locator('#edge-inspector .prepared-origin');
        await origin.getByText('Данные и окружение подготовки', { exact: true }).click();
        await expect(origin).toContainText('Входы и окружение связаны с объявлением генератора.');
        await expect(origin).toContainText('browser-script');
      }
      await page.screenshot({ path: path.join(output, 'antenna-twin.png'), fullPage: true });
      if (parameterStudy) {
        const parameters = page.locator('#edge-inspector .source-parameters');
        await parameters.getByRole('button', { name: 'Параметры генератора', exact: true }).click();
        await parameters.getByLabel('Горизонт генератора', { exact: true }).fill('240');
        await expect(parameters.getByLabel('Версия входа модели', { exact: true })).toHaveCount(0);
        await expect(parameters.getByLabel('Версия мира', { exact: true })).toHaveCount(0);
        let lost = false;
        const writes = [];
        await page.route('**/workspaces/*/parameters', async route => {
          if (route.request().method() !== 'POST') return route.continue();
          writes.push({ key: route.request().headers()['idempotency-key'], body: route.request().postDataJSON() });
          if (!lost) { lost = true; const response = await route.fetch(); if (!response.ok()) throw new Error('Parameter patch failed'); await route.abort(); }
          else await route.continue();
        });
        await parameters.getByRole('button', { name: 'Сохранить параметры в код', exact: true }).click();
        await expect(parameters.getByRole('status')).toContainText(/Failed to fetch|fetch|Network/);
        await parameters.getByLabel('Горизонт генератора', { exact: true }).fill('260');
        await parameters.getByRole('button', { name: 'Сохранить параметры в код', exact: true }).click();
        await expect(parameters.getByRole('status')).toContainText('Более новый текст оставлен черновиком');
        if (JSON.stringify(writes[0]) !== JSON.stringify(writes[1])) throw new Error('Lost parameter response changed the request/key');
        await expect(parameters.getByLabel('Горизонт генератора', { exact: true })).toHaveValue('260');
        await parameters.getByRole('button', { name: 'Сохранить параметры в код', exact: true }).click();
        await expect(parameters.getByRole('status')).toContainText('Параметры сохранены в личном коде');
        await page.unroute('**/workspaces/*/parameters');
        const source = await (await context.request.get(preparationInfo.workspaceURL + '/file?path=main.py')).json();
        if (!source.text.includes('horizon_s = 260') || !source.text.includes('# preserve my horizon comment')
            || !source.text.includes("project.get_item('user-program-v2')")) throw new Error('CST patch lost a comment or bound input name');
        const old = await (await context.request.get(projectURL + '/branches/work')).json();
        if (old.project.items['user-program'].data.horizon_s !== 180 || old.project.items['user-program-v2']) throw new Error('Source edit changed the accepted world');
        await page.screenshot({ path: path.join(output, 'generator-parameters.png'), fullPage: true });
        if (collectionStudy) {
          await page.getByRole('button', { name: 'Скрыть панель: Настройки', exact: true }).click();
          await page.getByRole('button', { name: 'Цели', exact: true }).click();
          const table = page.getByRole('region', { name: 'Список целей', exact: true });
          await table.getByRole('button', { name: 'Источник target', exact: true }).click();
          await expect(table.getByRole('tab', { name: 'Задания', exact: true })).toHaveAttribute('aria-selected', 'true');
          await expect(table.getByRole('region', { name: 'Объект наблюдения', exact: true })).toContainText('source:target');
          await table.getByRole('button', { name: 'Переопределить строку в коде', exact: true }).click();
          await table.locator('input[id$="_duration_s"]').fill('25');
          await table.getByRole('button', { name: 'Сохранить параметры в код', exact: true }).click();
          await expect(table.getByRole('status')).toContainText('Параметры сохранены в личном коде');
          const changed = await (await context.request.get(preparationInfo.workspaceURL + '/file?path=main.py')).json();
          if (!changed.text.includes('# Keep my row edits separate') || !changed.text.includes('common-exposure')) throw new Error('Row edit lost source context');
          await page.screenshot({ path: path.join(output, 'row-override.png'), fullPage: true });
          await page.getByRole('button',{name:'Мир и модели',exact:true}).click();
        }
        if (controlsStudy) {
          const controls = page.locator('#edge-inspector .generator-controls');
          await controls.getByRole('button', { name: 'Подготовить из кода', exact: true }).click();
          await controls.getByText('Параметры и файлы подготовки', { exact: true }).click();
          await controls.getByLabel('Seed подготовки', { exact: true }).fill('43');
          // Another client edits the generator settings in main.py in the same private Git workspace.
          const fileReply = await context.request.get(preparationInfo.workspaceURL + '/file?path=main.py');
          if (!fileReply.ok()) throw new Error(await fileReply.text());
          const { text, version } = await fileReply.json();
          const edited = text.replace(/(["']seed["']\s*:\s*)42/, (_, field)=>field+'41')
            .replace(/(["']environment["']\s*:\s*)\{\}/, '$1{"APS_USER_MODE": "shared-file-edit"}');
          expect(edited).toMatch(/["']seed["']\s*:\s*41/);
          expect(edited).toContain('shared-file-edit');
          const changed = await context.request.post(preparationInfo.workspaceURL + '/files', {
            headers: { ...headers, 'Idempotency-Key': 'concurrent-settings' },
            data: { version, changes: { 'main.py': edited } } });
          if (!changed.ok()) throw new Error(await changed.text());
          await controls.getByRole('button', { name: 'Перечитать подготовку', exact: true }).click();
          const conflict = controls.getByRole('alert').filter({ hasText: 'Настройки изменились' });
          await expect(conflict).toContainText('В файле: 41');
          await expect(conflict).toContainText('Ваш черновик: 43');
          await expect(controls.getByRole('button', { name: 'Сохранить настройки подготовки', exact: true })).toBeDisabled();
          await controls.getByRole('button', { name: 'Оставить значения черновика', exact: true }).click();
          await expect(controls.getByRole('textbox', { name: 'Переменные APS_USER (JSON)', exact: true })).toHaveValue('{"APS_USER_MODE":"shared-file-edit"}');
          let lost = false; const writes = [];
          await page.route('**/workspaces/*/generator', async route => {
            if (route.request().method() !== 'POST') return route.continue();
            writes.push({ key: route.request().headers()['idempotency-key'], body: route.request().postDataJSON() });
            if (!lost) { lost = true; const response = await route.fetch(); if (!response.ok()) throw new Error(await response.text()); await route.abort(); }
            else await route.continue();
          });
          await controls.getByRole('button', { name: 'Сохранить настройки подготовки', exact: true }).click();
          await expect(controls.getByRole('status')).toContainText(/fetch|Network/i);
          await controls.getByLabel('Seed подготовки', { exact: true }).fill('44');
          await controls.getByRole('button', { name: 'Повторить неподтверждённый запрос', exact: true }).click();
          await expect(controls.getByRole('status')).toContainText('новый текст оставлен черновиком');
          if (JSON.stringify(writes[0]) !== JSON.stringify(writes[1])) throw new Error('Generator retry changed body or key');
          await expect(controls.getByLabel('Seed подготовки', { exact: true })).toHaveValue('44');
          await controls.getByRole('button', { name: 'Сохранить настройки подготовки', exact: true }).click();
          await expect(controls.getByRole('status')).toContainText('Настройки записаны');
          await page.unroute('**/workspaces/*/generator');
          await controls.getByLabel('Файл данных', { exact: true }).selectOption('tuning.json');
          await controls.getByLabel('Содержимое файла данных', { exact: true }).fill('{"settle_s": 3}');
          await expect(controls.getByRole('button', { name: 'Закрепить сохранённую программу', exact: true })).toBeDisabled();
          await controls.getByRole('button', { name: 'Сохранить файл данных', exact: true }).click();
          await expect(controls.getByRole('status')).toContainText('Файл сохранён');
          await controls.getByText('Окружение и бюджет подготовки', { exact: true }).click();
          await controls.getByLabel('Время задания, с', { exact: true }).fill('25');
          await controls.getByLabel('Процессорное время, с', { exact: true }).fill('25');
          await controls.getByRole('button', { name: 'Закрепить сохранённую программу', exact: true }).click();
          await expect(controls.getByRole('button', { name: 'Запустить подготовку', exact: true })).toBeEnabled();
          const submitted = page.waitForResponse(response => response.url().endsWith('/scripts/jobs') && response.request().method() === 'POST');
          await controls.getByRole('button', { name: 'Запустить подготовку', exact: true }).click();
          const reply = await submitted;
          if (!reply.ok()) throw new Error(await reply.text());
          const queued = await reply.json();
          const pending = await (await context.request.get(preparationInfo.workspaceURL + '/jobs/' + queued.job_id)).json();
          if (!['QUEUED', 'WAITING_RESOURCE'].includes(pending.status)) throw new Error('Expected an unclaimed job, got ' + pending.status);
          if (errors.length) throw new Error(errors.join('\n'));
          await page.screenshot({ path: path.join(output, 'preparation-queued.png'), fullPage: true });
          await writeFile(path.join(output, 'queued.json'), JSON.stringify({ status: 'PASS', phase: 'browser_submit',
            project_id: initial.project_id, workspace_id: preparationInfo.workspaceURL.split('/').pop(), job_id: queued.job_id,
            inputs, errors, requests, browser: browser.version(), duration_ms: performance.now() - started,
            container_transport: 'MOCKED_PROTOCOL_FIXTURE', scientific_acceptance: false, target_acceptance: false }, null, 2));
          throw submittedOnly;
        }
        if (dependencyStudy) {
          const ws = await (await context.request.get(preparationInfo.workspaceURL)).json();
          const changed = await context.request.post(preparationInfo.workspaceURL + '/files', {
            headers: { ...headers, 'Idempotency-Key': 'tuning-change' },
            data: { version: ws.version, changes: { 'tuning.json': JSON.stringify({ settle_s: 3 }) } },
          });
          if (!changed.ok()) throw new Error(await changed.text());
        }
        const adopted = await runPreparation({ ...preparationInfo, label: 'prepare-world-v2' });
        preparationJob = adopted.job_id;
        const current = await (await context.request.get(projectURL + '/branches/work')).json();
        if (current.project.items['user-program-v2'].data.horizon_s !== 260 || current.project.items['user-program'].data.horizon_s !== 180)
          throw new Error('New generated world did not preserve the original version');
        if (collectionStudy && (current.project.items['user-program-v2'].data.observations[0].duration_s !== 25
            || current.project.items['user-program'].data.observations[0].duration_s !== 20)) throw new Error('Generated row edit changed original or was lost');
        if (dependencyStudy && (current.project.items['carrier-and-instruments-v2'].scenario.config.stations[0].settle_s !== 3
            || current.project.items['carrier-and-instruments'].scenario.config.stations[0].settle_s !== 2)) throw new Error('Data file did not reach the new physical input');
        inputs.world.name = 'user-program-v2'; inputs.source.name = 'carrier-and-instruments-v2';
        await page.getByRole('button', { name: 'Сменить проект', exact: true }).click();
        await page.getByRole('button', { name: 'Открыть рабочую ветвь', exact: true }).click();
        await page.getByRole('button', { name: 'Вычисления', exact: true }).click();
        await page.getByRole('tab', { name: 'Объекты', exact: true }).click();
        await expect(page.locator('.object-list').getByRole('button', { name: inputs.world.name + ' Мир', exact: true })).toBeVisible();
        if(!await page.locator('#input-object').isVisible())await page.getByText('Настроить вход вручную',{exact:true}).click();
        await page.getByLabel('Объект', { exact: true }).selectOption(inputs.world.name);
        {
          const input=page.getByLabel('Имя входа',{exact:true});
          if(await input.evaluate(el=>el.tagName==='SELECT'))await input.selectOption('world');
          else await input.fill('world');
        }
        await page.getByRole('button', { name: /^(Добавить|Изменить) вход$/ }).click();
        await page.getByRole('button', { name: 'Мир и модели', exact: true }).click();
        await page.getByLabel('Мир проекта', { exact: true }).selectOption(inputs.world.name);
        await page.getByRole('tab', { name: 'Объекты', exact: true }).click();
        await page.screenshot({ path: path.join(output, 'generated-world-v2.png'), fullPage: true });
      } else {
      await page.getByRole('button', { name: 'Скрыть панель: Настройки', exact: true }).click();
      }
    }
    await page.locator('.react-flow__node[data-id="instrument-model:receiver_a"]').click();
    await expect(page.locator('#edge-inspector')).toContainText('example-mounted-radiometer');
    await expect(page.locator('#edge-inspector')).toContainText('carrier-and-instruments');
    if (gallery) await page.screenshot({ path: path.join(output, 'instrument-inspector.png'), fullPage: true });
    await page.getByRole('button', { name: 'Скрыть панель: Настройки', exact: true }).click();
    await page.locator('.react-flow__node[data-id="calculation:measure_a"]').click();
    await page.getByLabel('Seed реализации измерений', { exact: false }).fill('19');
    const before = await (await context.request.get(branchURL)).json();
    expect(before.active_workflow).toBe(inputs.pipeline.name);
    await page.getByRole('button', { name: 'Вычисления', exact: true }).click();
    const saved = page.waitForResponse(response => response.url().endsWith('/configure') && response.request().method() === 'POST');
    const savedResponse = await saved;
    if (!savedResponse.ok()) throw new Error(await savedResponse.text());
    const accepted = await (await context.request.get(branchURL)).json();
    expect(accepted.revision).toBe((await savedResponse.json()).revision);
    expect(accepted.revision).not.toBe(before.revision);
    expect(accepted.active_workflow).toBe(before.active_workflow);
    expect(accepted.project.items[accepted.active_workflow].steps.measure_a.seed).toBe(19);
    const older = await (await context.request.get(branchURL, { params: { revision: before.revision } })).json();
    expect(older.project.items[older.active_workflow].steps.measure_a.seed).toBe(17);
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
      await page.getByRole('button', { name: 'IDE', exact: true }).click();
      await page.getByRole('button', { name: 'Инструменты IDE', exact: true }).click();
      await page.getByText('Принятый код вычислений', { exact: true }).click();
      await expect(page.getByRole('textbox', { name: 'workflow.py', exact: true })).toHaveValue(/PipelineDefinition/);
      await page.screenshot({ path: path.join(output, 'code.png'), fullPage: true });
      await page.getByRole('button', { name: 'Документация', exact: true }).click();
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
      await page.getByLabel('Тип объекта').selectOption('input:spacecraft_model');
      await page.locator('#edge-palette .module-panel > summary').click();
      const connection = page.locator('#edge-palette').getByRole('note', { name: 'Подключение цифрового двойника' });
      await connection.scrollIntoViewIfNeeded();
      await expect(connection).toContainText('Обмен L2 с внешним двойником');
      await page.screenshot({ path: path.join(output, 'spacecraft-twin.png'), fullPage: true });
      const after = await (await context.request.get(projectURL + '/branches/work')).json();
      if (before.revision !== after.revision) throw new Error('Opening the twin menu changed the accepted project');
    }
    if (goalStudy) {
      await page.getByRole('button', { name: 'Конструктор', exact: true }).click();
      await page.getByRole('button', { name: 'Мир и модели', exact: true }).click();
      await page.getByRole('tab', { name: 'Объекты', exact: true }).click();
      await page.getByLabel('Мир проекта', { exact: true }).selectOption('many-goals');
      await page.getByRole('tab', { name: 'Объекты', exact: true }).click();
      await expect(page.locator('.world-node-goals')).toHaveCount(1);
      await expect(page.locator('.world-node-goals')).toContainText('Задания: 1000, Источники: 1');
      await page.locator('.react-flow__node[data-id="goal-collection"]').click();
      const table = page.getByRole('region', { name: 'Список целей', exact: true });
      await expect(table.locator('tbody tr')).toHaveCount(50);
      await page.screenshot({ path: path.join(output, 'goals-table.png'), fullPage: true });
      await table.getByRole('button', { name: 'Источник target', exact: true }).first().click();
      await expect(table.getByRole('tab', { name: 'Задания', exact: true })).toHaveAttribute('aria-selected', 'true');
      await expect(table.getByRole('region', { name: 'Объект наблюдения', exact: true })).toContainText('source:target');
      await table.getByRole('button', { name: 'Открыть в каталоге источников', exact: true }).click();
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
      await page.getByRole('button',{name:'Мир и модели',exact:true}).click();
      await expect(table).toBeHidden();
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
      preparedInputs, parameterStudy, generatorStudy, collectionStudy, dependencyStudy, preparationJob, container_transport: preparedInputs ? 'MOCKED_PROTOCOL_FIXTURE' : null,
      scientific_acceptance: false, target_acceptance: false }, null, 2));
  } finally {
    await page.screenshot({ path: path.join(output, 'last.png'), fullPage: true });
    await writeFile(path.join(output, 'page.txt'), await page.locator('body').innerText());
  }
} catch (error) {
  if (error !== submittedOnly) throw error;
} finally {
  if (browser) await browser.close();
  try { process.kill(-child.pid, 'SIGTERM'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
  await Promise.race([new Promise(resolve => child.on('exit', resolve)), new Promise(resolve => setTimeout(resolve, 3000))]);
  try { process.kill(-child.pid, 'SIGKILL'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
  child.stdout.destroy(); child.stderr.destroy();
  await writeFile(path.join(output, 'server.log'), serverLog);
}
