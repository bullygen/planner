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
  assert.equal(pathError('я'.repeat(120),paths),'');
});

test('duplicates retain the extension and skip occupied names and folders',()=>{
  assert.equal(copyName('data/run.py',['data/run_copy.py','data/run_copy_2.py/test']),'data/run_copy_3.py');
  assert.equal(copyName('folder.1/README',[]),'folder.1/README_copy');
  assert.equal(copyName('.env',[]),'.env_copy');
});
