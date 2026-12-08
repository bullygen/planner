import { readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [url, directory] = process.argv.slice(2);
const project = JSON.parse(await readFile(path.join(directory, 'project.json'), 'utf8'));
const browser = await chromium.launch({ headless: true, args: ['--disable-dev-shm-usage'] });
const errors = [];
async function login(name) {
  const page = await browser.newPage({ viewport: { width: 1400, height: 950 } });
  page.setDefaultTimeout(8000);
  page.on('pageerror', e => errors.push(String(e)));
  await page.goto(url + '/workbench/');
  await page.getByLabel('Имя пользователя').fill(name);
  await page.getByLabel('Пароль', { exact: true }).fill('bounded-browser-route-password');
  await page.getByRole('button', { name: 'Войти', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Проекты APS' })).toBeVisible();
  return page;
}
const button = (page, name) => page.getByRole('button', { name, exact: true });
try {
  const owner = await login('route-owner'), editor = await login('route-other');
  await expect(editor.locator('.project-list li')).toHaveCount(0);
  await button(owner, 'По приглашению').click();
  await expect(owner.getByText('В этой группе пока нет проектов.')).toBeVisible();
  await button(owner, 'Мои').click();
  await owner.getByLabel('Найти проект').fill('СОВМЕСТНОЕ');
  await expect(owner.locator('.project-list li')).toHaveCount(1);
  await button(owner, 'Открыть проект').click();
  await button(owner, 'Сменить проект').click();
  await owner.getByLabel('Найти проект').fill(project.project_id);
  await expect(owner.locator('.project-list li')).toHaveCount(1);
  await owner.screenshot({ path: path.join(directory, 'projects.png') });
  await button(owner, 'Участники и доступ').click();
  await owner.getByLabel('Поиск пользователей APS').fill('route-other');
  await button(owner, 'Выбрать route-other').click();
  await owner.getByRole('combobox', { name: /^Роль/ }).selectOption('editor');
  for (const name of ['Область чтения', 'Область записи']) {
    const group = owner.getByRole('group', { name, exact: true });
    await group.getByLabel('Вся конфигурация').uncheck();
    await group.getByRole('textbox').fill('/items/visible\n');
    await expect(group.getByLabel('Вся конфигурация')).not.toBeChecked();
  }
  await button(owner, 'Добавить участника').click();
  await expect(button(owner, 'Изменить права route-other')).toBeVisible();
  await owner.screenshot({ path: path.join(directory, 'members.png') });
  await editor.reload();
  await button(editor, 'По приглашению').click();
  await expect(editor.locator('.project-list li')).toHaveCount(1);
  await expect(button(editor, 'Удалить проект')).toHaveCount(0);
  await button(editor, 'История проекта').click();
  await editor.getByLabel('Ветвь проекта').selectOption('laboratory');
  await expect(editor.getByLabel('Состояние проекта')).toHaveValue(project.head);
  await expect(editor.getByText('Доступные поля совпадают.')).toBeVisible();
  await editor.getByLabel('Сравнить с состоянием').selectOption(project.initial);
  await expect(editor.getByRole('region', { name: 'Изменённые поля' })).toContainText('duration_s');
  await editor.getByText('Снимок конфигурации', { exact: true }).click();
  await expect(editor.locator('pre')).toContainText('visible');
  await expect(editor.locator('body')).not.toContainText('private-receiver');
  await editor.getByLabel('Состояние проекта').selectOption(project.visible);
  await expect(editor.getByLabel('Состояние проекта')).toHaveValue(project.visible);
  await expect(editor.getByText(project.visible, {exact:true})).toHaveCount(0);
  await editor.screenshot({ path: path.join(directory, 'visible-history.png') });
  await editor.getByLabel('Имя новой ветви').fill('receiver-work');
  await button(editor, 'Создать ветвь из этого состояния').click();
  const root = url + '/api/v1/projects/' + project.project_id;
  await expect.poll(async () => (await editor.request.get(root + '/branches/receiver-work')).status()).toBe(200);
  const branch = await (await editor.request.get(root + '/branches/receiver-work')).json();
  if (branch.revision !== project.visible || Object.keys(branch.project.items).join(',') !== 'visible') throw Error('Wrong fork or field ACL');
  if (process.env.APS_CHECK_REVIEW === '1') {
    await button(owner, 'Изменить права route-other').click();
    for (const name of ['Область чтения', 'Область записи']) {
      await owner.getByRole('group', { name, exact: true }).getByRole('textbox').fill('/items/visible\n/items/trial');
    }
    await button(owner, 'Сохранить права').click();
    await expect(owner.getByRole('region', { name: 'Права участника' })).toHaveCount(0);
    const session = await (await editor.request.get(url + '/api/session')).json();
    const configured = await editor.request.post(root + '/branches/receiver-work/configure', {
      headers: { 'X-CSRF-Token': session.csrf_token }, data: { base_revision: branch.revision,
        entity: { type: 'DataProduct', name: 'trial', format_id: 'receiver-trial', data: { duration_s: 31 } } } });
    if (!configured.ok()) throw Error(await configured.text());
    const revision = (await configured.json()).revision;
    await editor.goto(url + '/workbench/');
    await button(editor, 'История проекта').click();
    await editor.getByLabel('Ветвь проекта').selectOption('receiver-work');
    await expect(editor.getByLabel('Состояние проекта')).toHaveValue(revision);
    await editor.getByText('Совместные изменения', { exact: true }).click();
    await editor.getByLabel('Название предложения').fill('Длительность 31 с');
    const proposed = editor.waitForResponse(r => r.url().endsWith('/reviews') && r.request().method() === 'POST');
    await button(editor, 'Предложить в main').click();
    const response = await proposed;
    if (!response.ok()) throw Error(await response.text());
    const review = await response.json();
    await button(owner, 'К проектам').click();
    await button(owner, 'История проекта').click();
    await owner.getByText('Совместные изменения', { exact: true }).click();
    await owner.getByLabel('Предложение', { exact: true }).selectOption(review.id);
    await owner.getByText('Сравнить с исходным состоянием', { exact: true }).click();
    await expect(owner.getByRole('region', { name: 'Предложения в main' })).toContainText('trial');
    await owner.getByLabel('Пояснение автору').fill('Проверен вариант 31 с');
    const deciding = owner.waitForResponse(r => r.url().endsWith('/decision') && r.request().method() === 'POST');
    await button(owner, 'Принять в main').click();
    const decision = await deciding;
    if (!decision.ok()) throw Error(await decision.text());
    const approved = await decision.json();
    await expect(owner.getByRole('region', { name: 'Предложения в main' })).toContainText('Проверен вариант 31 с');
    const main = await (await owner.request.get(root + '/branches/main')).json();
    if (main.project.items.trial.data.duration_s !== 31 || main.revision !== revision || approved.author === approved.reviewer) throw Error('Unverified review');
    await owner.screenshot({ path: path.join(directory, 'main-review.png') });
    await writeFile(path.join(directory, 'review.json'), JSON.stringify({ status: 'PASS', proposal: review, decision: approved,
      protected_revision: main.revision, duration_s: 31 }, null, 2));
    await button(owner, 'К проектам').click();
    await button(owner, 'Участники и доступ').click();
  }
  await button(owner, 'Изменить права route-other').click();
  await button(owner, 'Отозвать доступ').click();
  await button(owner, 'Подтвердить отзыв доступа').click();
  await expect(button(owner, 'Изменить права route-other')).toHaveCount(0);
  await expect.poll(async () => (await editor.request.get(root + '/revisions/' + project.visible + '/history')).status()).toBe(404);
  if (process.env.APS_CHECK_PUBLICATION === '1') {
    await button(owner, 'К проектам').click();
    await button(owner, 'История проекта').click();
    await owner.getByLabel('Ветвь проекта').selectOption('laboratory');
    await owner.getByLabel('Состояние проекта').selectOption(project.visible);
    await button(owner, 'Опубликовать выбранный снимок').click();
    await expect(owner.getByRole('region', { name: 'Публикация проекта' })).toHaveAttribute('data-revision', project.visible);
    await editor.goto(url + '/workbench/');
    await button(editor, 'Публичные').click();
    await editor.getByLabel('Найти проект').fill('отсутствует');
    await expect(button(editor, 'Открыть публикацию')).toHaveCount(0);
    await editor.getByLabel('Найти проект').fill('СОВМЕСТНОЕ');
    await expect(button(editor, 'Открыть публикацию')).toBeVisible();
    await editor.screenshot({ path: path.join(directory, 'public-catalogue.png') });
    await button(editor, 'Открыть публикацию').click();
    await editor.getByText('Снимок конфигурации', { exact: true }).click();
    await expect(editor.locator('pre')).toContainText('visible');
    await expect(editor.locator('pre')).not.toContainText('private-receiver');
    await editor.screenshot({ path: path.join(directory, 'public-version.png') });
    let copy;
    if (process.env.APS_CHECK_FORK === '1') {
      await editor.getByText('Форк в мой проект', { exact: true }).click();
      await editor.getByLabel('Название копии').fill('Моя независимая антенна');
      let lost;
      if (process.env.APS_CHECK_RECOVERY === '1') {
        await editor.route('**/forks', async route => {
          const response = await route.fetch();
          if (!response.ok()) throw Error(await response.text());
          lost = { response: await response.json(), key: route.request().headers()['idempotency-key'], body: route.request().postData() };
          await route.abort('failed');
        }, { times: 1 });
        await button(editor, 'Создать независимый проект').click();
        await expect(editor.getByRole('alert')).toBeVisible();
        await editor.reload();
        await button(editor, 'Публичные').click();
        await button(editor, 'Открыть публикацию').click();
        await editor.getByText('Форк в мой проект', { exact: true }).click();
        await expect(editor.getByLabel('Название копии')).toHaveValue('Моя независимая антенна');
      }
      const sent = editor.waitForResponse(r => r.url().endsWith('/forks') && r.request().method() === 'POST');
      await button(editor, 'Создать независимый проект').click();
      const response = await sent;
      if (!response.ok()) throw Error(await response.text());
      copy = await response.json();
      if (lost && (lost.response.project_id !== copy.project_id || lost.key !== response.request().headers()['idempotency-key'] ||
          lost.body !== response.request().postData())) throw Error('Fork intent changed after acknowledgement loss');
      if (copy.source_revision !== project.visible || copy.project_id === project.project_id) throw Error('Wrong fork identity');
      await editor.goto(url + '/workbench/');
      const fork = editor.locator('.project-list li').filter({ hasText: 'Моя независимая антенна' });
      await expect(fork).toHaveCount(1);
      if (lost) await writeFile(path.join(directory, 'fork-recovery.json'), JSON.stringify({ status: 'PASS',
        project_id: copy.project_id, same_body_and_key_after_reload: true, copies: 1 }, null, 2));
      await expect(fork).toHaveAttribute('data-source-revision',project.visible);
      await fork.getByRole('button', { name: 'Участники и доступ' }).click();
      await expect(editor.getByText('route-other, Владелец')).toBeVisible();
      await button(editor, 'К проектам').click();
      await button(editor, 'Публичные').click();
      await button(editor, 'Открыть публикацию').click();
    }
    await button(owner, 'Снять публикацию').click();
    await expect(editor.getByRole('alert')).toContainText('Публикация недоступна', { timeout: 12000 });
    if (copy) {
      const personal = url + '/api/v1/projects/' + copy.project_id;
      const own = await (await editor.request.get(personal + '/branches/main')).json();
      if (!own.project.items.visible || own.project.items['private-receiver'] || (await owner.request.get(personal + '/branches/main')).status() !== 404) throw Error('Incorrect private fork');
    }
    await writeFile(path.join(directory, 'publication.json'), JSON.stringify({ status: 'PASS', published_revision: project.visible,
      later_private_revision: project.head, member_removed_before_public_read: true, open_page_after_unpublish: 'denied', copy }, null, 2));
  }
  if (errors.length) throw Error(errors.join('\n'));
  await writeFile(path.join(directory, 'report.json'), JSON.stringify({ status: 'PASS', browser: browser.version(), ...project,
    member_branch: branch.branch_id, member_branch_revision: branch.revision, read_paths: branch.access.read_paths,
    hidden_object_absent: true, access_after_removal: 404, errors, target_server: false }, null, 2));
} catch (reason) {
  for (const [i, context] of browser.contexts().entries()) {
    const page = context.pages()[0];
    if (page) await writeFile(path.join(directory, 'page-' + i + '.txt'), await page.locator('body').innerText());
  }
  throw reason;
} finally {
  await browser.close();
}
