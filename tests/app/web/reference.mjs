// Read actual packaged manuals/tutorials and verify a downloaded program byte-for-byte.
import { spawn } from 'node:child_process';
import assert from 'node:assert/strict';
import { glob, mkdir, readFile, writeFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import path from 'node:path';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [python, destination] = process.argv.slice(2);
const output = path.resolve(destination);
await mkdir(output, { recursive: true });
const child = spawn(path.resolve(python), ['-I', 'tests/app/web/server.py', '--output', output], { detached: true, stdio: ['ignore', 'pipe', 'pipe'] });
let log = '', browser, report;
child.stdout.on('data', value => { log += value; }); child.stderr.on('data', value => { log += value; });
const errors = [];
try {
  let url;
  for (let index = 0; index < 100; index++) {
    if (child.exitCode !== null) throw new Error(log);
    try { url = JSON.parse(await readFile(path.join(output, 'server.json'), 'utf8')).url;
      if ((await fetch(url + '/health')).ok) break; } catch { /* startup */ }
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  browser = await chromium.launch({ headless: true, args: ['--disable-dev-shm-usage'] });
  const context = await browser.newContext({ viewport: { width: 1366, height: 768 } });
  const page = await context.newPage(); page.setDefaultTimeout(8000);
  await page.addInitScript(() => {
    window.__apsEvents = [];
    const Native = window.EventSource;
    window.EventSource = class extends Native {
      constructor(...args) {
        super(...args);
        for (const kind of ['docs.saved', 'revision.changed']) this.addEventListener(kind, event => window.__apsEvents.push(JSON.parse(event.data)));
      }
    };
  });
  page.on('pageerror', error => errors.push(String(error)));
  page.on('console', event => { if (event.type() === 'error' && !/401|409/.test(event.text())) errors.push(event.text()); });
  try {
    await page.goto(url + '/workbench/');
    await page.getByLabel('Имя пользователя').fill('route-owner');
    await page.getByLabel('Пароль', { exact: true }).fill('bounded-browser-route-password');
    await page.getByRole('button', { name: 'Войти', exact: true }).click();
    await page.getByLabel('Название проекта').fill('Library reference');
    await page.getByRole('button', { name: 'Создать проект', exact: true }).click();
    await page.getByRole('button', { name: 'Создать мой вариант', exact: true }).click();
    await page.getByRole('button', { name: 'Документация', exact: true }).click();
    const navigation = page.locator('.reference-navigation');
    const search = page.getByLabel('Поиск по справке');
    const matches = navigation.locator('li button');
    const more = navigation.getByRole('button', { name: 'Показать ещё', exact: true });
    const reader = page.locator('.reference-reader');
    const follow = name => reader.getByRole('link', { name, exact: true }).click();
    const appBook = () => navigation.getByRole('button', { name: 'Руководство приложения' }).click();
    async function experiment() {
      await appBook();
      await follow('Соберите мир и подключите модели');
      await expect(reader.locator('> .subtle')).toHaveText('docs/app/guide/experiment.md');
    }
    const tree = page.getByRole('navigation', { name: 'Файлы документации' });
    await expect(tree).toBeVisible();
    const publicFiles = (await Array.fromAsync(glob('docs/**/*.md'))).filter(name =>
      !name.includes('/agents/') && !name.includes('/personal/') && !/\/sources\/(articles|project)\//.test(name));
    const links = await tree.locator('[data-document]').evaluateAll(nodes => nodes.map(node => node.dataset.document));
    assert.deepEqual(links.sort(), publicFiles.sort());
    await tree.locator('[data-folder="docs/app"] > summary').click();
    await tree.locator('[data-folder="docs/app/guide"] > summary').click();
    await tree.locator('[data-document="docs/app/guide/code.md"]').click();
    await expect(reader.locator('> .subtle')).toHaveText('docs/app/guide/code.md');
    await expect(tree.locator('[aria-current=page]')).toHaveAttribute('data-document','docs/app/guide/code.md');
    for (const width of [1366, 1920]) {
      await page.setViewportSize({width,height:width===1366 ? 768 : 1080});
      await expect(tree.locator('[aria-current=page]')).toBeInViewport();
      await page.screenshot({path:path.join(output,'docs-'+width+'.png')});
    }
    await page.setViewportSize({width:1366,height:768});
    await experiment();
    await expect(tree.locator('[aria-current=page]')).toHaveAttribute('data-document','docs/app/guide/experiment.md');
    await search.fill('planner');
    await expect(matches).toHaveCount(30);
    const count = Number((await navigation.locator(':scope > small').innerText()).split(':').at(-1));
    assert.ok(count > 30);
    const cycles = reader.getByRole('link', { name: 'трёх циклов S05' });
    assert.deepEqual({ nextPage: await more.isVisible(), newTab: await cycles.getAttribute('target') },
      { nextPage: true, newTab: null });
    for (let offset = 30; offset < count; offset += 30) {
      await more.click();
      await expect(matches).toHaveCount(Math.min(count, offset + 30));
    }
    await expect(more).toHaveCount(0);
    assert.equal(new Set(await matches.locator('small').allTextContents()).size, count);
    await search.fill('S05/main.py');
    await expect(matches).not.toHaveCount(count);
    await expect(matches.filter({hasText: 'tutorials/scenarios/S05/main.py'})).toHaveCount(1);
    await search.fill('');
    await cycles.click();
    await expect(reader.getByRole('heading', { name: 'Запись, контакт и подтверждение доставки' })).toBeInViewport();
    await experiment();
    await follow('наземного наблюдателя S09');
    await expect(reader.getByRole('heading', { name: 'Наземный наблюдатель и пункт приёма' })).toBeInViewport();
    await appBook();
    await follow('Установка и работа сервера');
    await follow('Профили, HTTPS и резервная копия');
    await expect(reader.getByRole('heading', { name: 'Изолированные профили local и server' })).toBeInViewport();
    await follow('Проверка установки');
    await expect(reader.locator('h1')).toHaveText('Проверка установки');
    assert.equal(context.pages().length, 1);
    await page.getByRole('button', { name: 'Руководство planner', exact: true }).click();
    await expect(page.locator('.reference-reader h1')).toHaveText('Библиотека planner');
    await page.getByRole('link', { name: 'примера Python API', exact: true }).click();
    await expect(page.locator('.reference-reader > .subtle')).toContainText('docs/planner/architecture/API.md');
    await expect(page.locator('.reference-reader pre').first()).toBeVisible();
    await page.screenshot({ path: path.join(output, 'api-manual.png'), fullPage: true });
    await page.getByRole('button', { name: 'Туториалы planner', exact: true }).click();
    await page.getByRole('link', { name: '01. Блок наблюдений и перенос сеанса', exact: true }).click();
    await expect(page.getByTestId('reference-code')).toContainText('def main()');
    const downloading = page.waitForEvent('download');
    await page.getByRole('link', { name: 'Скачать исходник', exact: true }).click();
    const download = await downloading;
    if (download.suggestedFilename() !== '01_hierarchy.py') throw new Error('Unexpected filename');
    await download.saveAs(path.join(output, 'downloaded.py'));
    const actual = await readFile(path.join(output, 'downloaded.py'));
    const original = await readFile('tutorials/antenna/01_hierarchy.py');
    if (!actual.equals(original)) throw new Error('Tutorial source changed during delivery');
    await page.screenshot({ path: path.join(output, 'tutorial.png'), fullPage: true });
    const copy = page.getByRole('button', { name: 'Копировать в IDE', exact: true });
    async function openStudy() {
      await page.getByRole('button', { name: 'Туториалы planner', exact: true }).click();
      await page.getByRole('link', { name: /Серия опытов на трёх антеннах и поиск L1/ }).click();
      const study = page.getByTestId('reference-code');
      await expect(study).toContainText('def optimize(intent, context)');
      assert.equal(await study.textContent(), await readFile('tutorials/optimization/09_antenna_study.py', 'utf8'));
      await page.getByLabel('Путь копии в рабочей области').fill('study.py');
    }
    await openStudy();
    await copy.click();
    await expect(page.getByText('В IDE сохранён файл study.py.', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Туториалы planner', exact: true }).click();
    await page.getByRole('link', { name: '01. Блок наблюдений и перенос сеанса', exact: true }).click();
    await expect(page.getByTestId('reference-code')).toHaveText(original.toString());
    await page.getByLabel('Путь копии в рабочей области').fill('study.py');
    await copy.click();
    await expect(page.locator('.reference-toolbar [role=alert]')).toContainText('Выберите другое имя копии');
    await openStudy();
    await copy.click();
    await expect(page.getByText('Файл уже сохранён в IDE под именем study.py.', { exact: true })).toBeVisible();
    await page.screenshot({ path: path.join(output, 'r08.png') });
    await search.fill('S02/main.py');
    await matches.filter({hasText:'tutorials/scenarios/S02/main.py'}).click();
    const file = reader.getByLabel('Файл проекта');
    await expect(file).toHaveValue('main.py');
    await file.selectOption('world.py');
    await expect(page.getByTestId('reference-code')).toHaveText(await readFile('tutorials/scenarios/S02/world.py','utf8'));
    const archive = page.waitForEvent('download');
    await follow('Скачать проект');
    assert.equal((await archive).suggestedFilename(), 'S02.zip');
    await reader.getByLabel('Папка проекта в IDE').fill('examples/S02');
    const stored = page.waitForResponse(response => response.url().endsWith('/tutorial'));
    await copy.click();
    await expect(reader.getByRole('status')).toContainText('В IDE сохранён проект S02');
    const workspace = (await stored).url().replace(/\/tutorial$/, '');
    const state = await (await context.request.get(workspace)).json();
    const sources = await Array.fromAsync(glob('tutorials/scenarios/S02/*.{py,json}'));
    assert.deepEqual(Object.keys(state.files).filter(f => f.startsWith('examples/')).sort(),
      sources.map(f => 'examples/S02/'+path.basename(f)).sort());
    await expect(reader.getByRole('button', {name:'Открыть как проект'})).toBeVisible();
    const opened = page.waitForResponse(response => response.url().endsWith('/api/v1/projects') &&
      response.request().method() === 'POST');
    await reader.getByRole('button', {name:'Открыть как проект'}).click();
    const scenario = await (await opened).json();
    assert.equal(scenario.world, 'radiometer-world');
    assert.equal(scenario.graph, 'spectral-line');
    assert.equal(scenario.branch_id, 'work');
    await expect(page.getByRole('button', {name:'Вычисления',exact:true})).toBeVisible();
    await page.getByRole('button', {name:'Документация',exact:true}).click();
    await search.fill('S02/main.py');
    await matches.filter({hasText:'tutorials/scenarios/S02/main.py'}).click();
    await expect(file).toHaveValue('main.py');
    await page.getByLabel('Поиск по справке').fill('MissionPlanner');
    await expect(page.getByText(/В руководствах и исходниках:/)).toBeVisible();
    const projects = await (await context.request.get(url + '/api/v1/projects')).json();
    const project = scenario.project_id;
    assert.ok(projects.some(value => value.id === project && value.title.startsWith('S02. ')));
    const index = await (await context.request.get(url + '/api/v1/projects/' + project + '/reference?book_name=tutorials&limit=200')).json();
    const expected = await Array.fromAsync(glob('tutorials/**/*.py'));
    const published = index.entries.filter(value => value.kind === 'tutorial').map(value => value.id);
    assert.deepEqual(published.sort(), expected.sort());
    const events = await (await context.request.get(url + '/api/v1/projects/' + project + '/events')).json();
    if (events.events.some(value => value.kind.startsWith('job.'))) throw new Error('Reading reference submitted a job');
    await expect(page.getByTestId('project-stream')).toHaveText('Изменения подключены');
    await page.getByLabel('Поиск по справке').fill('');
    const session = await (await context.request.get(url + '/api/session')).json();
    async function publish(base, markdown, key) {
      const response = await context.request.post(url + '/api/v1/projects/' + project + '/docs/live.md', {
        headers: { 'X-CSRF-Token': session.csrf_token, 'Idempotency-Key': key }, data: { base_commit: base, markdown } });
      if (response.status() !== 200) throw new Error(await response.text());
      return response.json();
    }
    const first = await publish(null, 'Первое объяснение.\n', 'live-first');
    await page.getByRole('button', { name: 'К статьям проекта', exact: true }).click();
    await page.getByRole('button', { name: 'live.md', exact: true }).click();
    await expect(page.locator('.knowledge-article:not([hidden]) .markdown-preview')).toContainText('Первое объяснение.');
    const changed = await publish(first.commit, 'Принятая новая версия.\n', 'live-second');
    await expect(page.locator('.knowledge-article:not([hidden]) .markdown-preview')).toContainText('Принятая новая версия.');
    await page.getByRole('button', { name: 'Редактировать статью', exact: true }).click();
    await page.getByRole('textbox', { name: 'Текст статьи', exact: true }).fill('Локальный незавершённый текст.');
    await expect(page.locator('.knowledge-article:not([hidden]) .markdown-preview')).toContainText('Локальный незавершённый текст.');
    await publish(changed.commit, 'Удалённая правка во время редактирования.\n', 'live-third');
    await expect.poll(() => page.evaluate(() => window.__apsEvents.filter(value => value.kind === 'docs.saved').length)).toBeGreaterThanOrEqual(3);
    await expect(page.getByRole('textbox', { name: 'Текст статьи', exact: true })).toContainText('Локальный незавершённый текст.');
    await page.getByRole('button', { name: 'Сохранить статью', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Сравнение правок', exact: true })).toBeVisible();
    await expect(page.getByLabel('Ваш текст', { exact: true })).toHaveValue(/Локальный незавершённый текст/);
    await page.screenshot({ path: path.join(output, 'live-draft.png'), fullPage: true });
    if (errors.length) throw new Error(errors.join('\n'));
    report = { status: 'PASS', manual: 'docs/planner/architecture/API.md', tutorials: published.length,
      download_sha256: createHash('sha256').update(actual).digest('hex'), download_identical: true,
      browser_errors: errors, jobs_submitted: 0, snapshot: index.snapshot,
      live_updates: true, draft_retained: true, native_events: await page.evaluate(() => window.__apsEvents) };
  } finally {
    await page.screenshot({ path: path.join(output, 'last-page.png'), fullPage: true });
    await writeFile(path.join(output, 'page.txt'), await page.locator('body').innerText());
    await writeFile(path.join(output, 'browser-errors.json'), JSON.stringify(errors, null, 2));
  }
} finally {
  if (browser) await browser.close();
  try { process.kill(-child.pid, 'SIGTERM'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
  await Promise.race([new Promise(resolve => child.on('exit', resolve)), new Promise(resolve => setTimeout(resolve, 7000))]);
  try { process.kill(-child.pid, 'SIGKILL'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
  child.stdout.destroy(); child.stderr.destroy();
  await writeFile(path.join(output, 'server.log'), log);
}
await writeFile(path.join(output, 'report.json'), JSON.stringify(report, null, 2));
