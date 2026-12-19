import assert from 'node:assert/strict';
import test from 'node:test';
import { comparisonEnvironment, budgetErrors, environmentError, pendingSubmissions, persistSubmission, snapshotSubmission, submissionPrefix } from '../../../src/app/web/src/workflow/submission.ts';
import type { Budget, RunOptions } from '../../../src/app/web/src/workflow/submission.ts';

const budget: Budget = { wall_time_s: 30, cpu_time_s: 20, rss_bytes: 256 * 1024 ** 2, cpu_count: 1, simulator_calls: 0, cancel_grace_s: 1 };
class MemoryStorage {
  data = new Map<string, string>();
  get length() { return this.data.size; }
  key(index: number) { return [...this.data.keys()][index] ?? null; }
  getItem(key: string) { return this.data.get(key) ?? null; }
  setItem(key: string, value: string) { this.data.set(key, value); }
  removeItem(key: string) { this.data.delete(key); }
  clear() { this.data.clear(); }
}

test('run choices respect actual limits and never silently upgrade an environment revision', () => {
  assert.deepEqual(budgetErrors(budget, budget), []);
  for (const change of [{ cpu_count: 2 }, { wall_time_s: 0 }, { rss_bytes: 1.5 }, { simulator_calls: -1 }, { cpu_time_s: NaN }]) {
    assert.equal(budgetErrors({ ...budget, ...change }, budget).length, 1);
  }
  const options = { environments: [{ id: 'worker', revision: 3, manifest_digest: 'fixed', available: true }] } as RunOptions;
  assert.equal(environmentError({ id: 'worker', revision: 3, manifest_digest: 'fixed' }, options), null);
  assert.ok(environmentError({ id: 'worker', revision: 2, manifest_digest: 'fixed' }, options));
  assert.ok(environmentError({ id: 'worker', revision: 3, manifest_digest: 'other' }, options));
});

test('lost responses retain distinct immutable requests across tabs, actors and reloads', () => {
  const storage = new MemoryStorage();
  const prefix = submissionPrefix('alice', 'project', 'work');
  const bindings = { input: 'original' };
  const first = snapshotSubmission('first', { revision: 'revision1', name: 'graph1' }, bindings, budget,
    { id: 'worker', revision: 3, manifest_digest: 'fixed' });
  persistSubmission(storage, prefix, first);
  bindings.input = 'modified';
  const second = snapshotSubmission('second', { revision: 'revision2', name: 'graph2' }, bindings, { ...budget, wall_time_s: 15 }, null);
  persistSubmission(storage, prefix, second);
  const recovered = pendingSubmissions(storage, prefix);
  assert.equal(recovered.length, 2);
  const restored = recovered.find(item => item.key === 'first')!;
  assert.equal(restored.body.revision, 'revision1');
  assert.equal(restored.body.attributes.bindings.input, 'original');
  assert.equal(restored.body.attributes.compute_budget.wall_time_s, 30);
  assert.deepEqual(restored.body.environment, { id: 'worker', revision: 3 });
  persistSubmission(storage, prefix, restored);
  assert.throws(() => persistSubmission(storage, prefix, { ...restored, body: second.body }));
  assert.deepEqual(pendingSubmissions(storage, submissionPrefix('bob', 'project', 'work')), []);
  storage.removeItem(prefix + 'first');
  assert.equal(pendingSubmissions(storage, prefix)[0].key, 'second');
  storage.setItem(prefix + 'broken', '{');
  assert.equal(pendingSubmissions(storage, prefix).length, 1);
});

test('a trainer submission retains its route during recovery',()=>{
  const job=snapshotSubmission('training',{revision:'revision',name:'experiment'},{},budget,null,'trainer');
  assert.equal(job.body.operation,'run_training_pipeline');
  const storage=new MemoryStorage() as unknown as Storage;
  persistSubmission(storage,'local:',job);
  assert.equal(pendingSubmissions(storage,'local:')[0].body.operation,'run_training_pipeline');
});

import { keyForTitle } from '../../../src/app/web/src/projects/project-intent.ts';

test('LAN HTTP can submit and retry the same UUID without Secure Context APIs', () => {
  const storage = new MemoryStorage();
  Object.defineProperty(crypto, 'randomUUID', { configurable: true, value: undefined });
  try {
    const key = keyForTitle(storage, 'intent', 'Копия');
    assert.match(key, /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/);
    assert.equal(keyForTitle(storage, 'intent', 'Копия'), key);
    assert.notEqual(keyForTitle(storage, 'intent', 'Вторая'), key);
  } finally { Reflect.deleteProperty(crypto, 'randomUUID'); }
});

test('screen comparison supports the local script sandbox and respects pinned environments', () => {
  const pin={id:'worker', revision:3, manifest_digest:'fixed'};
  const options={current:{script_sandbox:true},environments:[]} as unknown as RunOptions;
  assert.equal(comparisonEnvironment(undefined,null),undefined);
  assert.equal(comparisonEnvironment(options,null),null);
  assert.equal(comparisonEnvironment(options,pin),undefined);
  options.current.script_sandbox=false;
  assert.equal(comparisonEnvironment(options,null),undefined);
  options.environments=[{...pin,available:true,container_image:true}] as RunOptions['environments'];
  assert.deepEqual(comparisonEnvironment(options,null),{id:'worker',revision:3});
  assert.equal(comparisonEnvironment(options,{...pin,revision:1}),undefined);
});
