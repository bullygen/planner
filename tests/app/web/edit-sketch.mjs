// Continue a real, unfinished board in the installed code-server before any project input is accepted.
import {expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {readJson} from './browser-read.mjs';

export async function editSketch(page, workspace, source, horizon){
  const button=name=>page.getByRole('button',{name,exact:true});
  const opening=page.waitForResponse(r=>r.request().method()==='POST' && r.url()===workspace+'/open');
  await button('Открыть code-server').click();
  const response=await opening;if(!response.ok())throw Error('Не удалось открыть рабочую область: '+response.status());
  const {generation}=await response.json();
  try{
    const frame=page.frameLocator('iframe[title="code-server проекта"]');
    await expect(frame.locator('.monaco-workbench')).toBeVisible({timeout:26000});
    const trust=frame.getByRole('button',{name:/Yes, I trust the authors/});
    if(await trust.isVisible())await trust.click();
    await expect(frame.locator('.statusbar')).toContainText(/Restricted Mode|APS:/,{timeout:18000});
    const restricted=frame.getByRole('button',{name:/Restricted Mode:/});
    if(await restricted.isVisible()){await restricted.click();await frame.getByRole('button',{name:'Trust',exact:true}).click();await page.keyboard.press('Escape');}
    await expect(frame.locator('.statusbar')).toContainText('APS:',{timeout:18000});
    await frame.locator('.monaco-workbench').click({position:{x:500,y:100}});
    await page.keyboard.press('Control+p');
    await frame.locator('.quick-input-widget .input').fill('sketch/world.py');
    const result=frame.locator('.quick-input-widget').getByRole('option').filter({hasText:'world.py'});
    await expect(result).toHaveCount(1);await result.click();
    await expect(frame.locator('.tabs-container .tab.active .label-name')).toHaveText('world.py');
    await frame.locator('.monaco-editor .overflow-guard:visible').first().click({position:{x:160,y:30}});
    const marker='    return world',lines=source.split('\n'),line=lines.indexOf(marker)+1;
    if(!line)throw Error('Не найден конец построения мира');
    await page.keyboard.press('Control+g');await frame.locator('.quick-input-widget .input').fill(':'+line+':1');await page.keyboard.press('Enter');
    await expect(frame.locator('.quick-input-widget')).not.toBeVisible();
    await page.keyboard.press('Control+Shift+Enter');
    await page.keyboard.insertText('world.settings(horizon_s='+horizon+')');
    await page.keyboard.press('Control+s');await page.keyboard.press('F1');
    const command='APS: Сохранить файл на сервере';
    await frame.locator('.quick-input-widget .input').fill('>'+command);
    await frame.locator('.quick-input-widget').getByText(command,{exact:true}).click();
    const physical='    world.settings(horizon_s='+horizon+')';
    await expect.poll(async()=>{
      const text=(await readJson(page,workspace+'/file',{path:'sketch/world.py'})).text;
      return text.split('\n').filter(line=>line.includes('horizon_s='+horizon)||line.includes('return world'));
    }).toEqual([physical,marker]);
  }finally{
    await page.evaluate(async({workspace,generation})=>{
      const session=await(await fetch('/api/session')).json();
      const stopped=await fetch(workspace+'/stop',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':session.csrf_token},body:JSON.stringify({generation})});
      if(!stopped.ok)throw Error('Не удалось закрыть тестовый редактор');
    },{workspace,generation});
  }
}
