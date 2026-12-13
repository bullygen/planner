// A physical edit in Python must also survive the board's normal save and reopen path.
import assert from 'node:assert/strict';
import {randomBytes} from 'node:crypto';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const root=process.argv.at(-1), browser=await chromium.launch();
const page=await browser.newPage({viewport:{width:1600,height:1000}});
function fluxJy(source) {
  const match=source.match(/'sefd': ([0-9.e+-]+) \* u\.Jy/);
  return match ? Number(match[1]) : NaN;
}
const button=name=>page.getByRole('button',{name,exact:true});
try {
  await page.goto(root+'/workbench/');
  await button('Создать аккаунт').click();
  await page.getByLabel('Имя пользователя').fill('physical-'+randomBytes(6).toString('hex'));
  await page.getByLabel('Пароль',{exact:true}).fill(randomBytes(24).toString('hex'));
  await button('Зарегистрироваться').click();
  await button('Загрузить готовый сценарий').click();
  const created=page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname==='/api/v1/projects');
  await page.getByRole('dialog').getByRole('button',{name:/^S02\./}).click();
  await button('Python мира').click();
  const code=page.getByLabel('Код мира на Python');
  await expect(code).toHaveValue(/1000\.0 \* u.Jy/);
  const original=await code.inputValue();
  assert.match(original,/world\.model\(/);
  const edited=original.replace(/exposure=4(?:\.0)? \* u.s/,'exposure=4100 * u.ms').replace('1000.0 * u.Jy','1.8 * u.kJy')
    +'\n# My observation\ndef my_analysis():\n    return 17\n';
  await code.fill(edited);
  await button('Применить к миру').click();
  await expect.poll(async()=>fluxJy(await code.inputValue()),{timeout:20000}).toBeCloseTo(1800,8);
  assert.match(await code.inputValue(),/4\.1 \* u.s/);
  assert.match(await code.inputValue(),/def my_analysis\(\)/);
  const accepted=page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith('/configure'));
  await button('Сохранить мир').click();
  const response=await accepted;assert.ok(response.ok(),await response.text());
  const project=await (await created).json();
  await page.reload();
  await page.getByLabel('Рабочая ветвь').fill(project.branch_id);
  await page.locator('[data-project-id="'+project.project_id+'"]').getByRole('button',{name:'Открыть рабочую ветвь'}).click();
  await page.getByRole('tab',{name:'Объекты',exact:true}).click();
  const saved=page.getByLabel('Сохранённый состав');
  await saved.selectOption('radiometer-world_copy');
  await button('Python мира').click();
  await expect.poll(async()=>fluxJy(await code.inputValue()),{timeout:12000}).toBeCloseTo(1800,8);
  assert.match(await code.inputValue(),/4\.1 \* u.s/);
  assert.match(await code.inputValue(),/def my_analysis\(\)/);
  console.log('S02: exposure 4.1 s, SEFD 1800 Jy, author function retained after reload');
} finally {await browser.close();}
