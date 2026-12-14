// Use CodeMirror's line dialog so a long document can stay virtualized.
import {expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {readJson} from './browser-read.mjs';

export async function goToPython(page,path,line,column=0){
  await page.locator('[role=treeitem][data-path="'+path+'"]').click();
  const content=page.locator('.hosted-ide .cm-content');
  await expect(content).toHaveAttribute('aria-label',path);
  await content.press('Control+Alt+g');
  const input=page.locator('.hosted-ide .cm-goto-line input[name="line"]');
  await input.fill(line+':'+column);
  await input.press('Enter');
  await expect(input).not.toBeVisible();
  await expect(content).toBeFocused();
  return content;
}

export async function editSketch(page, workspace, source, horizon){
  const marker='    return world', line=source.split('\n').indexOf(marker)+1;
  if(!line)throw Error('Не найден конец построения мира');
  const path='sketch/world.py';
  const content=await goToPython(page,path,line);
  await expect(content).toContainText('return world');
  const physical='    world.settings(horizon_s='+horizon+')';
  await page.keyboard.insertText(physical+'\n');
  await page.getByRole('button',{name:'Сохранить файлы',exact:true}).click();
  await expect.poll(async()=>(await readJson(page,workspace+'/file',{path})).text)
    .toBe(source.replace(marker,physical+'\n'+marker));
}
