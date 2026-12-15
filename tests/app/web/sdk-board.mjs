// Open the installed SDK's published graph in a fresh Chromium session.
import { readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import { readJson } from './browser-read.mjs';

const [url, output] = process.argv.slice(2);
const submitted = JSON.parse(await readFile(path.join(output, 'sdk-pipeline.json'), 'utf8'));
const browser = await chromium.launch({ headless: true, args: ['--disable-dev-shm-usage'] });
const page = await browser.newPage({ viewport: { width: 1600, height: 950 } });
const errors = [];
page.on('pageerror', e => errors.push(String(e)));
page.setDefaultTimeout(8500);
try {
  await page.goto(url + '/workbench/');
  await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль', { exact: true }).fill('bounded-browser-route-password');
  await page.getByRole('button', { name: 'Войти', exact: true }).click();
  await page.locator('[data-project-id="'+submitted.job.project_id+'"]')
    .getByRole('button', { name: 'Открыть рабочую ветвь', exact: true }).click();
  const branchURL = '/api/v1/projects/' + submitted.job.project_id + '/branches/work';
  const before = await readJson(page,branchURL);
  expect(before.active_workflow).toBe(submitted.graph);
  expect(before.revision).toBe(submitted.job.revision);
  await page.getByRole('button', { name: 'Вычисления', exact: true }).click();
  for (const id of Object.keys(submitted.source_map)) {
    await expect(page.locator('.react-flow__node[data-id="' + id + '"]')).toHaveCount(1);
  }
  await page.locator('.react-flow__node[data-id="measure_a"]').click();
  await page.getByRole('button', { name: 'IDE', exact: true }).click();
  await page.getByRole('button', { name: 'Инструменты IDE', exact: true }).click();
  await page.getByText('Принятый код вычислений', { exact: true }).click();
  const navigation = page.getByRole('navigation', { name: 'Шаги в исходнике' });
  await expect(navigation.getByRole('button', { name: 'measure_a', exact: true })).toHaveAttribute('aria-pressed', 'true');
  const text = page.getByRole('textbox', { name: 'main.py', exact: true });
  await expect(text).toHaveValue(/# Личный комментарий вне графа/);
  if (await text.inputValue() !== await readFile(path.join(output, 'sdk-source/main.py'), 'utf8')) throw new Error('Different SDK file');
  await navigation.getByRole('button', { name: 'Показать блок на доске' }).click();
  const seed = page.getByLabel('Seed реализации измерений', { exact: false });
  await expect(seed).toHaveValue('17');
  await seed.fill('29');
  const saving = page.waitForResponse(r => r.url().endsWith('/configure') && r.request().method() === 'POST');
  await page.getByRole('button', { name: 'Сохранить вычисления', exact: true }).click();
  const response = await saving;
  if (!response.ok()) throw new Error(await response.text());
  const receipt = await response.json();
  const after = await readJson(page,branchURL);
  expect(after.revision).toBe(receipt.revision);
  expect(after.revision).not.toBe(before.revision);
  expect(after.active_workflow).toBe(before.active_workflow);
  expect(response.request().postDataJSON().entity.name).toBe(submitted.graph);
  const pinned=await readJson(page,branchURL,{revision:submitted.job.revision});
  expect(pinned.project.items[submitted.graph].steps.measure_a.attributes.seed).toBe(17);
  expect(after.project.items[after.active_workflow].steps.measure_a.attributes.seed).toBe(29);
  if (errors.length) throw new Error(errors.join('\n'));
  await page.screenshot({ path: path.join(output, 'sdk-board.png') });
  await writeFile(path.join(output, 'sdk-board.json'), JSON.stringify({ status: 'PASS', browser: browser.version(),
    source_revision: submitted.job.revision, source_sha256: submitted.source_hash, revision: receipt.revision,
    graph: after.active_workflow, node: 'measure_a', previous_seed: 17, seed: 29, errors }, null, 2));
} finally {
  await writeFile(path.join(output, 'sdk-board-page.txt'), await page.locator('body').innerText());
  await browser.close();
}
