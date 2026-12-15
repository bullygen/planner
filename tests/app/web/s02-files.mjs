import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {readFile} from 'node:fs/promises';
import {expect} from '../../../src/app/web/node_modules/@playwright/test/index.mjs';
import {readJson} from './browser-read.mjs';

export async function checkFiles(page) {
  const opening=page.waitForResponse(r=>r.request().method()==='POST' && r.url().endsWith('/workspaces'));
  const button = name=>page.getByRole('button',{name,exact:true});
  await button('IDE').click();
  const response=await opening;
  const root=new URL(response.url()).pathname.replace(/\/workspaces$/,'');
  const workspace=root+'/workspaces/'+(await response.json()).id;
  await expect(page.locator('.hosted-ide .cm-content')).toBeVisible();
  const name='measurements.py', data='samples.bin';
  const text='# Измерения\r\nprint(7)\r\n', bytes=[0,255,1,13,10,128,2,0];
  const transfer=await page.evaluateHandle(({name,data,text,bytes})=>{
    const incoming=new DataTransfer();
    incoming.items.add(new File([text],name,{type:'text/x-python'}));
    incoming.items.add(new File([Uint8Array.from(bytes)],data,{type:'application/octet-stream'}));
    return incoming;
  },{name,data,text,bytes});
  const tree=page.locator('.ide-tree');
  for(const event of ['dragover','drop'])await tree.dispatchEvent(event,{dataTransfer:transfer});
  await transfer.dispose();
  const dialog=page.getByRole('dialog',{name:'Добавить файлы'});
  await expect(dialog.getByLabel('Куда добавить '+name)).toHaveValue('text');
  await expect(dialog.getByLabel('Куда добавить '+data)).toHaveValue('data');
  await dialog.getByLabel('Путь для '+name).fill('world.py');
  await expect(button('Добавить в проект')).toBeDisabled();
  await dialog.getByLabel('Путь для '+name).fill(name);
  await button('Добавить в проект').click();
  await expect(dialog).toBeHidden();
  const download=async(where,expected,content)=>{
    const event=page.waitForEvent('download');
    await where.click();
    const item=await event;
    assert.equal(item.suggestedFilename(),expected);
    assert.deepEqual(await readFile(await item.path()),Buffer.from(content));
  };
  const saveOne=async()=>{
    await page.getByRole('treeitem',{name,exact:true}).click({button:'right'});
    await download(page.getByRole('menuitem',{name:'Скачать файл'}),name,text);
  };
  await saveOne();
  await button('Сохранить файлы').click();
  await expect(page.locator('.ide-status')).toContainText('Файлы сохранены');
  await expect.poll(async()=>(await readJson(page,workspace+'/file',{path:name})).text).toBe(text);
  await saveOne();
  const registered=(await readJson(page,root+'/inputs')).inputs.find(item=>item.filename===data);
  assert.equal(registered.reference.size_bytes,bytes.length);
  assert.equal(registered.reference.sha256,createHash('sha256').update(Buffer.from(bytes)).digest('hex'));
  assert.equal(registered.reference.media_type,'application/octet-stream');
  await download(page.getByRole('link',{name:'Скачать '+data}),data,bytes);
  await button('Конструктор').click();
  console.log('Импорт, совпадение имён и поштучное скачивание текста и двоичных данных проверены');
}
