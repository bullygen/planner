// A browser sends a real question, then disconnects. The model runs in a
// separate rootless OCI container inside the same offline local_check cgroup.
import { spawn } from 'node:child_process';
import { readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { chromium, expect, request } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [python, destination, model, mode] = process.argv.slice(2);
const output = path.resolve(destination), restore = mode === 'restore' || mode === 'restore-article', articleTask = mode === 'article' || mode === 'restore-article';
const server = restore ? spawn(path.resolve(python), ['-I', 'tests/app/web/server.py', '--no-worker', '--output', output,
  ...(restore ? ['--resume-chat'] : [])], { detached: true, stdio: ['ignore', 'ignore', 'pipe'] }) : null;
let serverLog = '', page, browser, backend;
server?.stderr.on('data', bytes => { serverLog += bytes; });
try {
  let url;
  for (let i = 0; i < 150; i++) {
    if (server && server.exitCode !== null) throw new Error('Private APS API stopped');
    try { url = JSON.parse(await readFile(path.join(output, 'server.json'), 'utf8')).url;
      if ((await fetch(url + '/health')).ok) break; } catch {}
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  // Authenticate before starting Chromium; Argon2 and the browser then use
  // the fixed PID budget successively. APS still issues its normal session.
  backend = await request.newContext();
  const login = await backend.post(url + '/api/session/login', { data: { username: 'route-owner', password: 'bounded-browser-route-password' } });
  if (!login.ok()) throw new Error('Private login failed: ' + login.status());
  browser = await chromium.launch({ args: ['--disable-dev-shm-usage', '--disable-gpu', '--renderer-process-limit=1',
    '--no-zygote', '--disable-software-rasterizer'] });
  const context = await browser.newContext({ storageState: await backend.storageState(), viewport: { width: 1440, height: 900 } });
  page = await context.newPage();
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on('pageerror', error => errors.push(String(error)));
  await page.goto(url + '/workbench/');
  if (!restore) {
    await page.getByLabel('Название проекта').fill('Локальная Ollama');
    await page.getByRole('button', { name: 'Создать проект', exact: true }).click();
    await page.getByRole('button', { name: 'Создать мой вариант', exact: true }).click();
  } else await page.getByRole('button', { name: 'Открыть рабочую ветвь', exact: true }).click();
  await page.getByRole('button', { name: 'IDE', exact: true }).click();
  await page.getByRole('tab', { name: 'Агент', exact: true }).click();
  const panel = page.getByRole('tabpanel', { name: 'Агент', exact: true });
  await panel.getByLabel('Способ подключения').selectOption('ollama');
  if (restore) {
    const receipt = JSON.parse(await readFile(path.join(output, 'chat-answered.json'), 'utf8'));
    await panel.getByLabel('Личный диалог').selectOption(receipt.chat_id);
    await expect(panel.locator('.chat-reply')).toHaveText(receipt.turn.answer);
    await expect(panel.locator('.agent-chat')).toContainText(receipt.turn.prompt);
    await page.screenshot({ path: path.join(output, 'conversation-in-code.png') });
    await panel.locator('article summary').first().click();
    await expect(panel.locator('article pre')).toContainText('"space": "code"');
    await page.screenshot({ path: path.join(output, 'history-in-code.png') });
    if (articleTask) {
      const write = receipt.turn.tools.find(t => t.tool === 'save_project_article' && t.receipt?.status === 'SAVED');
      if (!write) throw new Error('Model did not publish an article');
      await expect(panel.locator('.article-receipt')).toHaveAttribute('data-commit',write.receipt.commit);
      await panel.getByRole('button', { name: /^Открыть (antenna\.md|статью) в разделе «Документация»$/ }).click();
      const pinned = page.getByRole('region', { name: 'Версия статьи из квитанции' });
      await expect(pinned).toHaveAttribute('data-commit',write.receipt.commit);
      await expect(pinned).toContainText('Integration time is measured in seconds.');
      await pinned.getByRole('button', { name: 'Открыть текущую статью' }).click();
      await expect(page.locator('.knowledge-article .markdown-preview')).toContainText('Integration time is measured in seconds.');
      await expect(page.locator('.knowledge-article:visible')).toHaveAttribute('data-commit',write.receipt.commit);
      await page.getByText('История статьи', { exact: true }).click();
      await page.locator('button[data-commit="'+write.receipt.commit+'"]').click();
      await expect(page.getByLabel('Markdown выбранной версии')).toContainText('Integration time is measured in seconds.');
      await page.screenshot({ path: path.join(output, 'article-in-knowledge.png') });
    }
    await writeFile(path.join(output, 'restored.json'), JSON.stringify({ status: 'PASS', chat_id: receipt.chat_id,
      turn_id: receipt.turn.id, provider_configured: false, errors }, null, 2));
  } else {
    if (await panel.getByLabel('Сервер Ollama').isVisible()) await panel.getByLabel('Сервер Ollama').selectOption('local-test');
    await panel.getByLabel('Модель Ollama').selectOption(model);
    await panel.getByText('Новый диалог', { exact: true }).click();
    if (articleTask || mode === 'read') await panel.getByText('Права инструментов', { exact: true }).click();
    if (articleTask) await panel.getByLabel('Правка статей', { exact: true }).check();
    if (articleTask || mode === 'read') {
      await panel.getByRole('combobox', { name: /^Инструменты диалога/ }).selectOption('selected');
      await panel.getByLabel(articleTask ? 'save_project_article' : 'read_document', { exact: true }).check();
    }
    const created = page.waitForResponse(r => r.url().endsWith('/agents/chats') && r.request().method() === 'POST');
    await panel.getByRole('button', { name: 'Начать диалог' }).click();
    const response = await created, chat = await response.json();
    if (!response.ok()) throw new Error('Chat creation failed');
    const target = url + '/api/v1/projects/' + chat.project_id + '/agents/chats/' + chat.id;
    if (articleTask && (JSON.stringify(chat.settings.tool_names) !== '["save_project_article"]'
        || chat.settings.scopes.join(',') !== 'docs.edit,read')) throw new Error('Wrong article grant');
    if (mode === 'read' && JSON.stringify(chat.settings.tool_names) !== '["read_document"]') throw new Error('Wrong read grant');
    const prompt = articleTask
      ? 'Create the first article in the project Git book. Call save_project_article once with these arguments: {"path":"antenna.md","base_commit":null,"markdown":"Integration time is measured in seconds.","subject":null}. Then report the commit from its result.'
      : 'Call read_document with identifier docs/planner/TUTORIALS.md, limit 1, offset 0. Return the SHA-256 from the result.';
    await panel.getByLabel('Вопрос модели').fill(prompt);
    await panel.getByRole('button', { name: 'Отправить', exact: true }).click();
    await expect.poll(async () => (await (await backend.get(target)).json()).turns.length).toBe(1);
    const accepted = await (await backend.get(target)).json();
    await writeFile(path.join(output, 'browser-submitted.json'), JSON.stringify({ project_id: chat.project_id,
      chat_id: chat.id, turn_id: accepted.turns[0].id, context: accepted.turns[0].context, tool_names: chat.settings.tool_names, errors }, null, 2));
    await browser.close(); browser = null;
  }
  if (errors.length) throw new Error(errors.join('\n'));
} catch (error) {
  if (page && browser) await writeFile(path.join(output, 'browser-failure.txt'), await page.locator('body').innerText().catch(() => ''));
  throw error;
} finally {
  if (browser) await browser.close();
  if (backend) await backend.dispose();
  if (server) try { process.kill(-server.pid, 'SIGTERM'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
  if (server && server.exitCode === null && server.signalCode === null) {
    await Promise.race([new Promise(resolve => server.once('exit', resolve)), new Promise(resolve => setTimeout(resolve, 1800))]);
    if (server.exitCode === null && server.signalCode === null) { try { process.kill(-server.pid, 'SIGKILL'); } catch {} }
  }
  await writeFile(path.join(output, restore ? 'restore-api.log' : 'browser-api.log'), serverLog);
}
