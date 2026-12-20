import { randomBytes } from 'node:crypto';
import { expect } from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

export async function registerAccount(page) {
  const button = name => page.getByRole('button', { name, exact: true });
  await expect(page.getByRole('heading', { name: 'Вход в APS' })).toBeVisible();
  await button('Создать аккаунт').click();
  await page.getByLabel('Имя пользователя').fill('snapshot-e2e-' + randomBytes(6).toString('hex'));
  await page.getByLabel('Пароль', { exact: true }).fill(randomBytes(24).toString('hex'));
  await button('Зарегистрироваться').click();
  await expect(page.getByRole('heading', { name: 'Проекты APS' })).toBeVisible();
}
