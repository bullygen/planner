// Read the persisted outcome of a real native coverage refusal through the project history.
import { readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [url, output] = process.argv.slice(2);
const control = JSON.parse(await readFile(path.join(output, 'negative-eop.json'), 'utf8'));
const browser = await chromium.launch({ headless: true, args: ['--disable-dev-shm-usage'] });
try {
  const page = await browser.newPage({ viewport: { width: 1450, height: 950 } });
  await page.goto(url + '/workbench/');
  await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль', { exact: true }).fill('bounded-browser-route-password');
  await page.getByRole('button', { name: 'Войти', exact: true }).click();
  const project = page.locator('.project-list li').filter({ has: page.getByText(control.job.project_id, { exact: true }) });
  await project.getByRole('button', { name: 'История проекта', exact: true }).click();
  await page.getByLabel('Ветвь проекта').selectOption('coverage-control');
  await expect(page.getByLabel('Состояние проекта')).toHaveValue(control.job.revision);
  await page.getByText('Вычисления', { exact: true }).click();
  await page.locator('[data-run="'+control.job.job_id+'"]').getByRole('button',{name:'Открыть результат',exact:true}).click();
  const result = page.getByRole('region', { name: 'Результат вычислений' });
  await expect(result).toContainText('Состояние вычислений, FAILED');
  await expect(result.getByRole('row').filter({ hasText: control.diagnostic })).toContainText('measure');
  await expect(result.getByRole('row').filter({ hasText: 'estimate' })).toContainText('SKIPPED');
  await result.scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(output, 'native-coverage-refusal.png') });
  await writeFile(path.join(output, 'browser-refusal.json'), JSON.stringify({ status: 'PASS', job: control.job,
    graph_status: 'FAILED', measure: control.diagnostic, estimate: 'SKIPPED', measured_from_saved_result: true }, null, 2));
} finally { await browser.close(); }
