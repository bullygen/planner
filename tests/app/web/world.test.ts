import assert from 'node:assert/strict';
import test from 'node:test';
import { addL2L3, attachModel, mountComponent, removeComponent, worldProjection } from '../../../src/app/web/src/world.ts';
import { newPipeline } from '../../../src/app/web/src/graph.ts';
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
