import {writeFile} from 'node:fs/promises';
import path from 'node:path';
import {chromium, expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';

const [url, output, project, branch, system] = process.argv.slice(2);
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1600,height:1000}});
const button=name=>page.getByRole('button',{name,exact:true});
const errors=[];page.on('pageerror',e=>errors.push(String(e)));
try {
  await page.goto(url+'/workbench/');
  await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
  await button('Войти').click();
  await page.getByLabel('Найти проект').fill(project);
  await expect(page.locator('.project-list li')).toHaveCount(1);
  await page.getByLabel('Рабочая ветвь').fill(branch);
  await button('Открыть рабочую ветвь').click();
  await button('Мир и модели').click();
  await page.getByRole('tab',{name:'Объекты',exact:true}).click();
  await page.getByLabel('Сохранённый состав').selectOption(system);
  const pane=page.locator('.world-connections').first();
  await pane.locator('summary').click();
  await expect(pane).toContainText('Наземная антенна');
  await expect(pane).toContainText('Орбитальный аппарат');
  await expect(pane).toContainText('кинематики');
  await expect(pane.getByRole('button',{name:'Настроить привязку'})).toHaveCount(2);
  await page.screenshot({path:path.join(output,'mixed-models.png')});
  const labels=await pane.locator('section').allTextContents();
  await pane.getByRole('button',{name:'Настроить привязку'}).last().click();
  await expect(button('Удалить выбранную связь')).toBeVisible();
  if(errors.length) throw Error(errors.join('\n'));
  await writeFile(path.join(output,'mixed-browser.json'),JSON.stringify({project,branch,labels,errors,physical_execution:false},null,2));
} catch(e){await writeFile(path.join(output,'world-failure.txt'),await page.locator('body').innerText());throw e;}
finally{await browser.close();}
