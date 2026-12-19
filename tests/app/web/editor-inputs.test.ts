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
  assert.equal(inputs.inputAlias(selected, {...file,source:{...file.source,sha256:'changed'}}),'data_fits');
  assert.equal(inputs.inputAlias(selected, manual),'сдвиг');
  assert.equal(inputs.inputAlias(selected, {...manual,source:{...manual.source,revision:'new'}}),'правка');
  const first=inputs.runInput(run,step);
  const next=inputs.runInput(run,{...step,variant:'/front/0'});
  assert.match(inputs.inputAlias({опыт1:first},next),/front_0/);
  assert.match(inputs.inputAlias({опыт1:first},inputs.runInput({...run,job_id:'b'},step)),/_b$/);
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

test('quick analysis declares literal files for the server without requiring a report',()=>{
  const text=`# np.savetxt("comment.txt",x)
note = 'savefig("ignored.png")'
np.savetxt("data.txt", data)
plt.savefig(fname='plot.png')
np.savetxt("data.txt", data)
`;
  const result=inputs.analysis('data.py',{},0,text);
  assert.deepEqual(Object.keys(result.outputs),['data.txt','plot.png']);
  assert.equal(result.outputs['plot.png'].media_type,'image/png');
  assert.equal(result.outputs['data.txt'].media_type,'text/plain');
  assert.ok(result.disk_bytes >= result.log_bytes+Object.values(result.outputs).reduce((n,f)=>n+f.max_bytes,0));
});

test('quick analysis preserves the report and rejects unsafe output paths',()=>{
  const example=inputs.example({});
  const result=inputs.analysis('example.py',{},0,example+"\noutput_path('files/table.csv').write_text('1')");
  assert.deepEqual(Object.keys(result.outputs),['report','files/table.csv']);
  assert.equal(result.outputs.report.path,'report.json');
  assert.equal(result.outputs['files/table.csv'].media_type,'text/csv');
  assert.throws(()=>inputs.analysis('a.py',{},0,"np.savetxt('../elsewhere.txt', values)"),/путь/i);
  assert.deepEqual(inputs.analysis('a.py',{},0,'plt.savefig(name)').outputs,inputs.analysis('a.py',{},0).outputs);
});

test('a direct report remains available next to a figure, without treating input files as outputs',()=>{
  for(const write of ["Path('report.json').write_text('{}')","with open('report.json', 'w') as stream: stream.write('{}')"]){
    const text=write+"\nfig.savefig('plot.png')";
    assert.deepEqual(Object.keys(inputs.analysis('example.py',{},0,text).outputs),['report','plot.png']);
  }
  const read="Path('report.json').read_text()\nopen('report.json', 'r')\nfig.savefig('plot.png')";
  assert.deepEqual(Object.keys(inputs.analysis('example.py',{},0,read).outputs),['plot.png']);
});

test('unbound results already preview distinct readable calls by run, stage and decision',()=>{
  const alias=(item:inputs.Input)=>inputs.inputAlias({},item);
  const items=[inputs.runInput(run,step),inputs.runInput(run,{...step,step:'other'}),
    inputs.runInput(run,{...step,variant:'/front/1'}),inputs.runInput({...run,job_id:'b'},step)];
  const names=items.map(alias);
  assert.equal(new Set(names).size,items.length);
  assert.match(names[0],/оптимизация/iu);
  assert.ok(names.every(inputs.validInputName));
  const long=alias(inputs.runInput(run,{...step,title:'🌍'.repeat(100)+' / '+ 'Имя'.repeat(100)}));
  assert.ok(inputs.validInputName(long));
  assert.equal(inputs.inputAlias({[names[0]]:items[1]},items[0]),names[0]+'_2');
});

test('the catalogue of a plan remains a separate frozen input in either insertion order',()=>{
  const plan=inputs.runInput(run,step);
  const catalogue=inputs.runInput(run,{...step,catalogue:true});
  assert.notEqual(inputs.inputAlias({},plan),inputs.inputAlias({},catalogue));
  assert.notEqual(inputs.inputAlias({data:plan},catalogue),'data');
  assert.notEqual(inputs.inputAlias({data:catalogue},plan),'data');
  const config=inputs.analysis('data.py',{plan,catalogue},0);
  assert.deepEqual(config.results.catalogue,{...plan.source,catalogue:true});
});

test('the name in the displayed report still identifies the run and its operation',async()=>{
  const {shownJson}=await import('../../../src/app/ide_extension/presentation.cjs');
  const input=inputs.runInput({...run,job_id:'07b7212fba8a4c46aa726850db131ac2'},
    {...step,step:'check',title:'check',description:'Допустимое расписание',catalogue:true});
  const name=inputs.inputAlias({},input);
  assert.deepEqual(Object.keys(JSON.parse(shownJson({[name]:123}))),[name]);
  assert.match(name,/проверка/);
});

test('catalogue calls use the displayed planning stage and the local run time without splitting words',()=>{
  const created=new Date(2026,11,19,16,20,3);
  const output={...step,step:'schedule',title:'Исполнение · Планирование',catalogue:true};
  const item=inputs.runInput({...run,created_at:created.toISOString(),job_id:'00000000d441fd'},output);
  assert.equal(inputs.inputAlias({},item),'каталог_планирование_20261219_162003_d441fd');
});
