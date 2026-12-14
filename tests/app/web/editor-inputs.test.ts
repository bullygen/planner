import assert from 'node:assert/strict';
import test from 'node:test';
import * as inputs from '../../../src/app/web/src/workspace/editor/analysis.ts';

const run = {title:'Расчёт',job_id:'a',revision:'r',created_at:'2026-12-14T05:42:00Z'};
const step = {title:'Оптимизация',description:'Весь результат',step:'best',variant:null};
const file = {label:'data.fits',source:{filename:'data.fits',sha256:'checksum'},bytes:7*1024**2};
const manual = {label:'Правка',source:{manual_schedule:'Правка',revision:'old'},bytes:0};

test('a repeated insertion reuses the same alias only for the same pinned source',()=>{
  const selected={опыт1:file, сдвиг:manual};
  assert.equal(inputs.inputAlias(selected, {...file,label:'other'}),'опыт1');
  assert.equal(inputs.inputAlias(selected, {...file,source:{...file.source,sha256:'changed'}}),'опыт2');
  assert.equal(inputs.inputAlias(selected, manual),'сдвиг');
  assert.equal(inputs.inputAlias(selected, {...manual,source:{...manual.source,revision:'new'}}),'опыт2');
  const first=inputs.runInput(run,step);
  const next=inputs.runInput(run,{...step,variant:'/front/0'});
  assert.equal(inputs.inputAlias({опыт1:first},next),'опыт2');
  assert.equal(inputs.inputAlias({опыт1:first},inputs.runInput({...run,job_id:'b'},step)),'опыт2');
  assert.equal(inputs.inputAlias({опыт1:first},inputs.runInput(run,step)),'опыт1');
});

test('the inserted Python and generated report use paths for project files and binary results',()=>{
  const chart=inputs.runInput(run,{...step,title:'График',description:'Файл',size_bytes:1234});
  const result=inputs.runInput(run,{...step,description:'JSON',size_bytes:50});
  assert.equal(inputs.inputCall('файл',file),'input_path("файл")');
  assert.equal(inputs.inputCall('график',chart),'input_path("график")');
  assert.equal(inputs.inputCall('данные',result),'read_result("данные")');
  assert.equal(inputs.inputCall('правка',manual),'read_result("правка")');
  assert.equal(inputs.inputCall('a"b',result),'read_result("a\\"b")');
  const code=inputs.example({chart,result});
  assert.ok(code.includes('input_path("chart").stat().st_size'));
  assert.ok(code.includes('summary(read_result("result"))'));
  assert.equal(chart.bytes,1234);
});

test('analysis preserves the variant, revision and byte budget and caps large projects',()=>{
  const output=inputs.runInput(run,{...step,variant:'/front/0',size_bytes:1024});
  const config=inputs.analysis('scripts/compare.py',{file,manual,output},512);
  assert.deepEqual(config.inputs,{file:file.source});
  assert.deepEqual(config.results,{manual:manual.source,output:{job_id:'a',revision:'r',step:'best',variant:'/front/0'}});
  assert.equal(config.disk_bytes,32*1024**2 + 3*(512+file.bytes+1024));
  assert.equal(inputs.analysis('analysis.py',{file},1024**3).disk_bytes,512*1024**2);
});

test('existing input names can include safe project subdirectories',()=>{
  assert.equal(inputs.validInputName('geometry/mesh.vtk'),true);
  assert.equal(inputs.validInputName('кривая 1'),true);
  for(const name of ['', ' ', '/tmp/test', 'a//file', '../geometry', 'a/../b', 'a/.git/HEAD',
    'file/', 'a\\b', 'C:/data', '.aps/secrets', 'toString', '__proto__', 'я'.repeat(121)]){
    assert.equal(inputs.validInputName(name),false,name);
  }
  assert.equal(inputs.inputCall('geometry/mesh.vtk',file),'input_path("geometry/mesh.vtk")');
});

import {insertion,setLinks} from '../../../src/app/web/src/workspace/editor/links.ts';

test('an empty file becomes a runnable script with the selected input and report',()=>{
  const edit=insertion('', 'данные', inputs.inputCall('данные',manual),0,0);
  assert.equal(edit.insert,inputs.example({данные:manual}));
});

test('insertion preserves imports, the module docstring and the rest of the script',()=>{
  const text='"""Описание"""\nfrom __future__ import annotations\nvalue = 1';
  const edit=insertion(text,'данные',inputs.inputCall('данные',manual),text.length-1,text.length);
  assert.equal(edit.insert,'read_result("данные")');
  assert.equal(edit.position,text.indexOf('value'));
  assert.equal(edit.imports,'from planner.client.script import read_result\n');
});

test('the last removal clears only the active script bindings',()=>{
  const links={'analysis.py':{chosen:{file},bytes:2}};
  const next=JSON.parse(setLinks(links,'other.py',{manual},3)!);
  assert.deepEqual(JSON.parse(setLinks(next,'other.py',{},3)!),links);
  assert.equal(setLinks(links,'analysis.py',{},2),null);
});

test('the example keeps schedule feasibility visible alongside the duration',()=>{
  assert.match(inputs.example({}),/plan\.get\("status"/);
});
