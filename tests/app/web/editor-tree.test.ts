import test from 'node:test';
import assert from 'node:assert/strict';
import {copyName, filename, parent, pathError, rows} from '../../../src/app/web/src/workspace/editor/explorer/tree.ts';

const paths=['world.py','data/run10.py','main.py','data/input/log.csv','data/run2.py','plots/input/log.csv'];

test('folders come first at each level, siblings have natural order and paths stay distinct',()=>{
  const visible=rows(paths,new Set(['plots']));
  assert.deepEqual(visible.map(row=>row.path),[
    'data','data/input','data/input/log.csv','data/run2.py','data/run10.py','plots','main.py','world.py',
  ]);
  assert.deepEqual(visible[2],{path:'data/input/log.csv',name:'log.csv',level:3,folder:false});
  assert.equal(visible[1].folder,true);
  assert.ok(rows(paths,new Set(['data'])).some(row=>row.path==='plots/input/log.csv'));
});

test('moving uses the filename in the target directory or root',()=>{
  const path='данные/опыт 2/поток.py';
  assert.equal(filename(path),'поток.py');
  assert.equal(parent(path),'данные/опыт 2');
  assert.equal(parent(filename(path)),'');
  assert.equal(pathError('модели/'+filename(path),paths),'');
  assert.equal(pathError(filename(path),paths),'');
});

test('creation and moves preserve files and implicit directories',()=>{
  for(const name of ['data','data/input','world.py','world.py/a','data/input/log.csv']){
    assert.ok(pathError(name,paths),name);
  }
  assert.equal(pathError('data/input/new/file.py',paths),'');
});

test('invalid paths and names too long for the workspace are rejected before submit',()=>{
  for(const name of ['', '/abc','-a','abc/','a//b','./file','../x','x/../y','a\\b','a\n.py','a/.GIT/x','.aps/a','я'.repeat(121)]){
    assert.ok(pathError(name,paths),name);
  }
  assert.match(pathError('я'.repeat(121),paths),/^\[1656\] Сократите путь/);
  assert.equal(pathError('я'.repeat(120),paths),'');
});

test('duplicates retain the extension and skip occupied names and folders',()=>{
  assert.equal(copyName('data/run.py',['data/run_copy.py','data/run_copy_2.py/test']),'data/run_copy_3.py');
  assert.equal(copyName('folder.1/README',[]),'folder.1/README_copy');
  assert.equal(copyName('.env',[]),'.env_copy');
});

test('dropped paths cannot overwrite hidden editor bindings or JavaScript object properties',()=>{
  for (const name of ['.aps-editor/inputs.json','dir/.APS-EDITOR/book.py','__proto__','constructor','toString'])
    assert.ok(pathError(name,[]),name);
});

import {inspectFiles,importIssue} from '../../../src/app/web/src/workspace/editor/explorer/imports.ts';

test('dropped UTF-8 keeps BOM, line breaks and folder, binary and large data retain exact bytes',async()=>{
  const text='\ufeff# проверка\r\nprint(7)\r\n';
  const files=[new File([text],'словарь.py'),new File([Uint8Array.of(255,1)],'bad.txt'),
    new File(['abc\0xyz'],'table.dat'),new File([new Uint8Array(512*1024+1)],'large.txt'),
    new File(['PNG'],'plot.png',{type:'image/png'})];
  const rows=await inspectFiles(files,'science',false);
  assert.equal(rows[0].path,'science/словарь.py');
  assert.equal(rows[0].text,text);
  assert.deepEqual(rows.map(row=>row.shared),[false,true,true,true,true]);
  assert.deepEqual(new Uint8Array(await rows[1].file.arrayBuffer()),Uint8Array.of(255,1));
  assert.equal(importIssue(rows,{},true),'');
  assert.match(importIssue(rows,{},false),/Нет права/);
  assert.match(importIssue(rows,{[rows[0].path]:8},true),/занято/);
  assert.match(importIssue(rows,{'large.py':8*1024**2},true),/8 МиБ/);
  assert.equal((await inspectFiles(files.slice(0,1),'',true))[0].shared,true);
});
