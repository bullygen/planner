import assert from 'node:assert/strict';
import test from 'node:test';
import { fieldMeaning, projectBlocks, projectObjects, selectedEngines } from '../../../src/app/web/src/projects/project-context.ts';
import type { ContextCatalogue } from '../../../src/app/web/src/projects/project-context.ts';
import type { Branch } from '../../../src/app/web/src/api.ts';

const catalogue = { types: {
  PipelineDefinition: { lineage: ['PipelineDefinition'], description: '', field_descriptions: {},
    presentation_schema: { properties: { steps: { type: 'object' } } } },
  ModelSnapshot: { lineage: ['ModelSnapshot'], description: '', field_descriptions: {},
    presentation_schema: { properties: { profile: { $ref: '#/$defs/EngineProfile' } } } },
  EngineProfile: { lineage: ['EngineProfile'], description: '', field_descriptions: { scheduler: 'Выбранный планировщик' }, presentation_schema: { properties: {} } },
  DataProduct: { lineage: ['DataProduct'], description: '', field_descriptions: {}, presentation_schema: { properties: { data: { type: 'object' } } } },
}, engines: [{ kind: 'scheduler', plugin_id: 'gds', plugin_version: 'test', capabilities: {} }],
operations: { schedule: { level: null, contract: { operation: 'schedule', task: null, role: 'L2' } } },
field_help: { entries: [{ owner: 'DataProduct', path: ['data', 'samples', '*', 'time'], domains: [], formats: ['time-series'],
  layer: 'L3', guide: 'physics/TIME.md', description: 'Время измерения', unit: 's' }] } } as ContextCatalogue;

test('context lists real typed objects, never invents objects from arbitrary payload dictionaries', () => {
  const branch = { project: { items: {
    flow: { type: 'PipelineDefinition', name: 'flow',
      steps: { plan: { operation: 'schedule', obj: '@input' } } },
    model: { type: 'ModelSnapshot', name: 'model', profile: { type: 'EngineProfile', name: 'chosen', scheduler: 'gds' } },
    data: { type: 'DataProduct', name: 'data', format_id: 'time-series', data: { fake: { type: 'EngineProfile', name: 'not-an-entity', scheduler: 'fake' } } },
  } } } as unknown as Branch;
  const context = projectObjects(branch, catalogue);
  assert.deepEqual(context.objects.map(row => row.name), ['flow', 'model', 'chosen', 'data']);
  const engines = selectedEngines(context.objects, catalogue);
  assert.equal(engines.length, 1); assert.equal(engines[0].id, 'gds');
  assert.equal(engines[0].scope, 'configuration');
  assert.equal(projectBlocks(context.objects, catalogue)[0].level, 'L2');
  const meaning = fieldMeaning(context.objects[3], ['data', 'samples', '0', 'time'], catalogue);
  assert.equal(meaning.description, 'Время измерения'); assert.deepEqual(meaning.units, ['s']);
  assert.deepEqual(fieldMeaning({ ...context.objects[3], value: { ...context.objects[3].value, format_id: 'other' } }, ['data', 'samples', '0', 'time'], catalogue).units, []);
});

test('external L5 selections remain explicit configuration, not observed calls', () => {
  const records = [
    { path: '/items/intent/snapshot', name: 'snapshot', type: 'ModelSnapshot', value: { config: { training_module: 'external-l5' } }, ancestors: [] },
    { path: '/items/training-flow', name: 'training-flow', type: 'PipelineDefinition', value: { steps: {
      train: { operation: 'train', attributes: { module: 'override-l5' } },
      dynamic: { operation: 'train', attributes: { module: '@module_result' } },
    } }, ancestors: [] },
  ];
  const rows = selectedEngines(records, catalogue);
  assert.deepEqual(rows.map(row => [row.kind, row.id, row.scope]), [
    ['training', 'external-l5', 'configuration'], ['training', 'override-l5', 'operation-parameter'],
  ]);
  assert.ok(rows.every(row => row.specification === undefined));
});
