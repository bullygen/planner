// Run against the full local Docker installation. Each run creates a private test account and nine projects.
import assert from 'node:assert/strict';
import { registerAccount } from './example-account.mjs';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import { readJson } from './browser-read.mjs';

const origin = process.argv[2] ?? 'http://127.0.0.1:8080';
const browser = await chromium.launch({ args: ['--disable-dev-shm-usage'] });
try {
  const page = await browser.newPage({ viewport: { width: 1500, height: 960 } });
  await page.addInitScript(() => {
    window.inputCounts = { clicks: 0, fields: 0 };
    document.addEventListener('click', () => window.inputCounts.clicks++, true);
    document.addEventListener('input', () => window.inputCounts.fields++, true);
  });
  const button = name => page.getByRole('button', { name, exact: true });
  await page.goto(origin+'/workbench/');
  await registerAccount(page);

  for (let index = 1; index <= 9; index++) {
    const example = 'S0' + index;
    await page.evaluate(() => { window.inputCounts = { clicks: 0, fields: 0 }; });
    await button('Открыть учебный пример').click();
    const dialog = page.getByRole('dialog', { name: 'Новый проект из учебного примера' });
    await expect(dialog.getByRole('button', { name: /^S0[1-9]\./ })).toHaveCount(9);
    const created = page.waitForResponse(response => response.request().method() === 'POST'
      && new URL(response.url()).pathname === '/api/v1/projects');
    await dialog.getByRole('button', { name: new RegExp('^' + example + '\\.') }).click();
    const response = await created;
    assert.ok(response.ok(), response.ok() ? '' : example + ' HTTP ' + response.status() + ' ' + (await response.text()).slice(0,500));
    const project = await response.json();
    await expect(button('Конструктор')).toHaveAttribute('aria-pressed', 'true');
    await expect(page.locator('.world-canvas .react-flow__node[data-id^="component:"]').first()).toBeVisible();
    const branch = await readJson(page,'/api/v1/projects/' + project.project_id + '/branches/' + project.branch_id);
    assert.equal(branch.branch_id, 'work');
    assert.equal(branch.revision, project.revision);
    assert.equal(branch.active_workflow, project.graph);
    assert.ok(branch.access.capabilities.includes('edit'));
    const world = branch.project.items[project.world].data;
    const steps = Object.keys(branch.project.items[project.graph].steps).length;
    assert.ok(world.components.length && world.model_bindings.length && steps);
    assert.deepEqual(await page.evaluate(() => window.inputCounts), { clicks: 2, fields: 0 });
    console.log(example, project.project_id, project.revision, '2 клика, 1 диалог, 0 полей',
      'компонентов', world.components.length, 'шагов', steps);
  }
} finally {
  await browser.close();
}
