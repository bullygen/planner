import assert from 'node:assert/strict';
import test from 'node:test';
import { execution, fields, mergeSettings } from '../../../src/app/web/src/workspace/generator-draft.ts';
const base = { seed: 42, argv: ['run'], environment: { APS_USER_X: 'a' }, inputs: {}, runtime_digest: 'old' };

test('read a new Git revision while a different field has a local draft', () => {
  const head = { ...base, argv: ['new'], runtime_digest: 'new' };
  const draft = { ...fields(base), seed: '43' };
  const merged = mergeSettings(head, draft, base, base.runtime_digest);
  assert.deepEqual(merged.conflicts, []);
  assert.deepEqual(execution(merged.values, merged.values.runtime_digest), { ...head, seed: 43 });
});

test('overlapping edits preserve incomplete local JSON, independently changed seed and environment pin', () => {
  const head = { ...base, seed: 44, argv: ['theirs'], runtime_digest: 'new' };
  const edited = { ...fields(base), argv: '[', seed: '43' };
  const merged = mergeSettings(head, edited, base, 'mine');
  assert.deepEqual(merged.conflicts, ['argv', 'seed', 'runtime_digest']);
  assert.equal(merged.values.argv, '[');
  assert.equal(merged.values.seed, '43');
  assert.throws(() => execution(merged.values, 'mine'));
});

test('equivalent JSON across revisions and convergence do not create a conflict', () => {
  const same = { ...base, seed: 43, inputs: { a: 1, b: 2 } };
  const merged = mergeSettings(same, { ...fields(base), seed: '43', inputs: '{"b":2, "a":1}' }, base, 'old');
  assert.equal(merged.dirty, false);
  assert.deepEqual(merged.conflicts, []);
});

test('saved drafts without a base require a choice for differing fields', () => {
  assert.deepEqual(mergeSettings(base, { ...fields(base), seed: '44' }, undefined, 'old').conflicts, ['seed']);
  assert.equal(mergeSettings(base).dirty, false);
});
