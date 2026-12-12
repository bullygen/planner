import assert from 'node:assert/strict';
import test from 'node:test';
import { inputContract as fields, moduleContract, formInput } from '../../../src/app/web/src/forms/input-contracts.ts';

test('shared field helpers preserve declared defaults, roles and unknown values', () => {
  assert.deepEqual(fields.initial({ type: 'array', minItems: 2, items: [{ type: 'number' }, { const: 'm' }], additionalItems: false }), [null, 'm']);
  const root = { data: { components: [{ id: 'a', title: 'A', roles: ['instrument'] }, { id: 'b', roles: ['target'] }] } };
  const rule = { 'x-options-from': { path: ['data', 'components'], value: 'id', label: 'title', where: { field: 'roles', contains: 'instrument' } } };
  assert.deepEqual(fields.choices(root, rule), [{ value: 'a', label: 'A, a' }]);
  assert.deepEqual(root.data.components[1].roles, ['target']);
  assert.throws(() => fields.replace(root, ['__proto__', 'x'], 1));
});

test('JSON import into a selected InputForm retains its server-side validation contract', () => {
  const original = { type: 'DataProduct', name: 'user', provenance: { source: 'explicit-input' } };
  const result = formInput(original, 'input:experiment_system');
  assert.deepEqual(result.provenance, { source: 'explicit-input', input_form: 'experiment_system' });
  assert.deepEqual(original.provenance, { source: 'explicit-input' });
  assert.deepEqual(formInput(original, 'type:DataProduct'), original);
});

test('switching a declared variant retains shared input and removes explicitly forbidden fields', () => {
  const schema = { type: 'object', 'x-discriminator': 'kind', additionalProperties: false,
    properties: { kind: { type: 'string', enum: ['hard', 'soft'] }, name: { type: 'string' } },
    oneOf: [{ properties: { kind: { const: 'hard' }, weight: false } },
      { properties: { kind: { const: 'soft' }, weight: { type: 'number', default: 2 } }, required: ['weight'] }] };
  const source = { kind: 'hard', name: 'same-id' };
  const soft = fields.switchVariant(schema, source, 'kind', 'soft');
  assert.deepEqual(soft, { kind: 'soft', name: 'same-id', weight: 2 });
  assert.deepEqual(fields.switchVariant(schema, soft, 'kind', 'hard'), source);
  assert.deepEqual(source, { kind: 'hard', name: 'same-id' });
});

test('condition choices track additions and removals in both observations and transfers', () => {
  const data = {observations: [{id: 'observe'}], transfers: [{id: 'send'}]};
  const rule = {'x-options-from': {paths: [['data', 'observations'], ['data', 'transfers']], value: 'id'}};
  const options = () => fields.choices({data}, rule).map(item => item.value);
  assert.deepEqual(options(), ['observe', 'send']);
  data.observations.pop();
  assert.deepEqual(options(), ['send']);
  data.transfers.pop();
  assert.deepEqual(options(), []);
  data.observations.push({id: 'new'});
  assert.deepEqual(options(), ['new']);
});

test('module choices use declared scenario support and preserve independent physical inputs', () => {
  const root = {type: 'ExperimentIntent', name: 'own', scenario: {
    scenario: 'ground', profile: {scheduler: 'old', twin: 'antenna', observation: 'obs', science: 'science'},
    config: {physical: {measured: 42}},
  }};
  const original = structuredClone(root);
  const catalogue = { input_forms: {}, system_inputs: {}, engines: [
    { kind: 'scheduler', plugin_id: 'allowed', scenarios: ['ground'] },
    { kind: 'scheduler', plugin_id: 'foreign-domain', scenarios: ['space'] },
    { kind: 'training', plugin_id: 'external-ppo', scenarios: ['ground'] },
  ] };
  assert.deepEqual(moduleContract.choices(root, catalogue, 'scheduler').map(item => item.plugin_id), ['allowed']);
  const updated = moduleContract.select(root, catalogue, 'scheduler', 'allowed');
  assert.deepEqual(updated.scenario.config.physical, { measured: 42 });
  assert.equal(updated.scenario.profile.scheduler, 'allowed');
  assert.throws(() => moduleContract.select(root, catalogue, 'scheduler', ''));
  assert.throws(() => moduleContract.select(root, catalogue, 'scheduler', 'foreign-domain'));
  assert.deepEqual(moduleContract.choices({ type: 'ScienceEvaluation' }, catalogue, 'scheduler'), []);
  const training = moduleContract.select(root, catalogue, 'training', 'external-ppo');
  assert.equal(training.scenario.config.training_module, 'external-ppo');
  assert.deepEqual(training.scenario.profile, original.scenario.profile);
  assert.equal(moduleContract.select(training, catalogue, 'training', '').scenario.config.training_module, undefined);
  const off = moduleContract.select(root, catalogue, 'observation', '');
  assert.deepEqual(off.scenario.profile, {...original.scenario.profile, observation: '', science: ''});
  assert.deepEqual(root, original);
});

test('saved references offer only the requested object type and installed engine role', () => {
  const project = { items: { graph: { name: 'graph', type: 'PipelineDefinition' }, input: { name: 'input', type: 'ExperimentIntent' } } };
  assert.deepEqual(fields.projectEntities(project, ['PipelineDefinition']).map(row => row.value), ['graph']);
  assert.deepEqual(fields.engineChoices({ input_forms: {}, system_inputs: {}, engines: [
    { kind: 'science', plugin_id: 'analysis' }, { kind: 'twin', plugin_id: 'dynamics' },
  ] }, 'science').map(row => row.value), ['analysis']);
});

test('state choices derive fields and units from the declared bound object only', () => {
  const root = { data: { components: [{ id: 'station', title: 'Station' }], model_bindings: [{ component_id: 'station', input_ref: 'input', object_id: 'one' }],
    conditions: [{ component_id: 'station', state_source: 'attitude', expression: { field: 'angle' } }] } };
  const spec = { kind: 'field', owner_up: 2, component_field: 'component_id', source_field: 'state_source',
    bindings_path: ['data', 'model_bindings'], components_path: ['data', 'components'] };
  const descriptor = { objects: [{ id: 'one', title: 'One', roles: ['instrument'], stateful: true,
    state_sources: { attitude: { title: 'Orientation', fields: { angle: { title: 'Angle', unit: 'rad' } } } } }] };
  const result = fields.stateChoices(root, ['data', 'conditions', 0, 'expression', 'field'], { 'x-state-choice': spec },
    { items: { input: { type: 'DataProduct', name: 'input' } } }, () => ({ result: descriptor }));
  assert.deepEqual(result.options, [{ value: 'angle', label: 'Angle, rad', unit: 'rad' }]);
  assert.equal(root.data.conditions[0].expression.field, 'angle');
});
