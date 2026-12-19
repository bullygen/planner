import assert from 'node:assert/strict';
import test from 'node:test';
import { appendOperation, comparisonSteps, editParameters, graphWindow, newPipeline, projection, references, workflowOverview } from '../../../src/app/web/src/workflow/graph.ts';
import type { Pipeline } from '../../../src/app/web/src/workflow/graph.ts';

test('the first board graph uses the implicit Python experiment profile', () => {
  assert.deepEqual(newPipeline('workflow').profile, { type: 'EngineProfile', name: 'project-source' });
});

test('MSB reference spelling, implicit predecessors and explicit ordering survive projection', () => {
  const graph: Pipeline = { type: 'PipelineDefinition', name: 'graph', steps: {
    first: { operation: 'inspect', get: 'data' },
    second: { operation: 'inspect', obj: '@first', after: 'input', attributes: { get: '@input.data' } },
  } };
  const before = JSON.stringify(graph);
  const projected = projection(graph, { input: 'saved-object' }, { first: { x: 12, y: 34 } });
  assert.equal(JSON.stringify(graph), before);
  assert.deepEqual(projected.nodes.find(node => node.id === 'first')?.position, { x: 12, y: 34 });
  assert.deepEqual(projected.edges.map(edge => edge.id), ['data:input:first', 'data:first:second', 'data:input:second', 'order:input:second']);
  assert.deepEqual(references(['@@literal', '@name.with.dot', { nested: '@input.data' }], new Set(['name.with.dot', 'input'])), ['name.with.dot', 'input']);
});

test('parameter edits respect both public spellings without changing stable step metadata', () => {
  const original = { operation: 'inspect', get: 'old', obj: '@source', after: ['predecessor'], attributes: { name: 'result' } };
  const next = editParameters(original, { get: 'data', name: undefined }, ['get', 'name']);
  assert.equal(next.get, 'data');
  assert.deepEqual(next.attributes, {});
  assert.equal(next.obj, '@source');
  assert.deepEqual(next.after, ['predecessor']);
  assert.equal(original.get, 'old');
  assert.deepEqual(editParameters({ operation: 'inspect', attributes: { get: 'old' } }, { get: 'data' }).attributes, { get: 'data' });
  assert.throws(() => editParameters(original, { operation: 'other' }));
});

test('large graph pages cover every node without changing references between pages', () => {
  const steps = Object.fromEntries(Array.from({length:5000}, (_,i) => ['s'+i,
    {operation:'inspect', obj:i ? '@s'+(i-1) : '@input', ...(i>1 ? {after:'s'+(i-2)} : {})}]));
  const graph = projection({type:'PipelineDefinition',name:'large',steps},{input:'source'},{});
  const seen = new Set<string>();
  for (let page=0; seen.size<graph.nodes.length; page++) {
    const visible=graphWindow(graph,page);
    assert.ok(visible.nodes.length<=200);
    for (const node of visible.nodes) { assert.ok(!seen.has(node.id)); seen.add(node.id); }
    const ids=new Set(visible.nodes.map(n=>n.id));
    assert.ok(visible.edges.every(e=>ids.has(e.source) && ids.has(e.target)));
  }
  assert.equal(seen.size,5001);
  assert.ok(graph.edges.some(e=>e.source==='s158' && e.target==='s159'));
  assert.equal(graph.edges.length,9998);
});

test('adding a block to a Python program retains the order after sorted storage', ()=>{
  const graph:Pipeline={type:'PipelineDefinition',name:'test',steps:{
    a_last:{operation:'simulate',obj:'@z_first',attributes:{},after:['z_first']},
    z_first:{operation:'schedule',obj:'@world',attributes:{},after:[]}}};
  const {pipeline,id}=appendOperation(graph, {world:'network'}, {operation:'inspect'});
  assert.deepEqual(pipeline.steps[id],{operation:'inspect',obj:'@a_last',after:['a_last'],attributes:{}});
  assert.equal(Object.keys(graph.steps).length,2);
});

test('unassigned inputs stay visible in a sketch and prevent publication', async()=>{
  const {missingBindings}=await import('../../../src/app/web/src/workflow/graph.ts');
  assert.deepEqual(missingBindings({world:'array',families:''}),['families']);
  const graph:Pipeline={type:'PipelineDefinition',name:'test',steps:{
    training:{operation:'train', obj:'@families', attributes:{initial_model:'@world'}}}};
  const view=projection(graph,{families:'',world:'array'},{});
  assert.equal(view.nodes.find(n=>n.id==='families')?.data.label,'families\nВыберите объект');
  assert.equal(view.edges.filter(e=>e.id.startsWith('data:')).length,2);
});

test('training overview keeps dependencies and edit targets after renaming and sorting steps', () => {
  for (const transfer of [false, true]) {
    const bindings: Record<string, string> = { sky: 'world', sample: 'archive' };
    if (transfer) bindings.test = 'holdouts';
    const pipeline: Pipeline = { type: 'PipelineDefinition', name: 'study', steps: {} };
    let last = '';
    function add(id: string, operation: string, obj = last, attributes = {}) {
      pipeline.steps[id] = { operation, obj: '@' + obj, after: last ? [last] : [], attributes };
      last = id;
    }
    add('intent', 'prepare', 'sky');
    const preparation = ['generate_training_instances', 'solve_teacher', 'perturb_plans', 'select_simulation_batch',
      'simulate_training', 'run_science_generator', 'build_dataset'];
    if (transfer) {
      for (const id of ['original','fresh','adapted']) add(id, 'train', 'intent',
        { training_data: '@sample', ...(id === 'adapted' && { initial_model: '@original' }) });
      add('trial', 'propose', 'intent', { model_entry: '@adapted' });
      add('fix', 'repair');
    } else {
      preparation.forEach((op, i) => add('data' + i, op, i ? last : 'sample'));
      add('network', 'train');
      add('scores', 'benchmark', 'network', { dataset: '@data6' });
      add('trial', 'propose', 'intent', { training_run: '@network' });
    }
    for (const op of ['check', 'simulate', 'synthesize', 'infer']) add('my_' + op, op);
    if (transfer) add('scores', 'run_task', 'test', { scratch: '@fresh', adapted: '@adapted' });
    pipeline.steps = Object.fromEntries(Object.entries(pipeline.steps).sort());
    const graph = projection(pipeline, bindings, { intent: { x: 9000, y: 3 } });
    const snapshot = structuredClone({ pipeline, bindings, graph });
    assert.deepEqual([graph.nodes.length, graph.edges.length], transfer ? [14, 28] : [17, 31]);
    const view = workflowOverview(pipeline, bindings, graph);
    assert.ok(view);
    assert.deepEqual({ pipeline, bindings, graph }, snapshot);
    assert.deepEqual([view.nodes.length, view.edges.length], transfer ? [7, 8] : [7, 9]);
    const stage = (label: string) => view.nodes.find(n => n.data.label === label)!;
    const session = stage('Контрольный сеанс');
    assert.deepEqual(session.data.members, ['trial', ...(transfer ? ['fix'] : []), 'my_check', 'my_simulate', 'my_synthesize', 'my_infer']);
    if (transfer) assert.deepEqual(stage('Обучение').data.members, ['original','fresh','adapted']);
    else assert.deepEqual(stage('Подготовка выборки').data.members, preparation.map((_, i) => 'data' + i));
    const [source, target] = transfer ? [session.id, 'scores'] : ['scores', session.id];
    assert.ok(view.edges.some(e => e.source === source && e.target === target && e.label === 'порядок'));
    assert.ok(view.edges.some(e => e.label === 'данные и порядок'));
    assert.ok(view.nodes.every(n => n.position.x < 9000));
    assert.deepEqual(new Set(view.nodes.flatMap(n => n.data.members ?? n.id)), new Set(graph.nodes.map(n => n.id)));
    const positions = new Map(view.nodes.map(node => [node.id, node.position]));
    for (const edge of view.edges) {
      const a = positions.get(edge.source)!, b = positions.get(edge.target)!;
      assert.ok(!view.nodes.some(n => n.position.x === (a.x + b.x)/2 && n.position.y === (a.y + b.y)/2),
        `edge label hidden behind a block: ${edge.source} / ${edge.target}`);
    }
    const broken = () => workflowOverview(pipeline, bindings, projection(pipeline, bindings, {}));
    // An external intermediate dependency cannot be hidden behind a circular link to the stage.
    pipeline.steps.extra = { operation: 'inspect', obj: '@my_check' };
    pipeline.steps.my_simulate.after = ['extra'];
    assert.equal(broken(), null);
    delete pipeline.steps.extra;
    pipeline.steps.my_simulate.after = ['my_check'];
    pipeline.steps.my_simulate.obj = '@intent';
    assert.equal(broken(), null);
  }
});

test('training stages never merge independent datasets, branches or interleaved steps', () => {
  const bindings = { sky: 'world', day: 'a', night: 'b' };
  const pipeline: Pipeline = { type: 'PipelineDefinition', name: 'study', steps: {} };
  const overview = () => workflowOverview(pipeline, bindings, projection(pipeline, bindings, {}));
  const training = { operation: 'train', obj: '@sky', training_data: '@day' };
  pipeline.steps.a = training;
  pipeline.steps.b = { ...training, training_data: '@night', after: 'a' };
  assert.equal(overview(), null);
  pipeline.steps.b = { ...training, after: 'a' };
  pipeline.steps.c = training;
  pipeline.steps.d = { ...training, after: 'c' };
  const stages = overview()!.nodes.filter(n => n.data.members);
  assert.deepEqual(stages.map(n => n.data.members), [['a', 'b'], ['c', 'd']]);
  assert.notEqual(stages[0].id, stages[1].id);
  pipeline.steps.extra = { operation: 'inspect', obj: '@a' };
  pipeline.steps.b.after = ['a', 'extra'];
  assert.equal(overview(), null);
});

test('one saved session resolves its own outputs by data flow without a search or second world', ()=>{
  const bindings={a:'reference',z:'study'};
  const pipeline:Pipeline={type:'PipelineDefinition',name:'experiment',steps:{}};
  const resolve=()=>comparisonSteps(pipeline,bindings);
  const overview=()=>workflowOverview(pipeline,bindings,projection(pipeline,bindings,{}));
  function session(source:string){
    let last=source;
    return ['prepare','schedule','check','simulate','synthesize','infer'].map((operation,i)=>{
      const id=source+(8-i);
      pipeline.steps[id]={operation,obj:'@'+last,after:i?[last]:[]};
      return last=id;
    });
  }
  const first=session('z');
  pipeline.steps=Object.fromEntries(Object.entries(pipeline.steps).sort());
  const before=structuredClone(pipeline);
  assert.deepEqual(resolve(),{input:'z',steps:{plan:'z6',execution:'z5',measurements:'z4',estimate:'z3'}});
  assert.equal(overview(),null);
  assert.deepEqual(pipeline,before);
  pipeline.steps.z8.after='z3';assert.equal(resolve(),null);
  pipeline.steps.z8.after=[];
  pipeline.steps.duplicate={...pipeline.steps.z3};assert.equal(resolve(),null);
  delete pipeline.steps.duplicate;
  pipeline.steps.z4.obj='@z5.data';assert.equal(resolve(),null);
  pipeline.steps.z4.obj='@z5';
  const second=session('a');
  assert.equal(resolve(),null);
  const view=overview()!;
  assert.deepEqual(view.nodes.filter(n=>n.data.members).map(n=>n.data.members),[first,second]);
  assert.deepEqual(new Set(view.nodes.flatMap(n=>n.data.members ?? n.id)),new Set([...first,...second,'z','a']));
  pipeline.steps.a4.obj='@z5';assert.equal(overview(),null);
  delete pipeline.steps.a4;assert.equal(overview(),null);
});

test('deleting one block detaches downstream steps without removing their parameters',async()=>{
  const {removeBlock}=await import('../../../src/app/web/src/workflow/graph.ts');
  const graph:Pipeline={type:'PipelineDefinition',name:'test',steps:{
    a:{operation:'prepare',obj:'@world'},
    b:{operation:'schedule',after:'a',attributes:{iterations:7}},
    c:{operation:'simulate',obj:'@a',after:['@a','b']},
  }};
  const result=removeBlock(graph,{world:'system'},'a');
  assert.deepEqual(result.pipeline.steps,{
    b:{operation:'schedule',obj:null,after:[],attributes:{iterations:7}},
    c:{operation:'simulate',obj:null,after:['b']},
  });
  assert.equal(graph.steps.a.obj,'@world');
  assert.deepEqual(removeBlock(graph,{world:'system'},'world').bindings,{});
  graph.steps.c.attributes={other:'@a.part'};
  assert.throws(()=>removeBlock(graph,{world:'system'},'a'),/параметр/);
});

test('appending from a selected step requires compatible contracts and a single source',()=>{
  const op=(operation:string,from:string,to:string)=>({contract:{operation,id:operation,task:null},
    input_port:{types:[from]},output_port:{types:[to]}});
  const operations={prepare:op('prepare','World','Intent'), schedule:op('schedule','Intent','Plan'),simulate:op('simulate','Plan','Run')};
  const pipeline:Pipeline={type:'PipelineDefinition',name:'test',steps:{a:{operation:'prepare'},b:{operation:'schedule',after:['a']}}};
  const add=(operation:string,selected?:string)=>appendOperation(pipeline,{}, {operation},{operations,selected}).pipeline.steps.step_1;
  assert.equal(add('prepare').obj,null);
  assert.equal(add('schedule','a').obj,'@a');
  assert.equal(add('simulate').obj,'@b');
  pipeline.steps.c={operation:'schedule',after:['a']};
  assert.equal(add('simulate').obj,null);
});

test('a six-step scenario fits a laptop in two rows, retaining manual placements',()=>{
  const keys=['prepare','schedule','check','simulate','synthesize','infer'];
  const steps=Object.fromEntries(keys.map((operation,i)=>[operation,{operation,obj:'@'+(keys[i-1]??'world')}]));
  const graph=projection({type:'PipelineDefinition',name:'test',steps},{world:'world'},{infer:{x:80,y:210}});
  const node=(key:string)=>graph.nodes.find(n=>n.id===key)!;
  assert.ok(Math.max(...graph.nodes.map(n=>n.position.x))<1050);
  assert.ok(node('simulate').position.y>node('check').position.y);
  assert.equal(node('simulate').data.reversePorts,true);
  assert.deepEqual(node('infer').position,{x:80,y:210});
});

test('Python order stays sequential when adding a different input or deleting the middle step',async()=>{
  const {removeBlock}=await import('../../../src/app/web/src/workflow/graph.ts');
  const graph:Pipeline={type:'PipelineDefinition',name:'test',steps:{
    end:{operation:'simulate',after:['middle'],obj:'@middle'},
    first:{operation:'prepare',after:[],obj:'@world'},
    middle:{operation:'schedule',after:['first'],obj:'@first'},
  }};
  const added=appendOperation(graph,{world:'demo'},{operation:'inspect'},{});
  assert.equal(added.pipeline.steps[added.id].obj,null);
  assert.deepEqual(added.pipeline.steps[added.id].after,['end']);
  const next=removeBlock(graph,{world:'demo'},'middle').pipeline;
  assert.equal(next.steps.end.obj,null);
  assert.deepEqual(next.steps.end.after,['first']);
});

test('screen comparison binds each result to its own job, saved revision and renamed model',async()=>{
  const {comparisonResults}=await import('../../../src/app/web/src/workflow/graph.ts');
  for(const name of ['original','copy']){
    const operations=['prepare','schedule','check','simulate','synthesize','infer'];
    const steps=Object.fromEntries(operations.map((operation,i)=>[name+i,{operation,obj:'@'+(i?name+(i-1):'scene')}]));
    const items={
      experiment:{type:'PipelineDefinition',name:'experiment',steps},
      [name]:{type:'DataProduct',name,data:{optimization:{variables:[{name:'right_y_m',targets:[{input_ref:name+'-model'}]}]}}},
    };
    const saved={revision:name,manifest:{pipeline:{obj:'experiment',bindings:{scene:name}}},
      result:{data:{steps:Object.fromEntries(Object.keys(steps).map(k=>[k,{status:'COMPLETE'}]))}}};
    const read=(revision:string)=>comparisonResults('job-'+name,saved,{revision,project:{items}});
    assert.equal(read('unrelated'),null);
    const outputs=read(name)!;
    assert.deepEqual(outputs.plan,{job_id:'job-'+name,revision:name,step:name+'2',variant:null});
    assert.equal(outputs.estimate.step,name+'5');
    saved.result.data.steps[name+'3'].status='FAILED';
    assert.equal(read(name),null);
  }
});
