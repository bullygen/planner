import assert from 'node:assert/strict';
import test from 'node:test';
import { connectObject, operationFor, portLabel } from '../../../src/app/web/src/workflow/typed-graph.ts';
import { newPipeline } from '../../../src/app/web/src/workflow/graph.ts';

test('the three training roles follow the link to the initial weights', async () => {
  const { trainingStepTitle } = await import('../../../src/app/web/src/workflow/typed-graph.ts');
  const steps = {
    other: { operation: 'train', attributes: { parameters: { updates:32 } } },
    first: { operation: 'train', parameters: { updates:16 } },
    last: { operation: 'train', attributes: { initial_model:'@first', parameters: { updates:16 } } },
  };
  assert.equal(trainingStepTitle(steps, 'other'), 'Обучение с нуля');
  assert.equal(trainingStepTitle(steps, 'first'), 'Исходная сеть');
  assert.equal(trainingStepTitle(steps, 'last'), 'Адаптация');
  assert.equal(trainingStepTitle({single: steps.first}, 'single'), 'Обучение');
});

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
  assert.equal(portLabel({ types: ['Measured'], unit: 's', frame: null }), 'Measured, s');
  const world = {types:['DataProduct'], formats:['experiment-system-1.0']};
  assert.equal(portLabel(world), 'Данные, физический мир');
  assert.equal(portLabel({types:['DataProduct'],formats:['vlbi-heldout-sessions-1.0']}), 'Данные, проверочные сеансы РСДБ');
  assert.deepEqual(world.formats,['experiment-system-1.0']);
  assert.equal(portLabel({types:['Measured'], formats:['antenna-log-2.1'], frame:'ICRF'}), 'Measured, antenna log, ICRF');
  assert.equal(portLabel(undefined), 'Тип не описан');
});
