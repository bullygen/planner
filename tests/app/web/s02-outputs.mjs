import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFile} from 'node:fs/promises';
import {expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {readJson} from './browser-read.mjs';

export async function checkOutputs(page){
  const button=name=>page.getByRole('button',{name,exact:true});
  const posted=path=>page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith(path),{timeout:14000});
  const opening=posted('/workspaces');
  await button('IDE').click();
  const response=await opening;
  const root=new URL(response.url()).pathname.replace(/\/workspaces$/,'');
  const workspace=root+'/workspaces/'+(await response.json()).id;
  const editor=page.locator('.hosted-ide .cm-content');
  await expect(editor).toBeVisible();
  await button('Новый файл').click();
  const path=page.getByLabel('Имя файла',{exact:true});
  await path.fill('samples.py');
  await path.press('Enter');
  await expect(editor).toHaveAttribute('aria-label','samples.py');
  const array='import numpy as np\nnp.savetxt("curve.txt", np.array([3,5]), fmt="%d")\n';
  const plot='from pathlib import Path\nPath("report.json").write_text(\'{"points": 2}\')\nimport matplotlib.pyplot as plt\nplt.plot([3,5])\nplt.savefig("line.png")\n';
  const results=page.getByRole('region',{name:'Результаты IDE'});
  const download=async link=>{
    const event=page.waitForEvent('download');
    await link.click();
    return readFile(await (await event).path());
  };
  async function save(source,target,mime){
    const row=results.locator('.result-file').filter({hasText:'Скачать '+source});
    await expect(row).toBeVisible({timeout:15000});
    const bytes=await download(row.getByRole('link'));
    if(mime==='image/png')assert.equal(bytes.subarray(0,8).toString('hex'),'89504e470d0a1a0a');
    else assert.equal(bytes.toString(),target==='local.txt'?'3\n7\n':'3\n5\n');
    await row.getByRole('textbox').fill(target);
    await row.getByRole('button',{name:'Сохранить в проект'}).click();
    await expect(row.getByRole('status')).toContainText('В данных проекта · '+target);
    const ref=(await readJson(page,root+'/inputs')).inputs.find(f=>f.filename===target).reference;
    assert.equal(ref.sha256,createHash('sha256').update(bytes).digest('hex'));
    assert.equal(ref.media_type,mime);
    const stored=page.locator('.ide-data').getByRole('link',{name:'Скачать '+target,exact:true});
    assert.deepEqual(await download(stored),bytes);
    console.log(target,mime,bytes.length,ref.sha256);
  }
  await editor.focus();await page.keyboard.insertText(array.replace('[3,5]','[3,7]'));
  await editor.press('Control+Enter');
  await save('curve.txt','local.txt','text/plain');
  await editor.focus();await editor.press('Control+a');await page.keyboard.insertText(array+plot);
  await editor.press('Control+s');
  await expect(page.locator('.ide-status')).toContainText('Файлы сохранены');
  const accepted=posted('/scripts');
  const queued=posted('/scripts/jobs');
  await button('Выполнить скрипт на сервере').click();
  const config=(await accepted).request().postDataJSON().configuration;
  assert.deepEqual(Object.keys(config.outputs).sort(),['curve.txt','line.png','report']);
  const job=await queued;
  if(!job.ok())throw Error(await job.text());
  const id=(await job.json()).job_id;
  await expect.poll(async()=>{
    const result=await readJson(page,workspace+'/jobs/'+id);
    if(result.status==='FAILED')throw Error(JSON.stringify(result.error));
    return result.status;
  },{timeout:30000}).toBe('COMPLETE');
  await expect(results.locator('.analysis-report')).toContainText('points');
  await save('curve.txt','server.txt','text/plain');
  await save('line.png','line.png','image/png');
  assert.equal((await readJson(page,workspace+'/file',{path:'samples.py'})).text,array+plot);
  await button('Конструктор').click();
  await button('IDE').click();
  for(const name of ['local.txt','server.txt','line.png']){
    await expect(page.locator('.ide-data').getByRole('link',{name:'Скачать '+name,exact:true})).toBeVisible();
  }
  await button('Конструктор').click();
}
