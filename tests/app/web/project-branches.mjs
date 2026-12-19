import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { chromium, expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const origin = process.argv[2] ?? 'http://127.0.0.1:8080';
const browser = await chromium.launch({ args: ['--disable-dev-shm-usage'] });
try {
  const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
  page.setDefaultTimeout(6500);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const button = name => page.getByRole('button', { name, exact: true });
  await page.goto(origin+'/workbench/');
  await expect(page.getByRole('heading', { name: 'Вход в APS' })).toBeVisible();
  await button('Создать аккаунт').click();
  await page.getByLabel('Имя пользователя').fill('scenario-e2e-' + randomBytes(6).toString('hex'));
  await page.getByLabel('Пароль', { exact: true }).fill(randomBytes(24).toString('hex'));
  await button('Зарегистрироваться').click();
  await expect(page.getByRole('heading', { name: 'Проекты APS' })).toBeVisible();

  await button('Загрузить готовый сценарий').click();
  const created = page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/api/v1/projects'));
  await page.getByRole('button',{name:/^S02\./}).click();
  const project=await (await created).json();
  console.log(project.project_id, project.branch_id, project.revision);
  await expect(page.locator('.world-node-component').first()).toBeVisible();
  await button('Сменить проект').click();
  await button('Открыть проект').click();
  await expect(page.locator('.world-node-component').first()).toBeVisible();
  const current = page.locator('.branch-title');
  const git=page.getByRole('tab',{name:'Git и ветви',exact:true});
  await button('IDE').click();
  await expect(page.locator('.source-view')).toBeVisible();
  const result = {
    branch: (await current.innerText()).includes('work') ? 'work' : 'main',
    history: await git.count(),
    extra: await page.locator('.ide-extra:visible').count()
  };
  assert.deepEqual(result, {branch: 'work', history: 1, extra: 0});
  await button('Инструменты IDE').click();
  await page.getByText('Принятый код вычислений', {exact: true}).click();
  await expect(page.locator('.source-fallback textarea')).toBeVisible();
  await page.keyboard.press('Escape');
  for (const viewport of [{width:1366,height:768}, {width:1920,height:1080}]) {
    await page.setViewportSize(viewport);
    let top;
    for (const section of ['IDE', 'Документация', 'Конструктор']) {
      await button(section).click();
      const y = (await current.boundingBox()).y;
      top ??= y;
      assert.ok(Math.abs(y - top) <= 1, section + ' ' + y + ' vs ' + top);
      const bar=page.getByRole('tablist',{name:'Панели рабочей области'});
      await expect(bar.getByRole('tab',{name:'Агент'})).toBeVisible();
      await expect(bar.getByRole('tab',{name:'Git и ветви'})).toBeVisible();
      await git.click();
      await expect(page.getByRole('tabpanel',{name:'Git и ветви'})).toBeVisible();
      await expect(page.getByRole('combobox', {name:'Ветвь проекта'})).toHaveValue('work');
      await expect(page.getByLabel('Состояние проекта')).toHaveValue(project.revision);
      await button('Скрыть панель: Git и ветви').click();
    }
    console.log('Положение имени ветви', viewport.width, top);
  }
  await git.click();
  await button('История Git в IDE').click();
  await expect(page.getByLabel('Сохранение в Git', {exact:true})).toBeVisible();
  await git.click();
  await button('Форк в мой проект').click();
  await page.getByLabel('Название копии').fill('Личный S02');
  await button('Создать независимый проект').click();
  await expect(page.locator('.project-switch')).toContainText('Личный S02');
  await expect(current).toContainText('work');
  await expect(button('Запустить')).toBeEnabled();
  await git.click();
  await button('Новая ветвь').click();
  await page.getByLabel('Имя новой ветви').fill('test-version');
  await button('Создать ветвь из этого состояния').click();
  await expect(current).toContainText('test-version');
  assert.deepEqual(errors, []);
  console.log('Личная ветвь и Git проверены');
} finally { await browser.close(); }
