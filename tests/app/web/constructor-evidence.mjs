import { createHash } from 'node:crypto';
import path from 'node:path';
import { writeFile } from 'node:fs/promises';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [url, output, project, branch, revision, graph, title, steps] = process.argv.slice(2);
const viewport = { width: 1720, height: 980 };
const browser = await chromium.launch({ args: ['--disable-dev-shm-usage'] });
const page = await browser.newPage({ viewport });
page.setDefaultTimeout(7000);
const images = [], errors = [];
page.on('pageerror', e => errors.push(String(e)));
const button = name => page.getByRole('button', { name, exact: true });
async function capture(file, caption) {
  const png = await page.screenshot({ path: path.join(output, file), animations: 'disabled' });
  images.push({ file, caption, sha256: createHash('sha256').update(png).digest('hex') });
}
try {
  await page.goto(url + '/workbench/');
  await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль', { exact: true }).fill('bounded-browser-route-password');
  await button('Войти').click();
  await page.getByLabel('Найти проект').fill(project);
  await expect(page.locator('.project-list li')).toHaveCount(1);
  await page.getByLabel('Рабочая ветвь').fill(branch);
  await button('Открыть рабочую ветвь').click();
  const palette = page.getByRole('tab', { name: 'Объекты', exact: true });
  await palette.click();
  await button(graph + ' PipelineDefinition').click();
  if (await palette.getAttribute('aria-selected') === 'true') await palette.click();
  const canvas = page.locator('.react-flow:visible'), nodes = canvas.locator('.react-flow__node');
  for (const id of JSON.parse(steps)) await expect(canvas.locator('.react-flow__node').filter({ visible: true }).and(page.locator('[data-id="' + id + '"]'))).toHaveCount(1);
  await canvas.locator('.react-flow__controls-fitview').click();
  await expect.poll(async () => canvas.evaluate(el => {
    const bounds = el.getBoundingClientRect();
    return [...el.querySelectorAll('.react-flow__node')].every(n => {
      const r = n.getBoundingClientRect();
      return r.width > 40 && r.left >= bounds.left && r.right <= bounds.right && r.top >= bounds.top && r.bottom <= bounds.bottom;
    });
  })).toBe(true);
  const labels = await nodes.evaluateAll(els => els.map(n => ({ id: n.dataset.id, label: n.innerText })));
  const edges = await canvas.locator('.react-flow__edge').evaluateAll(els => els.map(n => n.dataset.id || n.id));
  await capture('graph.png', 'Вычисления и связи');
  const programs = canvas.getByRole('button', { name: /^Цели ·/ });
  for (let i = 0; i < await programs.count(); i++) {
    await programs.nth(i).click();
    const dialog = page.getByRole('dialog', { name: 'Программа действий' });
    await expect(dialog.locator('tbody tr').first()).toBeVisible();
    await capture('goals-' + (i + 1) + '.png', 'Цели, ресурсы и окна');
    await dialog.getByRole('tab', { name: 'Источники' }).click();
    if (await dialog.locator('tbody tr').count()) await capture('sources-' + (i + 1) + '.png', 'Источники и привязки');
    await dialog.getByRole('button', { name: 'Закрыть таблицу целей' }).click();
  }
  await button('Мир и модели').click();
  const world = page.locator('.world-canvas');
  // A project may contain several worlds. Only show a world whose name occurs
  // in the selected graph's input bindings, as displayed by the constructor.
  const worldName = (await page.locator('.board-modes span').allTextContents())[0]?.split(' · ')[0];
  const inputs = labels.filter(n => !JSON.parse(steps).includes(n.id));
  if (worldName && inputs.some(n => n.label.split('\n').some(line => line === worldName))) {
    await expect(world.locator('.world-node').first()).toBeVisible();
    await world.locator('.react-flow__controls-fitview').click();
    await capture('world.png', 'Мир, приборы и модели');
  }
  const head = await page.request.get(url + '/api/v1/projects/' + project + '/branches/' + branch);
  if (!head.ok() || (await head.json()).revision !== revision || errors.length) throw Error('Changed revision or browser error');
  await writeFile(path.join(output, 'receipt.json'), JSON.stringify({ title, project, branch, revision, graph, viewport,
    browser: browser.version(), nodes: labels, edges, images, errors }, null, 2) + '\n');
} finally { await browser.close(); }
