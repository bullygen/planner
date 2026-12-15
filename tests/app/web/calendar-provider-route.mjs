import {readFile,writeFile} from 'node:fs/promises';
import path from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {openSelection,markField,applySelection} from './calendar-selection.mjs';
const [url,out,kind]=process.argv.slice(2),info=JSON.parse(await readFile(path.join(out,kind+'-calendar.json'),'utf8'));
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1520,height:1080}}), errors=[];
page.on('pageerror',e=>errors.push(String(e)));
try{
  await page.goto(url+'/workbench/');await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
  await page.getByRole('button',{name:'Войти',exact:true}).click();
  await page.getByLabel('Найти проект').fill(info.case.project);await page.getByLabel('Рабочая ветвь').fill(info.case.branch);
  await page.locator('[data-project-id="'+info.case.project+'"]').getByRole('button',{name:'Открыть рабочую ветвь'}).click();
  await page.getByRole('button',{name:'Расписание',exact:true}).click();const pane=page.getByRole('region',{name:'Расписание',exact:true});
  if(kind==='mujoco'){
    const scipy=JSON.parse(await readFile(path.join(out,'scipy-calendar.json'),'utf8'));
    if(scipy.case.project!==info.case.project)throw Error('Expected two results on the same branch');
    await pane.getByRole('combobox',{name:/Задание ветви/}).selectOption(scipy.case.job_id);
    await expect(pane.locator('.aps-calendar-figure .barlayer').first()).toBeVisible();
    const old=await openSelection(pane);
    await markField(old,scipy.series.id);await applySelection(old);
    await expect.poll(()=>pane.locator('.aps-calendar-figure').evaluate(el=>el.data.filter(t=>t.mode==='lines+markers' && t.x.length).length)).toBeGreaterThan(0);
  }
  await pane.getByRole('combobox',{name:/Задание ветви/}).selectOption(info.case.job_id);
  const fig=pane.locator('.aps-calendar-figure');
  await expect(fig.locator('.barlayer').first()).toBeVisible();
  if(kind==='scipy'){
    await pane.getByText('Правка и проверка',{exact:true}).click();
    await pane.getByText('Подобрать новое время',{exact:true}).click();
    await expect(pane.getByLabel('Какие действия переносить').locator('option')).toHaveText(['Весь план']);
    await expect(pane.getByLabel('Начало окна поиска, с')).toHaveCount(0);
    await pane.getByText('Правка и проверка',{exact:true}).click();
  }
  if(kind==='mujoco')await expect(pane.getByRole('button',{name:/^Графики \(/})).toHaveCount(0);
  const picker=await openSelection(pane);
  await markField(picker,info.series.id);await markField(picker,'panel:conditions');await markField(picker,'panel:constraints');
  if(!info.origin.network_available)await expect(picker.locator('input[value="panel:network"]')).toHaveCount(0);
  await applySelection(picker);
  await expect.poll(()=>fig.evaluate(el=>el.data?.filter(t=>t.mode==='lines+markers'&&t.x?.length).length??0),{timeout:12000}).toBeGreaterThan(0);
  await pane.getByRole('button',{name:'Таблица условий',exact:true}).click();
  await expect(pane.getByRole('table')).toContainText('Длительность');
  await pane.getByRole('button',{name:'Граф ограничений',exact:true}).click();
  await expect(pane.locator('.csp-diagram .react-flow__node').first()).toBeVisible();
  await fig.scrollIntoViewIfNeeded();await page.screenshot({path:path.join(out,kind+'-schedule.png')});
  await pane.getByRole('table').scrollIntoViewIfNeeded();await page.screenshot({path:path.join(out,kind+'-conditions.png')});
  if(errors.length)throw Error(JSON.stringify(errors));
  await writeFile(path.join(out,kind+'-browser.json'),JSON.stringify({errors,field:info.series,solver:info.origin,
    shown:await fig.evaluate(el=>el.data.filter(t=>t.mode==='lines+markers').map(t=>({name:t.name,points:t.x.length})))},null,2));
}finally{await browser.close();}
