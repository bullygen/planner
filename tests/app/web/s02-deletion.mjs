import assert from 'node:assert/strict';
import {expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {readJson} from './browser-read.mjs';

// Only pass a fresh job produced by the isolated S02 browser test.
export async function checkDeletion(page, job) {
  assert.match(job,/^[a-f0-9]{32}$/);
  const button=(where,name)=>where.getByRole('button',{name,exact:true});
  await button(page,'IDE').click();
  const data=page.locator('.ide-data-run[data-run-id="'+job+'"]');
  await data.locator('.ide-data-toggle').click();
  await button(data,'Удалить результат').click();
  await expect(button(data,'Удалить безвозвратно')).toBeVisible();
  await button(data,'Отмена').click();
  await expect(button(data,'Удалить результат')).toBeVisible();
  await page.getByRole('button',{name:/^Git и ветви/}).click();
  const dialog=page.getByRole('dialog',{name:'Git и ветви'});
  await dialog.getByText('Результаты ветви',{exact:true}).click();
  const row=dialog.locator('[data-run="'+job+'"]');
  await button(row,'Удалить результат').click();
  const deletion=page.waitForResponse(r=>r.request().method()==='DELETE' &&
    new URL(r.url()).pathname.endsWith('/jobs/'+job+'/result'));
  await button(row,'Удалить безвозвратно').click();
  const response=await deletion;
  assert.ok(response.ok(),await response.text());
  const path=new URL(response.url()).pathname;
  const root=path.split('/jobs/')[0];
  assert.equal((await readJson(page,root+'/jobs/'+job)).status,'DELETED');
  assert.equal((await readJson(page,root+'/branches/work/runs')).runs.some(item=>item.id===job),false);
  assert.equal((await page.request.get(new URL(path,response.url()).href)).status(),404);
  await expect(row).toHaveCount(0);
  await button(dialog,'Закрыть историю').click();
  await expect(data).toHaveCount(0);
  await button(page,'Конструктор').click();
  await button(page,'Расписание').click();
  await expect(page.getByLabel('Задание ветви')).not.toHaveValue(job);
  await expect(page.getByLabel('Задание ветви').locator('option[value="'+job+'"]')).toHaveCount(0);
  console.log('Удалён тестовый результат',job);
}
