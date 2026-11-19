// Actual Milkdown editing and Git service calls; no mocked HTTP responses.
import { spawn, spawnSync } from 'node:child_process';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [pythonArgument, outputArgument] = process.argv.slice(2);
const python = path.resolve(pythonArgument);
const output = path.resolve(outputArgument);
await mkdir(output, { recursive: true });
const child = spawn(python, ['-I', 'tests/app/web/server.py', '--output', output], { detached: true, stdio: ['ignore', 'pipe', 'pipe'] });
let serverLog = '';
child.stdout.on('data', value => { serverLog += value; }); child.stderr.on('data', value => { serverLog += value; });
let browser;
let report;
const errors = [];
function command(program, args) {
  const result = spawnSync(program, args, { encoding: 'utf8', timeout: 10000 });
  if (result.status !== 0) throw new Error(result.stderr || String(result.error));
  return result.stdout;
}
try {
  let url;
  for (let attempt = 0; attempt < 100; attempt++) {
    if (child.exitCode !== null) throw new Error(serverLog);
    try { url = JSON.parse(await readFile(path.join(output, 'server.json'), 'utf8')).url;
      if ((await fetch(url + '/health')).ok) break; } catch { /* startup */ }
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  browser = await chromium.launch({ headless: true, args: ['--disable-dev-shm-usage'] });
  const context = await browser.newContext({ viewport: { width: 1366, height: 768 } });
  const page = await context.newPage(); page.setDefaultTimeout(8000);
  page.on('pageerror', error => errors.push(String(error)));
  page.on('console', event => { if (event.type() === 'error' && !/401|409/.test(event.text())) errors.push(event.text()); });
  try {
    await page.goto(url + '/workbench/');
    await page.getByLabel('Имя пользователя').fill('route-owner');
    await page.getByLabel('Пароль', { exact: true }).fill('bounded-browser-route-password');
    await page.getByRole('button', { name: 'Войти', exact: true }).click();
    await page.getByLabel('Название проекта').fill('Knowledge route');
    await page.getByRole('button', { name: 'Создать проект', exact: true }).click();
    await page.getByRole('button', { name: 'Создать мой вариант', exact: true }).click();
    await page.getByRole('button', { name: 'Знания', exact: true }).click();
    await page.getByRole('button', { name: 'Новая статья', exact: true }).click();
    await page.getByLabel('Путь статьи').fill('antenna.md');
    await page.getByLabel('Связать с операцией').selectOption('inspect');
    const editor = page.getByRole('textbox', { name: 'Текст статьи', exact: true });
    await expect(editor).toBeVisible();
    await editor.fill('Поворот антенны. Проверяем текст редактора.');
    await expect(page.locator('.markdown-preview')).toContainText('Поворот антенны');
    await page.getByRole('button', { name: 'Сохранить статью', exact: true }).click();
    await expect(page.getByText('Статья сохранена в Git. Синхронизация выполняется отдельно.', { exact: true })).toBeVisible();
    const projects = await (await context.request.get(url + '/api/v1/projects')).json();
    const project = projects.find(value => value.title === 'Knowledge route').id;
    const api = url + '/api/v1/projects/' + project;
    const article = await (await context.request.get(api + '/docs/antenna.md')).json();
    if (!article.markdown.includes('Поворот антенны')) throw new Error('Milkdown text did not reach Git');
    const remote = path.join(output, 'remote.git');
    command('git', ['init', '--bare', remote]);
    command(python, ['-I', '-m', 'aps_app.docs_sync', '--data', path.join(output, 'data'), '--project', project,
      'configure', '--url', remote, '--allow-local']);
    const sync = command(python, ['-I', '-m', 'aps_app.docs_sync', '--data', path.join(output, 'data'), 'worker', '--once'])
      .trim().split('\n').map(line => JSON.parse(line)).find(value => value.project_id === project);
    if (sync.sync_status !== 'SYNCED' || sync.remote_commit !== article.commit) throw new Error('No real Git push confirmation');
    await expect(page.getByText('Синхронизировано с Git', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Редактировать статью', exact: true }).click();
    await page.getByText('Исходный Markdown', { exact: true }).click();
    const source = '# Формула\n\n$E=mc^2$\n\n<script>window.__aps_doc_attack=1</script>\n\n[unsafe](javascript:alert(1))\n';
    await page.getByLabel('Markdown', { exact: true }).fill(source);
    await expect(page.locator('.markdown-preview math')).toBeVisible();
    if (await page.evaluate(() => window.__aps_doc_attack)) throw new Error('Markdown executed JavaScript');
    const badLinks = await page.locator('.markdown-preview a').evaluateAll(nodes => nodes.some(node => node.getAttribute('href')?.startsWith('javascript:')));
    if (badLinks) throw new Error('Unsafe link was rendered');
    // A different authorized user changes the accepted article while the owner edits.
    const session = await (await context.request.get(url + '/api/session')).json();
    const membership = await context.request.put(api + '/members/route-other', { headers: { 'X-CSRF-Token': session.csrf_token },
      data: { role: 'reader', capabilities: ['read', 'docs.edit'] } });
    if (membership.status() !== 200) throw new Error(await membership.text());
    const other = await browser.newContext();
    const otherSession = await (await other.request.post(url + '/api/session/login', {
      data: { username: 'route-other', password: 'bounded-browser-route-password' } })).json();
    if (otherSession.user.user_id === session.user.user_id) throw new Error('Expected distinct authors');
    const concurrent = await other.request.post(api + '/docs/antenna.md', { headers: { 'X-CSRF-Token': otherSession.csrf_token,
      'Idempotency-Key': 'concurrent-article' }, data: { base_commit: article.commit, markdown: 'Принятая параллельная правка\n', subject: 'inspect' } });
    if (concurrent.status() !== 200) throw new Error(await concurrent.text());
    const rejected = page.waitForResponse(response => response.url() === api + '/docs/antenna.md' && response.status() === 409);
    await page.getByRole('button', { name: 'Сохранить статью', exact: true }).click();
    const draft = await (await rejected).json();
    const privateDraft = await other.request.get(api + '/doc-drafts/' + draft.draft_id);
    if (privateDraft.status() !== 404) throw new Error('Another member could read a private draft');
    await other.close();
    await expect(page.getByRole('heading', { name: 'Сравнение правок' })).toBeVisible();
    await expect(page.getByLabel('Ваш текст', { exact: true })).toHaveValue(source);
    await expect(page.getByLabel('Принятая версия', { exact: true })).toHaveValue('Принятая параллельная правка\n');
    await page.screenshot({ path: path.join(output, 'conflict.png'), fullPage: true });
    await page.getByRole('button', { name: 'Использовать текущую версию как основу', exact: true }).click();
    await page.getByRole('button', { name: 'Сохранить статью', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Редактировать статью', exact: true })).toBeVisible();
    const finalArticle = await (await context.request.get(api + '/docs/antenna.md')).json();
    if (finalArticle.markdown !== source) throw new Error('Resolved source was changed');
    const finalSync = command(python, ['-I', '-m', 'aps_app.docs_sync', '--data', path.join(output, 'data'), 'worker', '--once'])
      .trim().split('\n').map(line => JSON.parse(line)).find(value => value.project_id === project);
    if (finalSync.sync_status !== 'SYNCED' || finalSync.remote_commit !== finalArticle.commit) throw new Error('Resolved article was not synchronized');
    await expect(page.getByText('Синхронизировано с Git', { exact: true })).toBeVisible();
    if (errors.length) throw new Error(errors.join('\n'));
    await page.screenshot({ path: path.join(output, 'knowledge.png'), fullPage: true });
    await page.getByRole('button', { name: 'Добавить операцию в граф', exact: true }).click();
    await expect(page.locator('.react-flow__node')).toHaveCount(1);
    report = { status: 'PASS', milkdown: true, git_push: sync, final_sync: finalSync, conflict_preserved: true, formula_rendered: true,
      authors: [session.user.user_id, otherSession.user.user_id], other_member_draft_http: privateDraft.status(),
      script_blocked: true, knowledge_to_graph: true, browser_errors: errors, project_id: project, final_article: finalArticle };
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
  await writeFile(path.join(output, 'server.log'), serverLog);
}
await writeFile(path.join(output, 'report.json'), JSON.stringify(report, null, 2));
