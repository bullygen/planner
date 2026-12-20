import { startServer } from './browser-server.mjs';
import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [python, destination] = process.argv.slice(2);
const output = path.resolve(destination); await mkdir(output, { recursive: true });
const fixtureServer = startServer(python, output);
let browser, report;
const errors = [];
try {
  const url = await fixtureServer.ready();
  browser = await chromium.launch({ headless: true, args: ['--disable-dev-shm-usage'] });
  const context = await browser.newContext({ viewport: { width: 1366, height: 768 } });
  const page = await context.newPage(); page.setDefaultTimeout(8000);
  page.on('pageerror', error => errors.push(String(error)));
  page.on('console', event => { if (event.type() === 'error' && !event.text().includes('401')) errors.push(event.text()); });
  try {
    await page.goto(url + '/workbench/');
    await page.getByLabel('Имя пользователя').fill('route-owner'); await page.getByLabel('Пароль', { exact: true }).fill('bounded-browser-route-password');
    await page.getByRole('button', { name: 'Войти', exact: true }).click();
    await page.getByLabel('Название проекта').fill('Project context'); await page.getByRole('button', { name: 'Создать проект', exact: true }).click();
    await page.getByRole('button', { name: 'Создать мой вариант', exact: true }).click();
    const projects = await (await context.request.get(url + '/api/v1/projects')).json();
    const project = projects.find(item => item.title === 'Project context').id;
    const api = url + '/api/v1/projects/' + project;
    const session = await (await context.request.get(url + '/api/session')).json();
    let revision = (await (await context.request.get(api + '/branches/work')).json()).revision;
    async function configure(entity) {
      const response = await context.request.post(api + '/branches/work/configure', { headers: { 'X-CSRF-Token': session.csrf_token },
        data: { base_revision: revision, entity } });
      if (response.status() !== 200) throw new Error(await response.text());
      revision = (await response.json()).revision;
    }
    const runtime = await (await context.request.get(api + '/runtime-catalogue')).json();
    const definitions = Object.values(runtime.catalogue.operations);
    const steps = {};
    for (const level of ['L1', 'L2', 'L3', 'L4', 'L5']) {
      const entry = definitions.find(item => (item.contract.role === level || item.contract.role.startsWith(level + '.')
        || level === 'L5' && item.contract.role === 'training'));
      if (!entry) throw new Error('No declared operation at ' + level);
      steps['block_' + level] = { operation: entry.contract.operation, obj: '@input',
        attributes: entry.contract.task ? { task: entry.contract.task } : {} };
    }
    await configure({ type: 'ModelSnapshot', name: 'spacecraft', domain: 'spacecraft', epoch_utc: '2026-01-01T00:00:00Z',
      horizon_s: 60, time_quantum_s: 1, profile: { type: 'EngineProfile', name: 'project-engines',
        outer: 'nsga', scheduler: 'gds', twin: 'soap', observation: 'ariadna_nominal', science: 'workflow_science' } });
    await configure({ type: 'PipelineDefinition', name: 'declared_flow', steps });
    await page.getByRole('button', { name: 'Документация', exact: true }).click();
    await page.getByRole('button', { name: 'Текущий проект', exact: true }).click();
    await expect(page.getByRole('region',{name:'Контекст текущего проекта'})).toHaveAttribute('data-revision',revision);
    await expect(page.getByTestId('selected-engines')).toContainText('gds');
    for (const level of ['L1', 'L2', 'L3', 'L4', 'L5']) await expect(page.getByTestId('project-blocks')).toContainText(level);
    await page.getByRole('button', { name: /^project-engines/ }).click();
    await expect(page.getByTestId('object-inspector')).toContainText('ID планировщика L2');
    await expect(page.getByTestId('object-inspector').locator('[data-path="scheduler"] pre')).toHaveText('gds');
    await page.screenshot({ path: path.join(output, 'engines-fields.png'), fullPage: true });
    const before = revision;
    await configure({ type: 'DataProduct', name: 'new_signal', format_id: 'context-input', data: { value: 9, label: '<img src=x>' } });
    await expect(page.getByRole('region',{name:'Контекст текущего проекта'})).toHaveAttribute('data-revision',revision);
    if (revision === before) throw new Error('Revision did not change');
    await page.getByRole('button', { name: /^new_signal/ }).click();
    await page.getByTestId('object-inspector').locator('[data-path="data"] > div > details > summary').click();
    await expect(page.getByTestId('object-inspector').locator('[data-path="data/value"] pre')).toHaveText('9');
    const label = page.getByTestId('object-inspector').locator('[data-path="data/label"]');
    await expect(label.locator('pre')).toContainText('<img src=x>');
    await expect(label.locator('img')).toHaveCount(0);
    if (errors.length) throw new Error(errors.join('\n'));
    await page.screenshot({ path: path.join(output, 'live-object.png'), fullPage: true });
    report = { status: 'PASS', project_id: project, revision, declared_levels: ['L1', 'L2', 'L3', 'L4', 'L5'],
      engine_profile_visible: true, field_help_visible: true, live_object_visible: true, browser_errors: errors,
      scientific_jobs_started: 0, scope: 'configuration inspection; declared graph was not executed' };
  } finally {
    await page.screenshot({ path: path.join(output, 'last-page.png'), fullPage: true });
    await writeFile(path.join(output, 'page.txt'), await page.locator('body').innerText());
    await writeFile(path.join(output, 'browser-errors.json'), JSON.stringify(errors, null, 2));
  }
} finally {
  if (browser) await browser.close();
  await fixtureServer.stop();
}
await writeFile(path.join(output, 'report.json'), JSON.stringify(report, null, 2));
