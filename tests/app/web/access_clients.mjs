import assert from 'node:assert/strict';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {readJson} from './browser-read.mjs';

const [url,project] = process.argv.slice(2);
const browser = await chromium.launch({args:['--disable-dev-shm-usage']});
const button=(page,name)=>page.getByRole('button',{name,exact:true});
async function signIn(name) {
  const context=await browser.newContext({viewport:{width:1366,height:900}});
  const page=await context.newPage();
  await page.goto(url+'/workbench/');
  await page.getByLabel('Имя пользователя').fill(name);
  await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
  await button(page,'Войти').click();
  await expect(page.locator('[data-project-id="'+project+'"]')).toBeVisible();
  return page;
}
try {
  const owner=await signIn('route-owner'), member=await signIn('route-other');
  const card=member.locator('[data-project-id="'+project+'"]');
  await button(card,'Входные файлы').click();
  await button(member,'calibration.csv').click();
  await expect(member.getByRole('heading',{name:'calibration.csv'})).toBeVisible();
  const board=await member.context().newPage();
  await board.goto(url+'/workbench/');
  await board.getByLabel('Рабочая ветвь').fill('receiver-notes');
  await button(board.locator('[data-project-id="'+project+'"]'),'Открыть рабочую ветвь').click();
  const branchUrl='/api/v1/projects/'+project+'/branches/receiver-notes';
  await button(board,'Вычисления').click();
  const initial=await readJson(board,branchUrl);
  const previous=Object.keys(initial.project.items[initial.active_workflow]?.steps ?? {});
  const canvas=board.locator('.canvas[aria-label="Схема вычислений"]');
  const nodes=canvas.locator('.react-flow__node[data-id^="step_"]');
  const objects=board.getByRole('tab',{name:'Объекты',exact:true});
  if(await objects.getAttribute('aria-selected')!=='true') await objects.click();
  await expect(nodes).toHaveCount(previous.filter(id=>id.startsWith('step_')).length);
  await board.getByLabel('Поиск операции').fill('inspect');
  await board.locator('[data-operation="inspect"]').click();
  await expect(nodes).toHaveCount(previous.filter(id=>id.startsWith('step_')).length+1);
  const draftId=(await nodes.evaluateAll(items=>items.map(node=>node.dataset.id))).find(id=>!previous.includes(id));
  assert.ok(draftId);
  const draft=canvas.locator('[data-id="'+draftId+'"]');

  await button(owner.locator('[data-project-id="'+project+'"]'),'Участники и доступ').click();
  async function setScope(full) {
    await button(owner,'Изменить права route-other').click();
    await owner.getByRole('combobox',{name:/^Роль/}).selectOption(full?'editor':'reader');
    const read=owner.getByRole('group',{name:'Область чтения',exact:true});
    await read.getByLabel('Вся конфигурация').setChecked(full);
    if(!full) await read.getByRole('textbox').fill('/items/receiver/data/duration_s');
    await button(owner,'Сохранить права').click();
    await expect(owner.getByRole('region',{name:'Права участника'})).toHaveCount(0);
  }
  await setScope(false);
  await expect(member.getByRole('alert')).toBeVisible({timeout:12000});
  await expect(button(member,'calibration.csv')).toHaveCount(0);
  await expect(member.locator('[data-file-hash]')).toHaveCount(0);
  await button(board,'Вычисления').click();
  await expect(draft).toHaveCount(0);
  await expect(button(board,'Сохранить вычисления')).toHaveCount(0);
  assert.equal((await readJson(board,branchUrl)).active_workflow,null);
  // A change of read scope starts a new editor view; returning to the old scope restores its draft.
  await setScope(true);
  await button(board,'Вычисления').click();
  await expect(draft).toBeVisible({timeout:12000});
  assert.equal((await readJson(board,branchUrl)).revision,initial.revision);
  await expect(button(member,'calibration.csv')).toBeVisible();
  await setScope(false);
  await expect.poll(async()=> (await readJson(board,branchUrl)).active_workflow).toBeNull();
  await expect(draft).toHaveCount(0);
  await button(member,'К проектам').click();
  await expect(card).toBeVisible();
  await expect(button(card,'Входные файлы')).toHaveCount(0);
  await button(card,'История проекта').click();
  await member.getByLabel('Ветвь проекта').selectOption('access-check');
  await member.getByText('Снимок конфигурации',{exact:true}).click();
  const visible=JSON.parse(await member.locator('.project-history pre').first().innerText());
  assert.deepEqual(visible,{items:{receiver:{data:{duration_s:25}}}});
  console.log('File window and board followed the live grant; the original draft was restored at the original scope');
} finally {
  await browser.close();
}
