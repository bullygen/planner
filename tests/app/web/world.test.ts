import assert from 'node:assert/strict';
import test from 'node:test';
import { replaceWorldInputs, addL2L3, attachModel, mountComponent, removeComponent, linkedWorld, worldProjection, instrumentBinding, receiverMode } from '../../../src/app/web/src/world/world.ts';
import { newPipeline, projection } from '../../../src/app/web/src/workflow/graph.ts';
import {inputModel} from '../../../src/app/web/src/forms/input-model.js';
import {inputFilename} from '../../../src/app/web/src/presentation.ts';
import type { World } from '../../../src/app/web/src/world/world.ts';

const world: World = { type: 'DataProduct', name: 'world', data: { system_id: 'own-world',
  components: [{ id: 'ship', title: 'Ship', kind: 'spacecraft', roles: ['carrier'] },
    { id: 'sensor', title: 'Sensor', kind: 'receiver', roles: ['instrument', 'receiver'] }],
  mounts: [], connections: [], model_bindings: [], observations: [] } };

test('model labels distinguish edited inputs on the board and in binding choices without renaming them',()=>{
  const project=(names:string[])=>Object.fromEntries(names.map(name=>[name,{type:'ExperimentIntent',name}]));
  const catalogue={system_inputs:{antenna:{input_type:'ExperimentIntent',scenarios:[],formats:[]}}};
  const originals=['Радиометр','Радиометр_copy','Радиометр_copy_copy'];
  const render=(names:string[])=>{
    const items=project(names);
    const before=JSON.stringify(items);
    const graph=worldProjection(world,newPipeline('experiment'),{}, {},items,names);
    const labels=graph.nodes.filter(n=>n.data.kind==='model').map(n=>({value:n.data.ref,label:n.data.label}));
    assert.deepEqual(labels.map(r=>r.value),names);
    assert.deepEqual(inputModel.projectInputs({items},catalogue),labels);
    assert.deepEqual(inputModel.projectEntities({items},['ExperimentIntent']),labels);
    assert.equal(JSON.stringify(items),before);
    return labels.map(r=>r.label);
  };
  assert.deepEqual(render(originals),['Радиометр','Радиометр, копия 1','Радиометр, копия 2']);
  const names=[...originals,'Радиометр_copy_2','Радиометр-abcdef01','Радиометр-abcdef01_copy'];
  const labels=render(names);
  assert.equal(new Set(labels).size,names.length);
  assert.ok(labels.every(name=>!String(name).includes('_copy')&&!String(name).includes('abcdef01')));
  assert.deepEqual(render(names.toReversed()).toReversed(),labels);
  const scene=attachModel({...world,name:'world_copy'},'ship',originals[2]);
  const graph=worldProjection(scene,newPipeline('experiment'),{}, {},{...project(originals),world});
  assert.equal(graph.edges.find(e=>e.id==='binding:0')?.ariaLabel,'Радиометр, копия 2 и Ship, выбрать объект модели');
  assert.equal(graph.nodes.find(n=>n.id==='world')?.data.description,'world, копия 1');
  assert.equal(scene.data.model_bindings?.[0].input_ref,originals[2]);
  assert.equal(inputFilename('data_copy/таблица_copy_2.dat'),'data_copy/таблица_copy_2.dat');
});

test('physical topology keeps identities and never interprets layout as physical geometry', () => {
  const attached = attachModel(world, 'ship', 'external-world');
  assert.equal(attached.data.model_bindings?.[0].object_id, '');
  const mounted = mountComponent(attached, 'sensor', 'ship');
  assert.deepEqual(mounted.data.mounts[0].position_m, [null, null, null]);
  assert.deepEqual(mounted.data.mounts[0].quaternion_wxyz, [null, null, null, null]);
  const diagram = worldProjection(mounted, newPipeline('graph'), {}, { 'component:ship': { x: 777, y: 333 } }, {});
  assert.equal(diagram.nodes.find(node => node.id === 'component:ship')?.position.x, 777);
  assert.deepEqual(mounted.data.mounts[0].position_m, [null, null, null]);
  assert.ok(diagram.edges.some(edge => edge.id.startsWith('mount:')));
  assert.equal(world.data.mounts.length, 0);
  assert.throws(() => mountComponent(world, 'ship', 'sensor'));
});

test('L2/L3 board expansion is ordinary editable PipelineDefinition and preserves previous steps', () => {
  const original = { ...newPipeline('graph'), steps: { note: { operation: 'inspect', obj: '@other' } } };
  const pipeline = addL2L3(original, 'world');
  assert.deepEqual(pipeline.steps.note, original.steps.note);
  assert.equal(pipeline.steps.plan_L2.operation, 'schedule');
  assert.equal(pipeline.steps.execute_L3.operation, 'simulate');
  assert.equal(pipeline.steps.execute_L3.obj, '@plan_L2');
  assert.deepEqual(pipeline.steps.program, {operation:'prepare', obj:'@world', attributes:{}, after:[]});
  assert.equal(pipeline.steps.plan_L2.obj, '@program');
  const repeated = addL2L3(pipeline, 'world');
  assert.ok(repeated.steps.plan_L2_2 && repeated.steps.execute_L3_2);
  const diagram = worldProjection(world, pipeline, { world: 'world' }, {}, {});
  assert.ok(diagram.nodes.some(node => node.id === 'calculation:plan_L2'));
  assert.ok(diagram.nodes.some(node => node.id === 'calculation:execute_L3'));
  assert.equal(Object.keys(original.steps).length, 1);
});

test('removing a component never silently removes a requested observation', () => {
  const inUse = structuredClone(world);
  inUse.data.observations = [{ id: 'scan', instrument_ids: ['sensor'] }];
  assert.throws(() => removeComponent(inUse, 'sensor'));
  assert.equal(inUse.data.components.length, 2);
  assert.equal(removeComponent(world, 'sensor').data.components.length, 1);
});

test('instrument model nodes are distinct from a shared carrier model and do not invent unavailable models', () => {
  const value = structuredClone(world);
  value.data.components.push({ id: 'sensor2', title: 'Sensor 2', kind: 'receiver', roles: ['instrument'] });
  value.data.model_bindings = [
    { component_id: 'ship', input_ref: 'physical', object_id: 'station:dish' },
    { component_id: 'sensor', input_ref: 'physical', object_id: 'instrument:a' },
    { component_id: 'sensor2', input_ref: 'physical', object_id: 'instrument:b' },
  ];
  const input = { type: 'ExperimentIntent', name: 'physical', scenario: { profile: { twin: 'antenna' }, config: {
    system_instruments: { a: { measurement_model: { observation: 'receiver-a' } }, b: { measurement_model: null } },
  } } };
  const before = JSON.stringify(value);
  const graph = worldProjection(value, newPipeline('graph'), {}, {}, { physical: input });
  assert.equal(graph.nodes.filter(node => node.data.kind === 'model').length, 1);
  assert.equal(graph.nodes.filter(node => node.data.kind === 'instrument_model').length, 1);
  assert.equal(graph.nodes.find(node => node.id === 'instrument-model:sensor')?.data.label, 'receiver-a');
  assert.equal(graph.nodes.some(node => node.id === 'instrument-model:sensor2'),false);
  assert.equal(graph.edges.filter(edge => edge.className === 'world-edge-measurement').length, 1);
  assert.equal(JSON.stringify(value), before);
  assert.equal(worldProjection(value, newPipeline('graph'), {}, {}, {}).nodes.filter(node => node.data.kind === 'instrument_model').length, 0);
});

test('receiver mode uses provider choices and only exposures of its component, preserving the original model', () => {
  const scene = structuredClone(world);
  scene.data.model_bindings = [{component_id:'sensor', input_ref:'physical', object_id:'instrument:a'}];
  const hash = 'deadbeef'.repeat(8);
  scene.data.observations = ['line', 'blank', hash, 'foreign'].map(id =>
    ({id, instrument_ids: id === 'foreign' ? ['a'] : ['sensor']}));
  const parameters = {mode:'total', on:['line'], reference:'blank', scale:2};
  const physical = {type:'ExperimentIntent', name:'physical', scenario:{config:{system_instruments:{
    a:{measurement_model:{observation:'my-detector', parameters}}, b:{measurement_model:null}}}}};
  const bound = instrumentBinding(scene, 'sensor', {physical})!;
  const schema = {properties:{mode:{enum:['total','difference'], 'x-enum-labels':{difference:'Разность'}},
    on:{type:'array'}, reference:{type:'string'}}, required:['mode','on','reference']};
  const editor = receiverMode(scene, 'sensor', bound, schema)!;
  assert.deepEqual(editor.modes[1], {value:'difference', title:'Разность'});
  assert.deepEqual(editor.scans.map(scan=>scan.value), ['line','blank',hash]);
  assert.ok(!editor.scans.some(scan=>scan.title.includes(hash)));
  assert.throws(()=>editor.apply('unknown',['line'],'blank'));
  assert.throws(()=>editor.apply('difference',['line'],'foreign'));
  assert.throws(()=>editor.apply('difference',['line'],'line'));
  assert.throws(()=>editor.apply('difference',[],'blank'));
  const changed = editor.apply('difference',['line'],hash);
  const next = instrumentBinding(scene, 'sensor', {physical:changed})!;
  assert.deepEqual(next.model.parameters, {mode:'difference',on:['line'],reference:hash,scale:2});
  assert.deepEqual(parameters, {mode:'total',on:['line'],reference:'blank',scale:2});
  assert.equal(receiverMode(scene, 'sensor', {...bound, model:{parameters:{}}}, {}), null);
  const optional = receiverMode(scene, 'sensor', {...bound, model:{parameters:{}}}, {
    properties:{...schema.properties,mode:{...schema.properties.mode,default:'total'}},
    if:{properties:{mode:{const:'difference'}}}, then:{required:['on','reference']}})!;
  assert.equal(optional.mode, 'total');
  assert.throws(()=>optional.apply('difference',['line'],''));
  assert.throws(()=>optional.apply('difference',[],'blank'));
  assert.doesNotThrow(()=>optional.apply('total',[],''));
});

test('saved step key order cannot put L3 before L2; branches share a display level and user positions survive', () => {
  const pipeline = addL2L3(newPipeline('graph'), 'world');
  pipeline.steps.measure_a = { operation: 'run_task', obj: '@execute_L3', task: 'synthesize_instrument' };
  pipeline.steps.measure_b = { operation: 'run_task', obj: '@execute_L3', task: 'synthesize_instrument' };
  pipeline.steps = Object.fromEntries(Object.entries(pipeline.steps).sort(([a], [b]) => a.localeCompare(b)));
  const before = JSON.stringify(pipeline);
  const diagram = worldProjection(world, pipeline, { world: 'world' }, {}, {});
  const node = (id: string) => diagram.nodes.find(node => node.id === 'calculation:' + id)!;
  assert.ok(node('plan_L2').position.y < node('execute_L3').position.y);
  assert.ok(node('execute_L3').position.y < node('measure_a').position.y);
  assert.equal(node('measure_a').position.y, node('measure_b').position.y);
  assert.notEqual(node('measure_a').position.x, node('measure_b').position.x);
  const moved = worldProjection(world, pipeline, { world: 'world' }, { 'calculation:plan_L2': { x: 17, y: 19 } }, {});
  assert.deepEqual(moved.nodes.find(node => node.id === 'calculation:plan_L2')!.position, { x: 17, y: 19 });
  assert.equal(JSON.stringify(pipeline), before);
  const canvas = projection(pipeline, { world: 'world' }, {});
  const shifted = projection(pipeline, { world: 'world' }, { measure_a: { x: 3, y: 7 } });
  assert.deepEqual(shifted.nodes.find(node => node.id === 'measure_a')!.position, { x: 3, y: 7 });
  assert.deepEqual(shifted.nodes.find(node => node.id === 'measure_b')!.position,
    canvas.nodes.find(node => node.id === 'measure_b')!.position);
});

test('one straight mount joins the receiver and carrier that use the same model input',()=>{
  const mounted=mountComponent(structuredClone(world),'sensor','ship');
  mounted.data.model_bindings=[
    {component_id:'ship',input_ref:'physical',object_id:'spacecraft'},
    {component_id:'sensor',input_ref:'physical',object_id:'instrument:receiver'},
  ];
  const g=worldProjection(mounted,newPipeline('graph'),{}, {},{});
  const incident=g.edges.filter(e=>e.source==='component:sensor'||e.target==='component:sensor');
  assert.equal(incident.length,1);
  assert.equal(incident[0].target,'component:ship');
  assert.equal(incident[0].type,'straight');
  assert.equal(mounted.data.model_bindings.length,2);
});

test('baseline delays use one scientific profile across mounted feeds and the bound L4 chain',()=>{
  const w=structuredClone(world);
  const detectors=['a','b','c'];
  w.data.components=detectors.map(id=>({id,title:id,kind:'receiver',roles:['instrument']}));
  w.data.model_bindings=detectors.map(id=>({component_id:id,input_ref:'network',object_id:'instrument:'+id}));
  w.data.observations=[{id:'scan',instrument_ids:detectors}];
  const scene={scenario:'antennaarray',profile:{observation:'eop',science:'fisher'},
    config:{science:{delay_model:{engine:'ariadna'}},system_instruments:{a:{measurement_model:null}}}};
  const input={type:'ExperimentIntent',name:'network',scenario:scene};
  const pipeline=addL2L3(newPipeline('graph'),'world');
  pipeline.steps.delays={operation:'synthesize',obj:'@execute_L3'};
  pipeline.steps.solution={operation:'infer',obj:'@delays'};
  pipeline.steps.unrelated={operation:'synthesize',obj:'@other',after:'execute_L3'};
  const engines=[{kind:'observation',plugin_id:'eop',capabilities:{world_model:{provider_path:['science','delay_model','engine']}}},
    {kind:'science',plugin_id:'fisher',capabilities:{world_model:{title:'Оценка ПВЗ'}}}];
  const project=(items:Record<string,typeof input>)=>worldProjection(w,pipeline,{world:'world',other:'elsewhere'},{},items,[],engines);
  const g=project({network:input});
  assert.deepEqual(g.nodes.filter(n=>n.data.kind==='instrument_model'),[]);
  const node=g.nodes.filter(n=>n.data.kind==='science_profile');
  assert.equal(node.length,1);
  assert.match(String(node[0].data.description),/ARIADNA/);
  assert.equal(g.edges.filter(e=>e.target===node[0].id).length,3);
  assert.deepEqual(g.edges.filter(e=>e.source===node[0].id).map(e=>e.target),['calculation:delays']);
  assert.equal(g.nodes.find(n=>n.id==='calculation:solution')?.data.subtitle,'Оценка ПВЗ, fisher');
  assert.equal(project({}).nodes.some(n=>n.data.kind==='science_profile'),false);
  w.data.observations=[];
  assert.equal(project({network:input}).nodes.some(n=>n.data.kind==='science_profile'),false);
});

test('two experiment inputs retain their execution order and occupy separate rows',()=>{
  const pipeline=newPipeline('comparison');
  pipeline.steps={a:{operation:'inspect',obj:'@trial'},b:{operation:'inspect',obj:'@a'},
    r:{operation:'inspect',obj:'@reference',after:'b'},s:{operation:'inspect',obj:'@r'}};
  const {nodes,edges}=projection(pipeline,{trial:'world-a',reference:'world-b'},{});
  const pos=(id:string)=>nodes.find(n=>n.id===id)!.position;
  assert.equal(pos('a').x,pos('r').x);
  assert.equal(pos('b').x,pos('s').x);
  assert.ok(pos('r').y>pos('a').y);
  assert.equal(pos('r').y,pos('reference').y);
  assert.ok(edges.some(e=>e.id==='order:b:r'));
});

test('a long default workflow wraps without moving saved nodes or changing its edges',()=>{
  const pipeline=newPipeline('long-run');
  let previous='world';
  for(let i=0;i<12;i++){
    const key='step'+i;
    pipeline.steps[key]={operation:'inspect',obj:'@'+previous};
    previous=key;
  }
  const saved={step1:{x:225,y:87}};
  const {nodes,edges}=projection(pipeline,{world:'source'},saved);
  const node=(id:string)=>nodes.find(n=>n.id===id)!;
  assert.deepEqual(node('step1').position,saved.step1);
  assert.equal(node('step5').position.x,node('step4').position.x);
  assert.ok(node('step5').position.y>node('step4').position.y);
  assert.ok(node('step6').position.x<node('step5').position.x);
  assert.equal(node('step6').data.reversePorts,true);
  assert.equal(edges.length,12);
});

test('a source placed on an unfinished world remains on the board before its first observation', () => {
  const draft = structuredClone(world);
  draft.data.components.push({id:'target',title:'Тестовый источник',kind:'sky_source',roles:['target']});
  const view = worldProjection(draft,newPipeline('workflow'),{}, {}, {});
  assert.ok(view.nodes.some(node=>node.id==='component:target'));
});

test('keep the selected reference world when code changes a two-world comparison', () => {
  const reference={...world,name:'second-probe',format_id:'experiment-system-1.0'};
  const trial={...world,name:'trial-probe',format_id:'experiment-system-1.0'};
  const pinned={world:trial.name, reference:reference.name};
  const items={[trial.name]:trial,[reference.name]:reference};
  assert.equal(linkedWorld(items, {world:'trial-old',reference:'reference-old'}, pinned, 'reference-old'), reference);
  assert.equal(linkedWorld(items, {}, pinned), trial);
  assert.equal(linkedWorld(items, {}, pinned, undefined, reference.name), reference);
});

test('model copies retain baseline labels and address the new physical inputs', () => {
  const draft = structuredClone(world);
  draft.data.joint_science = {observation:'array_visibility', config:{participants:{
    ship:{instrument:'feed'}, other:{input_ref:'ship'}, station:{station_id:'station',input_ref:'network'},
  }}};
  draft.data.optimization = {variables:[{targets:[{input_ref:'ship',path:['ship']}]}]};
  const names = new Map([['ship','copy'],['network','network_copy'],['other','untouched']]);
  const changed = replaceWorldInputs(draft, names);
  assert.deepEqual(changed.data.joint_science.config.participants, {
    ship:{instrument:'feed',input_ref:'copy'}, other:{input_ref:'copy'},
    station:{station_id:'station',input_ref:'network_copy'},
  });
  assert.deepEqual(changed.data.optimization.variables[0].targets, [{input_ref:'copy',path:['ship']}]);
  assert.deepEqual(draft.data.joint_science.config.participants.ship,{instrument:'feed'});
  draft.data.joint_science.observation='third-party';
  assert.deepEqual(replaceWorldInputs(draft,names).data.joint_science.config.participants.ship,{instrument:'feed'});
});

test('editing the linked world retains the MSB chain while an unrelated session stays separate',()=>{
  const graph=addL2L3(addL2L3(newPipeline('both'),'left'),'right');
  const bindings={left:'world',right:'other'};
  const draft={...removeComponent(world,'sensor'),name:'world_copy'};
  const steps=(value:World,origin?:string)=>worldProjection(value,graph,bindings,{}, {},[],[],origin)
    .nodes.filter(n=>n.data.kind==='operation').map(n=>n.id);
  assert.equal(steps(world).length,3);
  assert.deepEqual(steps(draft,'world'),steps(world));
  assert.deepEqual(steps(draft),[]);
  assert.equal(bindings.left,'world');
});
