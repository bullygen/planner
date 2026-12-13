import assert from 'node:assert/strict';
import test from 'node:test';
import { appendOperation, editParameters, graphWindow, projection, references } from '../../../src/app/web/src/workflow/graph.ts';
import type { Pipeline } from '../../../src/app/web/src/workflow/graph.ts';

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

test('training overview keeps dependencies and edit targets after renaming and sorting steps', async () => {
  const { trainingOverview } = await import('../../../src/app/web/src/workflow/graph.ts');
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
    const view = trainingOverview(pipeline, bindings, graph);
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
    const broken = () => trainingOverview(pipeline, bindings, projection(pipeline, bindings, {}));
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

test('training stages never merge independent datasets, branches or interleaved steps', async () => {
  const { trainingOverview } = await import('../../../src/app/web/src/workflow/graph.ts');
  const bindings = { sky: 'world', day: 'a', night: 'b' };
  const pipeline: Pipeline = { type: 'PipelineDefinition', name: 'study', steps: {} };
  const overview = () => trainingOverview(pipeline, bindings, projection(pipeline, bindings, {}));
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
