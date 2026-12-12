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
