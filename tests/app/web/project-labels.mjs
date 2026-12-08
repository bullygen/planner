import {writeFile} from 'node:fs/promises';
import path from 'node:path';
import {chromium,expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
const [url,out,project,branch]=process.argv.slice(2);
const browser=await chromium.launch({args:['--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:1500,height:950}});
const button=name=>page.getByRole('button',{name,exact:true});
const audit={};
async function check(screen){
  audit[screen]=await page.evaluate(()=>{
    const pattern=/(?:(?<![a-z0-9.])[a-f0-9]{20,64}(?![a-z0-9.])|[-_][0-9a-f]{8,19}\b)/ig;
    const candidates=[document.body.innerText];
    for(const el of document.querySelectorAll('[title],[aria-label],select')){
      if(!el.getClientRects().length || el.closest('details:not([open])'))continue;
      candidates.push(el.getAttribute('title')??'',el.getAttribute('aria-label')??'');
      if(el instanceof HTMLSelectElement)candidates.push(...Array.from(el.options,o=>o.textContent??''));
    }
    return [...new Set(candidates.flatMap(v=>v.split('\n').filter(x=>x.search(pattern)!==-1).map(x=>x.slice(0,170))))];
  });
}
try{
  await page.goto(url+'/workbench/');
  await page.getByLabel('Имя пользователя').fill('route-owner');
  await page.getByLabel('Пароль',{exact:true}).fill('bounded-browser-route-password');
  await button('Войти').click();await expect(page.locator('.project-list li').first()).toBeVisible();
  await check('projects');
  await page.getByLabel('Найти проект').fill('ПВЗ');
  const card=page.locator('[data-project-id="'+project+'"]');await expect(card).toBeVisible();
  await card.getByRole('button',{name:'История проекта'}).click();
  await page.getByLabel('Ветвь проекта').selectOption(branch);
  await expect(page.getByLabel('Состояние проекта')).toBeVisible();
  await check('history');
  await page.getByText('Снимок конфигурации',{exact:true}).click();await check('history-snapshot');
  await button('К проектам').click();await page.getByLabel('Рабочая ветвь').fill(branch);
  await card.getByRole('button',{name:'Открыть рабочую ветвь'}).click();await check('workbench');
  await page.getByRole('tab',{name:'Объекты',exact:true}).click();await check('objects');
  await button('Документация').click();await button('Текущий проект').click();
  await expect(page.getByRole('region',{name:'Контекст текущего проекта'})).toBeVisible();
  await check('knowledge');
  await button('IDE').click();await page.getByRole('tab',{name:'Агент'}).click();
  const panel=page.getByRole('tabpanel',{name:'Агент'});await panel.getByText('Контекст проекта',{exact:true}).click();
  await check('code-agent');
  await writeFile(path.join(out,'visible-labels.json'),JSON.stringify(audit,null,2));
  if(Object.values(audit).some(rows=>rows.length))throw Error('Generated identity in visible labels');
}finally{await browser.close();}
