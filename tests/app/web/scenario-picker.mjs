// Run against the full local Docker installation. Each run creates a private test account and nine projects.
import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const browser = await chromium.launch({ args: ['--disable-dev-shm-usage'] });
try {
  const page = await browser.newPage({ viewport: { width: 1500, height: 960 } });
  await page.addInitScript(() => {
    window.inputCounts = { clicks: 0, fields: 0 };
    document.addEventListener('click', () => window.inputCounts.clicks++, true);
    document.addEventListener('input', () => window.inputCounts.fields++, true);
  });
  const button = name => page.getByRole('button', { name, exact: true });
  await page.goto('http://127.0.0.1:8080/workbench/');
  await expect(page.getByRole('heading', { name: 'Вход в APS' })).toBeVisible();
  await button('Создать аккаунт').click();
  await page.getByLabel('Имя пользователя').fill('scenario-e2e-' + randomBytes(6).toString('hex'));
  await page.getByLabel('Пароль', { exact: true }).fill(randomBytes(24).toString('hex'));
  await button('Зарегистрироваться').click();
  await expect(page.getByRole('heading', { name: 'Проекты APS' })).toBeVisible();

  for (let index = 1; index <= 9; index++) {
    const scenario = 'S0' + index;
    await page.evaluate(() => { window.inputCounts = { clicks: 0, fields: 0 }; });
    await button('Загрузить готовый сценарий').click();
    const dialog = page.getByRole('dialog', { name: 'Новый проект из сценария' });
    await expect(dialog.getByRole('button', { name: /^S0[1-9] ·/ })).toHaveCount(9);
    const created = page.waitForResponse(response => response.request().method() === 'POST'
      && new URL(response.url()).pathname === '/api/v1/projects');
    await dialog.getByRole('button', { name: new RegExp('^' + scenario + ' ·') }).click();
    const response = await created;
    assert.ok(response.ok(), scenario + ' HTTP ' + response.status());
    const project = await response.json();
    await expect(button('Конструктор')).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByLabel('Имя версии графа')).toHaveValue(project.graph);
    await expect(page.locator('.world-canvas .react-flow__node[data-id^="component:"]').first()).toBeVisible();
    const branch = await page.evaluate(async ({ project_id, branch_id }) => {
      const result = await fetch('/api/v1/projects/' + project_id + '/branches/' + branch_id);
      if (!result.ok) throw Error('HTTP ' + result.status);
      return result.json();
    }, project);
    assert.equal(branch.branch_id, 'work');
    assert.equal(branch.revision, project.revision);
    assert.ok(branch.access.capabilities.includes('edit'));
    const world = branch.project.items[project.world].data;
    const steps = Object.keys(branch.project.items[project.graph].steps).length;
    assert.ok(world.components.length && world.model_bindings.length && steps);
    assert.deepEqual(await page.evaluate(() => window.inputCounts), { clicks: 2, fields: 0 });
    console.log(scenario, project.project_id, project.revision, '2 клика, 1 диалог, 0 полей',
      '· компонентов', world.components.length, '· шагов', steps);
  }
} finally {
  await browser.close();
}
