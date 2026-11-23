import assert from 'node:assert/strict';
import test from 'node:test';
import { editParameters, graphWindow, projection, references } from '../../../src/app/web/src/graph.ts';
import type { Pipeline } from '../../../src/app/web/src/graph.ts';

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
