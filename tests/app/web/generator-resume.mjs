// Reopen a fresh browser, adopt a persisted job from the inspector, then run its graph.
import { spawn } from 'node:child_process';
import { readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import { readJson } from './browser-read.mjs';

const [python, destination] = process.argv.slice(2), output = path.resolve(destination);
const queued = JSON.parse(await readFile(path.join(output, 'queued.json'), 'utf8'));
const fromIDE = queued.phase === 'hosted_ide_submit';
const sourceModel = fromIDE ? 'carrier-and-instruments-v2' : 'carrier-and-instruments';
const sourceWorld = fromIDE ? 'user-program-v2' : 'user-program';
const nextModel = fromIDE ? 'carrier-and-instruments-v3' : 'carrier-and-instruments-v2';
const nextWorld = fromIDE ? 'user-program-v3' : 'user-program-v2';
const expectedSettle = fromIDE ? 4 : 3;
const continued = JSON.parse(await readFile(path.join(output, 'continuation.json'), 'utf8'));
if (continued.job_id !== queued.job_id || continued.after !== 'COMPLETE') throw new Error('Run the queued job first');
const child = spawn(path.resolve(python), ['-I', 'tests/app/web/server.py', '--output', output, '--resume', '--script-environment'],
  { detached: true, stdio: ['ignore', 'pipe', 'pipe'] });
let serverLog = '', browser, page, resultPath;
const errors = [], requests = [], started = performance.now();
child.stdout.on('data', data => { serverLog += data; }); child.stderr.on('data', data => { serverLog += data; });
try {
  let url;
  for (let i = 0; i < 120; i++) {
    if (child.exitCode !== null) throw new Error(serverLog);
    try { url = JSON.parse(await readFile(path.join(output, 'server.json'), 'utf8')).url;
      if ((await fetch(url + '/health')).ok) break;
    } catch { /* Wait for this fixture's new listener. */ }
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  browser = await chromium.launch({ headless: true, args: ['--disable-dev-shm-usage'] });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  page = await context.newPage(); page.setDefaultTimeout(10000);
  page.on('pageerror', error => errors.push(String(error)));
  page.on('response', response => {
    if (response.url().includes('/api/v1/')) requests.push({ path: new URL(response.url()).pathname, status: response.status() });
    if (/\/jobs\/[a-f0-9]+\/result$/.test(response.url())) resultPath = response.url();
  });
  await page.goto(url + '/workbench/');
  await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль', { exact: true }).fill('bounded-browser-route-password');
  await page.getByRole('button', { name: 'Войти', exact: true }).click();
  const button = name => page.getByRole('button', { name, exact: true });
  await page.locator('[data-project-id="'+queued.project_id+'"]').getByRole('button', { name: 'Открыть рабочую ветвь', exact: true }).click();
  const base = '/api/v1/projects/' + queued.project_id + '/branches/work';
  await button('Мир и модели').click();
  const initial = await readJson(page,base);
  expect(initial.active_workflow).toBe(queued.inputs.pipeline.name);
  const objects=page.getByRole('tab', { name: 'Объекты', exact: true });
  if (await objects.getAttribute('aria-selected') !== 'true') await objects.click();
  await page.getByLabel('Мир проекта', { exact: true }).selectOption(sourceWorld);
  await page.getByRole('tab', { name: 'Объекты', exact: true }).click();
  await page.locator('.react-flow__node[data-id="model:' + sourceModel + '"]').click();
  const controls = page.locator('#edge-inspector .generator-controls');
  await controls.getByRole('button', { name: 'Подготовить из кода', exact: true }).click();
  await controls.getByLabel('Сохранённое задание подготовки', { exact: true }).selectOption(queued.job_id);
  await controls.getByRole('button', { name: 'Проверить подготовленный снимок', exact: true }).click();
  await expect(controls).toContainText(nextModel);
  await expect(controls).toContainText(nextWorld);
  await page.screenshot({ path: path.join(output, 'prepared-preview.png'), fullPage: true });
  const adoptedResponse = page.waitForResponse(response => /\/preparations\/[^/]+\/apply$/.test(response.url()) && response.request().method() === 'POST');
  await controls.getByRole('button', { name: 'Принять подготовленный снимок', exact: true }).click();
  const response = await adoptedResponse;
  if (!response.ok()) throw new Error(await response.text());
  const adopted = await response.json();
  const current = await readJson(page,base);
  expect(current.active_workflow).toBe(initial.active_workflow);
  if (current.project.items[sourceModel].scenario.config.stations[0].settle_s !== expectedSettle - 1
      || current.project.items[nextModel].scenario.config.stations[0].settle_s !== expectedSettle) throw new Error('New data lost or original changed');
  const origin = await readJson(page,base+'/preparation',{object_name:nextModel});
  if (origin.job_id !== queued.job_id || origin.execution.seed !== 44
      || origin.execution.environment.APS_USER_MODE !== 'shared-file-edit') throw new Error('Inspector edits did not reach the pinned preparation');
  await writeFile(path.join(output, 'accepted-origin.json'), JSON.stringify(origin, null, 2));
  await button('Вычисления').click();
  if (await objects.getAttribute('aria-selected') !== 'true') await objects.click();
  await expect(page.locator('.object-list').getByRole('button', { name: nextWorld + ' Мир', exact: true })).toBeVisible();
  if(!await page.locator('#input-object').isVisible())await page.getByText('Настроить вход вручную',{exact:true}).click();
  await page.getByLabel('Объект', { exact: true }).selectOption(nextWorld);
  {
    const input=page.getByLabel('Имя входа',{exact:true});
    if(await input.evaluate(el=>el.tagName==='SELECT'))await input.selectOption('world');
    else await input.fill('world');
  }
  await page.getByRole('button', { name: /^(Добавить|Изменить) вход$/ }).click();
  const savedResponse = page.waitForResponse(response => response.url().endsWith('/configure') && response.request().method() === 'POST');
  const saved = await savedResponse;
  if (!saved.ok()) throw new Error('Graph was not saved: ' + await saved.text());
  const {revision} = await saved.json();
  await expect(page.locator('.status-strip')).toContainText('Схема вычислений сохранена');
  expect(saved.request().postDataJSON().entity.name).toBe(initial.active_workflow);
  expect((await readJson(page,base)).active_workflow).toBe(initial.active_workflow);
  const bindings=await readJson(page,base+'/workflow-bindings',{object_name:initial.active_workflow,revision});
  expect(bindings.bindings.world).toBe(nextWorld);
  await button('Запустить').click();
  await expect(page.getByTestId('job-result')).toBeVisible({ timeout: 25000 });
  if (!resultPath) throw new Error('Worker result was not observed');
  const result = await readJson(page,resultPath);
  if (!Object.values(result.result.data.steps).every(step => step.status === 'COMPLETE')) throw new Error('Graph did not complete');
  if (errors.length) throw new Error(errors.join('\n'));
  await writeFile(path.join(output, 'result.json'), JSON.stringify(result, null, 2));
  await writeFile(path.join(output, 'report.json'), JSON.stringify({ status: 'PASS', phase: 'browser_resume_and_graph',
    project_id: queued.project_id, source_revision: adopted.revision, accepted_revision: result.revision,
    preparationJob: queued.job_id, dependencyStudy: true, controlsStudy: true, fromIDE,
    browser: browser.version(), duration_ms: performance.now() - started, errors, requests,
    container_transport: 'MOCKED_PROTOCOL_FIXTURE', scientific_acceptance: false, target_acceptance: false }, null, 2));
} finally {
  if (page) { await page.screenshot({ path: path.join(output, 'resume-last.png'), fullPage: true });
    await writeFile(path.join(output, 'resume-page.txt'), await page.locator('body').innerText()); }
  if (browser) await browser.close();
  try { process.kill(-child.pid, 'SIGTERM'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
  await Promise.race([new Promise(resolve => child.once('exit', resolve)), new Promise(resolve => setTimeout(resolve, 3000))]);
  try { process.kill(-child.pid, 'SIGKILL'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
  child.stdout.destroy(); child.stderr.destroy();
  await writeFile(path.join(output, 'server-resume.log'), serverLog);
}
