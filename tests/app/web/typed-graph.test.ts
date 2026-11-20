import assert from 'node:assert/strict';
import test from 'node:test';
import { connectObject, operationFor, portLabel } from '../../../src/app/web/src/typed-graph.ts';
import { newPipeline } from '../../../src/app/web/src/graph.ts';

test('typed links change only the canonical MSB object reference and retain IDs and order', () => {
  const pipeline = { ...newPipeline('work'), steps: { read: { operation: 'inspect', obj: '@old', after: ['prior'], attributes: { get: 'data' } } } };
  const connected = connectObject(pipeline, 'new_input', 'read');
  assert.equal(connected.steps.read.obj, '@new_input');
  assert.deepEqual(connected.steps.read.after, ['prior']);
  assert.deepEqual(connected.steps.read.attributes, { get: 'data' });
  assert.equal(pipeline.steps.read.obj, '@old');
  assert.throws(() => connectObject(pipeline, 'read', 'read'));
  assert.equal(operationFor(pipeline.steps.read, { inspect: { contract: { id: 'inspect', operation: 'inspect', task: null },
    input_port: { types: ['object'] }, output_port: { types: ['object'] } } })?.contract.id, 'inspect');
  assert.equal(portLabel({ types: ['Measured'], unit: 's', frame: null }), 'Measured · s');
  assert.equal(portLabel(undefined), 'Тип не описан');
});
