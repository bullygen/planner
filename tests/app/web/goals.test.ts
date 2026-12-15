import assert from 'node:assert/strict';
import test from 'node:test';
import { catalogueTarget, filterGoals, goalRows, hasGoalCollection, sourceRows } from '../../../src/app/web/src/world/goals.ts';
import { worldProjection } from '../../../src/app/web/src/world/world.ts';
import { newPipeline } from '../../../src/app/web/src/workflow/graph.ts';
import type { World } from '../../../src/app/web/src/world/world.ts';

test('large observing program remains one collection node; row projection does not change raw data', () => {
  const world: World = { type: 'DataProduct', name: 'world', format_id: 'experiment-system-1.0', data: {
    system_id: 'large', components: [], mounts: [], connections: [], observations: Array.from({ length: 10000 }, (_, i) => ({
      id: 'scan-' + i, target_id: 'source-' + i, instrument_ids: ['receiver'], duration_s: 20,
      window_s: [i * 60, i * 60 + 30], extension: { raw: i } })), transfers: [],
  } };
  const before = JSON.stringify(world), graph = worldProjection(world, newPipeline('workflow'), {}, {}, {});
  assert.equal(graph.nodes.filter(node => node.data.kind === 'goals').length, 1);
  assert.equal(graph.nodes.find(node => node.data.kind === 'goals')?.data.label, 'Список целей');
  assert.equal(graph.nodes.length, 2);
  const rows = goalRows(world);
  assert.equal(rows.length, 10000);
  assert.equal(filterGoals(rows, 'source-9999 receiver')[0].id, 'scan-9999');
  assert.deepEqual(rows[9999].value.extension, { raw: 9999 });
  assert.equal(JSON.stringify(world), before);
});

test('native Goals and non-observation actions retain explicit zero and unknown values', () => {
  const input = { type: 'ExperimentIntent', name: 'intent', goals: { type: 'Goals', items: {
    service: { type: 'ObservationGoal', name: 'service', kind: 'maintenance', duration_s: 0,
      resources: ['dish'], windows: [{ start_s: 10, end_s: 20 }], description: 'Проверить привод' },
    unknown: { type: 'ObservationGoal', name: 'unknown', kind: 'transfer', duration_s: null },
  } } };
  assert.ok(hasGoalCollection(input));
  const rows = goalRows(input);
  assert.equal(rows[0].duration, '0');
  assert.equal(rows[1].duration, '—');
  assert.equal(rows[0].window, '10 … 20');
  assert.equal(filterGoals(rows, 'привод', 'maintenance').length, 1);
  assert.equal(goalRows({ type: 'DataProduct', name: 'unrelated', data: { observations: ['not goals'] } }).length, 0);
});

test('selection follows the goal ID when a generated collection changes order', () => {
  const entity = { type: 'DataProduct', name: 'world', format_id: 'experiment-system-1.0', data: {
    observations: [{ id: 'a', duration_s: 20 }, { id: 'b', duration_s: 30 }],
  } };
  const selected = goalRows(entity)[0].key;
  entity.data.observations.reverse();
  const row = goalRows(entity).find(row => row.key === selected);
  assert.equal(row?.id, 'a');
  assert.equal(row?.index, 1);
  assert.equal(row?.value.duration_s, 20);
});

test('catalog targets stay in source tables and references, not individual graph nodes or model-only nodes', () => {
  const world: World = { type: 'DataProduct', name: 'world', format_id: 'experiment-system-1.0', data: {
    system_id: 'catalogue', components: Array.from({ length: 10000 }, (_, i) => ({
      id: 'source-' + i, title: 'Источник ' + i, kind: 'sky_source', roles: ['target'] })),
    mounts: [], connections: [], model_bindings: Array.from({ length: 10000 }, (_, i) => ({
      component_id: 'source-' + i, input_ref: 'catalogue', object_id: 'source:' + i })),
    observations: [{ id: 'a', target_id: 'source-7' }, { id: 'b', target_id: 'source-7' }], transfers: [],
  } };
  const before = JSON.stringify(world);
  const graph = worldProjection(world, newPipeline('workflow'), {}, {}, {});
  assert.equal(graph.nodes.length, 2);
  assert.equal(graph.edges.length, 1);
  assert.ok(!graph.nodes.some(node => node.id === 'component:source-7' || node.id === 'model:catalogue'));
  const sources = sourceRows(world);
  assert.equal(sources.length, 10000);
  assert.equal(sources.find(row => row.id === 'source-7')?.requests, 2);
  assert.equal(sources[7].bindings[0].object_id, 'source:7');
  assert.equal(JSON.stringify(world), before);
});

test('an observed spacecraft stays a physical carrier; missing source descriptions are explicit', () => {
  assert.equal(catalogueTarget({ roles: ['carrier', 'target'] }), false);
  const world: World = { type: 'DataProduct', name: 'world', format_id: 'experiment-system-1.0', data: {
    system_id: 'tracking', components: [{ id: 'ship', title: 'Observed spacecraft', kind: 'spacecraft', roles: ['carrier', 'target'] }],
    mounts: [], connections: [], observations: [], model_bindings: [],
  } };
  assert.ok(worldProjection(world, newPipeline('workflow'), {}, {}, {}).nodes.some(node => node.id === 'component:ship'));
  assert.equal(sourceRows(world)[0].id, 'ship');
  const entity = { type: 'Goals', name: 'goals', items: { a: { name: 'a', kind: 'science_scan', target_id: 'unavailable' } } };
  const rows = sourceRows(entity);
  assert.equal(rows[0].id, 'unavailable');
  assert.equal(rows[0].component, null);
  assert.equal(rows[0].requests, 1);
});

test('edits in the target list update the source in the world, not the filtered row number', async () => {
  const { editWorldRow } = await import('../../../src/app/web/src/world/goals.ts');
  const world:World={type:'DataProduct',format_id:'experiment-system-1.0',name:'test',data:{
    system_id:'test',mounts:[],connections:[],components:[
      {id:'dish',title:'Антенна',roles:['carrier'],kind:'antenna'},
      {id:'sky',title:'Цель',roles:['target'],kind:'sky_source'}
    ],observations:[{id:'obs',target_id:'sky',duration_s:12}]}};
  const source=sourceRows(world)[0];
  const draft=editWorldRow(world,'components',source.id,{...source.component,title:'Квазар'});
  assert.equal(world.data.components[1].title,'Цель');
  assert.equal(draft.data.components[0].title,'Антенна');
  assert.equal(sourceRows(draft)[0].title,'Квазар');
  const goal=goalRows(draft)[0];
  const updated=editWorldRow(draft,goal.section,goal.id,{...goal.value,duration_s:17});
  assert.equal(goalRows(updated)[0].duration,'17');
  assert.equal(sourceRows(updated)[0].requests,1);
});
