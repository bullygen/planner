import { readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [url, directory, branch] = process.argv.slice(2);
const initial = JSON.parse(await readFile(path.join(directory, 'queued.json'), 'utf8'));
const graph = initial.graph ?? 'eop-network', revised = initial.board_graph ?? 'eop-seed-43';
const browser = await chromium.launch({ headless: true, args: ['--disable-dev-shm-usage'] });
const page = await browser.newPage({ viewport: { width: 1500, height: 950 } });
const errors = [];
page.on('pageerror', e => errors.push(String(e)));
page.setDefaultTimeout(9000);
const button = name => page.getByRole('button', { name, exact: true });
try {
  await page.goto(url + '/workbench/');
  await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль', { exact: true }).fill('bounded-browser-route-password');
  await button('Войти').click();
  const card = page.locator('.project-list li').filter({ hasText: initial.project_id }).filter({ has: page.getByText(initial.project_id, { exact: true }) });
  await card.getByRole('button', { name: 'Входные файлы', exact: true }).click();
  await button('linux_p1550p2650.440t').click();
  const refs = JSON.parse(await readFile(path.join(directory, 'local-inputs.json'), 'utf8'));
  await expect(page.getByLabel('ArtifactRef')).toHaveValue(new RegExp(refs.ephemeris.sha256));
  await page.getByLabel('Научный файл').setInputFiles({ name: 'notes.txt', mimeType: 'text/plain', buffer: Buffer.from('Control exposure: 25 s\n') });
  await button('Загрузить файл').click();
  await expect(button('notes.txt')).toBeVisible();
  await page.screenshot({ path: path.join(directory, 'pinned-inputs.png') });
  await button('К проектам').click();
  await page.getByLabel('Рабочая ветвь').fill(branch);
  await card.getByRole('button', { name: 'Открыть рабочую ветвь', exact: true }).click();
  const palette = page.getByRole('tab', { name: 'Объекты', exact: true });
  await palette.click();
  await page.locator('.object-list').getByRole('button', { name: graph + ' PipelineDefinition', exact: true }).click();
  if (await palette.getAttribute('aria-selected') === 'true') await palette.click();
  for (const node of initial.nodes) await expect(page.locator('.react-flow__node[data-id="' + node + '"]')).toHaveCount(1);
  await page.locator('.react-flow__node[data-id="measure"]').click();
  await page.getByText('Все поля шага (JSON)', { exact: true }).click();
  const input = page.getByLabel('Шаг', { exact: true });
  const step = JSON.parse(await input.inputValue());
  if (step.attributes.seed !== 42) throw Error('Expected the accepted measurement seed');
  step.attributes.seed = 43;
  await input.fill(JSON.stringify(step, null, 2));
  await button('Применить поля').click();
  await page.getByLabel('Имя версии графа', { exact: true }).fill(revised);
  const saving = page.waitForResponse(r => r.url().endsWith('/configure') && r.request().method() === 'POST');
  await button('Сохранить граф').click();
  const saved = await saving;
  if (!saved.ok()) throw Error(await saved.text());
  const revision = (await saved.json()).revision;
  await expect(page.locator('.status-strip')).toContainText('Граф сохранён');
  await page.getByRole('tab', { name: 'Запуск', exact: true }).click();
  for (const [label, value] of [['Память, MiB', '512'], ['Число CPU', '1'], ['Время задания, с', '45'], ['Процессорное время, с', '45']])
    await page.getByLabel(label, { exact: true }).fill(value);
  const submitting = page.waitForResponse(r => r.url().endsWith('/jobs') && r.request().method() === 'POST');
  await button('Запустить').click();
  const response = await submitting;
  if (!response.ok()) throw Error(await response.text());
  const job = await response.json();
  if (job.revision !== revision || !job.job_id || errors.length) throw Error('Unverified browser submission ' + errors.join(','));
  await writeFile(path.join(directory, 'board-job.json'), JSON.stringify({ status: 'QUEUED', ...job, browser: browser.version(),
    branch, graph: revised, source_revision: initial.revision, seed: 43, nodes: initial.nodes, errors }, null, 2));
  await page.screenshot({ path: path.join(directory, 'eop-board.png') });
} finally {
  await writeFile(path.join(directory, 'eop-board.txt'), await page.locator('body').innerText());
  await browser.close();
}
