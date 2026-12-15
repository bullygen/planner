import {expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {readJson} from './browser-read.mjs';

export async function checkFolding(page) {
  const button = name => page.getByRole('button',{name,exact:true});
  const opened = page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/workspaces'));
  await button('IDE').click();
  const response = await opened;
  const base = new URL(response.url()).pathname+'/'+(await response.json()).id;
  const read = async path => (await readJson(page,base+'/file',{path})).text;
  const original=await read('world.py');
  const editor=page.locator('.hosted-ide .cm-content');
  const file=async name=>{
    await page.getByRole('treeitem',{name,exact:true}).click();
    await expect(editor).toHaveAttribute('aria-label',name);
  };
  await file('world.py');
  const folds=editor.locator('.cm-foldPlaceholder');
  const arrow=page.locator('.browser-editor .cm-foldGutter [title="Свернуть блок"]').first();
  // The introductory comments in S02 must be collapsible without scrolling.
  await arrow.click();
  await expect(folds.first()).toBeVisible();
  await expect(button('Сохранить файлы')).toBeDisabled();
  await file('main.py');
  await file('world.py');
  await expect(folds.first()).toBeVisible();
  await page.locator('.ide-fold summary').click();
  await page.locator('.ide-fold button').filter({hasText:'Развернуть всё'}).click();
  await expect(folds).toHaveCount(0);
  // Add an ordinary Python dictionary in this disposable project. Saving folded text must keep every line.
  const text="properties = {\n\t'first': {\n\t\t'value': 7,\n\t},\n\t'second': {\n\t\t'value': 9,\n\t},\n}\n";
  await editor.focus();
  await page.keyboard.press('Control+Home');
  await page.keyboard.insertText(text);
  await page.keyboard.press('Control+Home');
  await page.keyboard.press('ArrowDown');
  await page.locator('.ide-fold summary').click();
  await page.locator('.ide-fold button').filter({hasText:'Свернуть с таким отступом'}).click();
  await expect.poll(()=>folds.count()).toBeGreaterThanOrEqual(2);
  await page.keyboard.press('Control+s');
  await expect.poll(()=>read('world.py')).toBe(text+original);
  await expect(page.locator('.ide-status')).toContainText('Файлы сохранены');
  await expect(editor).toHaveAttribute('aria-label','world.py');
  await expect(folds.first()).toBeVisible();
  await editor.focus();
  await page.keyboard.press('Control+Alt+]');
  await expect(folds).toHaveCount(0);
  await editor.focus();
  await page.keyboard.press('Control+a');
  await page.keyboard.insertText(original);
  await expect(button('Сохранить файлы')).toBeEnabled();
  await page.keyboard.press('Control+s');
  await expect.poll(()=>read('world.py')).toBe(original);
  await expect(button('Сохранить файлы')).toBeDisabled();
  await button('Конструктор').click();
  console.log('Сворачивание, возврат на вкладку и сохранение world.py проверены');
}
