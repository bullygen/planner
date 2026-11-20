import assert from 'node:assert/strict';
import test from 'node:test';
import { addL2L3, attachModel, mountComponent, removeComponent, worldProjection } from '../../../src/app/web/src/world.ts';
import { newPipeline, projection } from '../../../src/app/web/src/graph.ts';
import type { World } from '../../../src/app/web/src/world.ts';

const world: World = { type: 'DataProduct', name: 'world', data: { system_id: 'own-world',
  components: [{ id: 'ship', title: 'Ship', kind: 'spacecraft', roles: ['carrier'] },
    { id: 'sensor', title: 'Sensor', kind: 'receiver', roles: ['instrument', 'receiver'] }],
  mounts: [], connections: [], model_bindings: [], observations: [] } };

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
  assert.equal(pipeline.steps.bind_models.attributes?.task, 'bind_experiment_system');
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
  assert.equal(graph.nodes.filter(node => node.data.kind === 'instrument_model').length, 2);
  assert.equal(graph.nodes.find(node => node.id === 'instrument-model:sensor')?.data.label, 'receiver-a');
  assert.equal(graph.nodes.find(node => node.id === 'instrument-model:sensor2')?.data.label, 'Модель измерения не задана');
  assert.equal(graph.edges.filter(edge => edge.className === 'world-edge-measurement').length, 2);
  assert.equal(JSON.stringify(value), before);
  assert.equal(worldProjection(value, newPipeline('graph'), {}, {}, {}).nodes.filter(node => node.data.kind === 'instrument_model').length, 0);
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
