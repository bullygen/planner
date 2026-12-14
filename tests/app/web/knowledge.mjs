// Actual Milkdown editing and Git service calls; no mocked HTTP responses.
import { spawn, spawnSync } from 'node:child_process';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [pythonArgument, outputArgument, codex] = process.argv.slice(2);
const python = path.resolve(pythonArgument);
const output = path.resolve(outputArgument);
await mkdir(output, { recursive: true });
const child = spawn(python, ['-I', 'tests/app/web/server.py', '--output', output], { detached: true, stdio: ['ignore', 'pipe', 'pipe'] });
let serverLog = '';
child.stdout.on('data', value => { serverLog += value; }); child.stderr.on('data', value => { serverLog += value; });
let browser;
let report;
const errors = [];
let droppedSave = false;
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
  page.on('console', event => { if (event.type() === 'error' && !/401|409/.test(event.text())) {
    if (droppedSave && event.location().url.endsWith('/docs/antenna.md') && /ERR_FAILED/.test(event.text())) return;
    errors.push(event.text());
  } });
  try {
    await page.goto(url + '/workbench/');
    await page.getByLabel('Имя пользователя').fill('route-owner');
    await page.getByLabel('Пароль', { exact: true }).fill('bounded-browser-route-password');
    await page.getByRole('button', { name: 'Войти', exact: true }).click();
    await page.getByLabel('Название проекта').fill('Knowledge route');
    await page.getByRole('button', { name: 'Создать проект', exact: true }).click();
    await page.getByRole('button', { name: 'Создать мой вариант', exact: true }).click();
    await page.getByRole('button', { name: 'Документация', exact: true }).click();
    const create=page.getByRole('button', { name: 'Новая статья', exact: true });
    await expect(create.locator('svg')).toHaveCount(1);
    await create.click();
    await page.getByLabel('Путь статьи').fill('antenna.md');
    await page.getByLabel('Связать с операцией').selectOption('inspect');
    const editor = page.getByRole('textbox', { name: 'Текст статьи', exact: true });
    await expect(editor).toBeVisible();
    await editor.fill('Поворот антенны. Проверяем текст редактора.');
    await page.getByRole('button',{name:'Руководство planner',exact:true}).click();
    await page.getByRole('button',{name:'К статьям проекта',exact:true}).click();
    await expect(editor).toContainText('Поворот антенны');
    await page.screenshot({path:path.join(output,'docs-editor.png')});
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
    const session = await (await context.request.get(url + '/api/session')).json();
    const membership = await context.request.put(api + '/members/route-other', { headers: { 'X-CSRF-Token': session.csrf_token },
      data: { role: 'reader', capabilities: ['read', 'docs.edit'] } });
    if (membership.status() !== 200) throw new Error(await membership.text());
    const other = await browser.newContext();
    const otherSession = await (await other.request.post(url + '/api/session/login', {
      data: { username: 'route-other', password: 'bounded-browser-route-password' } })).json();
    if (otherSession.user.user_id === session.user.user_id) throw new Error('Expected distinct authors');
    let activeCommit = article.commit, issued, nativeIdentity, agentRead;
    if (codex) {
      const grant = await other.request.post(url + '/api/v1/tokens', { headers: { 'X-CSRF-Token': otherSession.csrf_token },
        data: { project_id: project, scopes: ['read', 'docs.edit'], audience: 'aps-mcp-v1', agent_id: 'knowledge-author' } });
      if (!grant.ok()) throw new Error('Cannot issue documentation grant');
      issued = await grant.json();
    }
    async function nativeCalls(requests) {
      const branch = await (await context.request.get(api + '/branches/work')).json();
      const mcp = spawnSync(python, ['-I', 'tests/app/mcp/codex_client.py', path.resolve(codex)], {
        encoding: 'utf8', timeout: 18000, input: JSON.stringify({ endpoint: url + '/mcp/', project_id: project,
          branch: 'work', revision: branch.revision, token: issued.token, requests,
          configuration: '[mcp_servers.aps]\nurl = ' + JSON.stringify(url + '/mcp/') + '\nbearer_token_env_var = "APS_MCP_TOKEN"' }) });
      if (mcp.status !== 0) throw new Error('Native article client: ' + (mcp.stderr || String(mcp.error)).replaceAll(issued.token, '[redacted]'));
      const result = JSON.parse(mcp.stdout);
      nativeIdentity = result.client;
      return result.replies;
    }
    async function nativeSave(key, base, markdown, subject) {
      const args = { path: 'antenna.md', base_commit: base, markdown, subject, request_key: key };
      const replies = await nativeCalls([{ method: 'tools/call', name: 'save_project_article', arguments: args },
        { method: 'tools/call', name: 'save_project_article', arguments: args }]);
      if (replies[0].commit !== replies[1].commit || replies[0].draft_id !== replies[1].draft_id) throw new Error('Native retry duplicated a save');
      return replies[0];
    }
    if (codex) {
      [agentRead] = await nativeCalls([{ method: 'tools/call', name: 'read_document',
        arguments: { identifier: 'antenna.md', source: 'project', revision: article.commit } }]);
      if (agentRead.content !== article.markdown || agentRead.sha256 !== article.sha256) throw new Error('Readers disagree');
      const updated = await nativeSave('agent-edit', article.commit, 'Обновление из агента.\n', 'schedule');
      activeCommit = updated.commit;
      await expect(page.locator('.knowledge-article .markdown-preview')).toContainText('Обновление из агента.');
      await page.getByRole('button', { name: 'Редактировать статью', exact: true }).click();
      await expect(page.getByLabel('Связать с операцией')).toHaveValue('schedule');
    } else {
      await page.getByRole('button', { name: 'Редактировать статью', exact: true }).click();
    }
    await page.getByText('Исходный Markdown', { exact: true }).click();
    const source = '# Формула\n\n$E=mc^2$\n\n<script>window.__aps_doc_attack=1</script>\n\n[unsafe](javascript:alert(1))\n';
    await page.getByLabel('Markdown', { exact: true }).fill(source);
    await expect(page.locator('.markdown-preview math')).toBeVisible();
    if (await page.evaluate(() => window.__aps_doc_attack)) throw new Error('Markdown executed JavaScript');
    const badLinks = await page.locator('.markdown-preview a').evaluateAll(nodes => nodes.some(node => node.getAttribute('href')?.startsWith('javascript:')));
    if (badLinks) throw new Error('Unsafe link was rendered');
    // A different authorized user changes the accepted article while the owner edits.
    if (codex) {
      const changed = await nativeSave('agent-concurrent', activeCommit, 'Принятая параллельная правка\n', 'inspect');
      if (changed.status !== 'SAVED' || changed.sync_status !== 'PENDING') throw new Error('Unexpected MCP publication receipt');
    } else {
      const concurrent = await other.request.post(api + '/docs/antenna.md', { headers: { 'X-CSRF-Token': otherSession.csrf_token,
        'Idempotency-Key': 'concurrent-article' }, data: { base_commit: article.commit, markdown: 'Принятая параллельная правка\n', subject: 'inspect' } });
      if (concurrent.status() !== 200) throw new Error(await concurrent.text());
    }
    const rejected = page.waitForResponse(response => response.url() === api + '/docs/antenna.md' && response.status() === 409);
    await page.getByRole('button', { name: 'Сохранить статью', exact: true }).click();
    const draft = await (await rejected).json();
    const privateDraft = await other.request.get(api + '/doc-drafts/' + draft.draft_id);
    if (privateDraft.status() !== 404) throw new Error('Another member could read a private draft');
    if (issued) {
      const retired = await other.request.delete(url + '/api/v1/tokens/' + issued.id, { headers: { 'X-CSRF-Token': otherSession.csrf_token } });
      if (!retired.ok()) throw new Error('Cannot retire fixture grant');
    }
    await other.close();
    await expect(page.getByRole('heading', { name: 'Сравнение правок' })).toBeVisible();
    await expect(page.getByLabel('Ваш текст', { exact: true })).toHaveValue(source);
    await expect(page.getByLabel('Принятый текст', { exact: true })).toHaveValue('Принятая параллельная правка\n');
    await page.screenshot({ path: path.join(output, 'conflict.png'), fullPage: true });
    await page.getByRole('button', { name: 'Взять за основу текущий текст', exact: true }).click();
    await page.getByRole('button', { name: 'Сохранить статью', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Редактировать статью', exact: true })).toBeVisible();
    const finalArticle = await (await context.request.get(api + '/docs/antenna.md')).json();
    if (finalArticle.markdown !== source) throw new Error('Resolved source was changed');
    const finalSync = command(python, ['-I', '-m', 'aps_app.docs_sync', '--data', path.join(output, 'data'), 'worker', '--once'])
      .trim().split('\n').map(line => JSON.parse(line)).find(value => value.project_id === project);
    if (finalSync.sync_status !== 'SYNCED' || finalSync.remote_commit !== finalArticle.commit) throw new Error('Resolved article was not synchronized');
    await expect(page.getByText('Синхронизировано с Git', { exact: true })).toBeVisible();
    if (codex) {
      await page.getByText('История статьи', { exact: true }).click();
      await page.locator('button[data-commit="'+article.commit+'"]').click();
      await expect(page.getByLabel('Сохранённый текст Markdown')).toHaveValue(article.markdown);
      await page.getByRole('button', { name: 'Открыть этот текст в черновике' }).click();
      await expect(page.getByLabel('Связать с операцией')).toHaveValue('inspect');
      const attempts = [];
      await page.route(api + '/docs/antenna.md', async route => {
        if (route.request().method() !== 'POST') return route.continue();
        attempts.push({ key: route.request().headers()['idempotency-key'], body: route.request().postDataJSON() });
        if (attempts.length > 1) return route.continue();
        const stored = await route.fetch();
        if (!stored.ok()) throw new Error('Restore did not reach Git');
        droppedSave = true;
        await route.abort();
      });
      await page.getByRole('button', { name: 'Сохранить статью', exact: true }).click();
      await expect(page.getByRole('button', { name: 'Повторить отправку статьи' })).toBeVisible();
      await page.getByText('Исходный Markdown', { exact: true }).click();
      const later = article.markdown + '\nПоздняя заметка автора.\n';
      await page.getByLabel('Markdown', { exact: true }).fill(later);
      await page.reload();
      await page.locator('.project-list li').filter({ hasText: project }).getByRole('button', { name: 'Открыть рабочую ветвь' }).click();
      await page.getByRole('button', { name: 'Документация', exact: true }).click();
      await page.getByRole('button', { name: 'Повторить отправку статьи' }).click();
      await expect(page.getByText('Предыдущая правка сохранена в Git. Новый текст остался в редакторе.')).toBeVisible();
      if (JSON.stringify(attempts[0]) !== JSON.stringify(attempts[1])) throw new Error('Recovery changed article save intent');
      const restored = await (await context.request.get(api + '/docs/antenna.md')).json();
      await page.unroute(api + '/docs/antenna.md');
      await page.getByText('Исходный Markdown', { exact: true }).click();
      await expect(page.getByLabel('Markdown', { exact: true })).toHaveValue(later);
      await page.getByRole('button', { name: 'Сохранить статью', exact: true }).click();
      await expect(page.getByRole('button', { name: 'Редактировать статью', exact: true })).toBeVisible();
      const latest = await (await context.request.get(api + '/docs/antenna.md')).json();
      if (latest.markdown !== later || latest.subject.id !== 'inspect') throw new Error('Later private edit was lost');
      const delivered = command(python, ['-I', '-m', 'aps_app.docs_sync', '--data', path.join(output, 'data'), '--project', project, 'sync']);
      if (JSON.parse(delivered).remote_commit !== latest.commit) throw new Error('Local remote did not confirm the final version');

      if (restored.markdown !== article.markdown || restored.commit === article.commit || restored.commit === finalArticle.commit)
        throw new Error('Historical restore did not create a new article version');
      const history = await (await context.request.get(api + '/doc-history?path=antenna.md')).json();
      if (history.versions.length !== 6 || history.versions[0].commit !== latest.commit || !history.versions.every(v => v.sync_status === 'SYNCED')) throw new Error('Incomplete Git article history');
      await writeFile(path.join(output, 'agent-history.json'), JSON.stringify({ native: nativeIdentity, first: article.commit,
        native_change: activeCommit, native_read_sha256: agentRead.sha256, resolved: finalArticle.commit,
        restored: restored.commit, latest: latest.commit, retry_count: attempts.length, later_draft_preserved: true, history, remote_commit: latest.commit }, null, 2));
    }
    if (errors.length) throw new Error(errors.join('\n'));
    await page.screenshot({ path: path.join(output, 'knowledge.png'), fullPage: true });
    await page.getByRole('button', { name: 'Добавить в вычисления', exact: true }).click();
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
