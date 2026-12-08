const assert = require('node:assert/strict');
const test = require('node:test');
const { WorkspaceClient, connection } = require('../../../src/app/ide_extension/client.cjs');

const fixed = { origin: 'https://aps.example', project: 'aps_' + 'a'.repeat(32), workspace: 'b'.repeat(32), token: 'aps_example' };

test('only explicitly configured origins receive the credential and redirects are refused', async () => {
  for (const origin of ['https://user:secret@aps.example', 'http://outside.example', 'https://aps.example/path', 'file:///tmp/x'])
    assert.throws(() => connection({ ...fixed, origin }));
  assert.equal(connection({ ...fixed, origin: 'http://localhost:1234' }).origin, 'http://localhost:1234');
  assert.equal(connection({ ...fixed, origin: 'http://aps.localhost:8080' }).origin, 'http://aps.localhost:8080');
  const requests = [];
  const client = new WorkspaceClient(fixed, async (url, options) => { requests.push({ url, options }); return { ok: true, json: async () => ({ status: 'saved' }) }; });
  await client.save(3, 'workflow.py', '# exact text\n', 'one-key');
  await client.save(3, 'workflow.py', '# exact text\n', 'one-key');
  assert.equal(requests[0].options.body, requests[1].options.body);
  assert.equal(requests[0].options.headers['Idempotency-Key'], 'one-key');
  assert.equal(requests[0].options.redirect, 'error');
  assert.ok(requests[0].url.startsWith(fixed.origin + '/api/v1/projects/' + fixed.project));
  assert.ok(!requests[0].url.includes(fixed.token));
});

test('job retry transmits the pinned version and original key', async () => {
  let observed;
  const client = new WorkspaceClient(fixed, async (url, options) => {
    observed = { url, options }; return { ok: false, status: 409, json: async () => ({ code: '1645_WORKSPACE_CONFLICT' }) };
  });
  await assert.rejects(client.run({ version: 7 }, { input: 'source' }, null, null, 'job-key'), error => error.status === 409 && error.receipt.code === '1645_WORKSPACE_CONFLICT');
  assert.equal(JSON.parse(observed.options.body).version, 7);
  assert.equal(observed.options.headers['Idempotency-Key'], 'job-key');
});

test('whole-program commands use their own accepted receipt and pinned environment', async () => {
  const observed = [];
  const client = new WorkspaceClient(fixed, async (url, options) => {
    observed.push({ url, body: JSON.parse(options.body), key: options.headers['Idempotency-Key'] });
    return { ok: true, json: async () => ({}) };
  });
  const configuration = { files: ['main.py'], entrypoint: 'main.py' };
  await client.applyScript({ version: 2, base_revision: 'before' }, 'program', configuration, 'apply-key');
  await client.runScript(3, 'accepted-request', { wall_time_s: 15 }, { id: 'image', revision: 1 }, 'run-key');
  assert.ok(observed[0].url.endsWith('/scripts'));
  assert.deepEqual(observed[0].body.configuration, configuration);
  assert.equal(observed[1].body.script_request, 'accepted-request');
  assert.deepEqual(observed[1].body.environment, { id: 'image', revision: 1 });
  assert.equal(observed[1].key, 'run-key');
});

test('one copied connection uses the same validated origin and hides invalid input', () => {
  const { connectionFromText } = require('../../../src/app/ide_extension/client.cjs');
  assert.deepEqual(connectionFromText(JSON.stringify(fixed)), fixed);
  for (const text of ['{"token":"aps_secret"', 'null', JSON.stringify({ ...fixed, origin: 'aps_secret' })]) {
    assert.throws(() => connectionFromText(text), error => !error.message.includes('aps_secret'));
  }
});
