const assert = require('node:assert/strict');
const test = require('node:test');
const { WorkspaceClient, connection } = require('../../../src/app/ide_extension/client.cjs');

const fixed = { origin: 'https://aps.example', project: 'aps_' + 'a'.repeat(32), workspace: 'b'.repeat(32), token: 'aps_example' };

test('only explicitly configured origins receive the credential and redirects are refused', async () => {
  for (const origin of ['https://user:secret@aps.example', 'http://outside.example', 'https://aps.example/path', 'file:///tmp/x'])
    assert.throws(() => connection({ ...fixed, origin }), /2034_UI_IDE_ORIGIN_INSECURE: .*HTTPS/);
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

test('job retry pins version and key, and HTTP errors retain the server status and reason', async () => {
  let observed;
  const client = new WorkspaceClient(fixed, async (url, options) => {
    observed = { url, options }; return { ok: false, status: 409, json: async () => ({ code: '1645_WORKSPACE_CONFLICT' }) };
  });
  await assert.rejects(client.run({ version: 7 }, { input: 'source' }, null, null, 'job-key'), error => error.status === 409 && error.receipt.code === '1645_WORKSPACE_CONFLICT');
  assert.equal(JSON.parse(observed.options.body).version, 7);
  assert.equal(observed.options.headers['Idempotency-Key'], 'job-key');
  const unavailable = new WorkspaceClient(fixed, async () => Response.json({}, { status: 503 }));
  await assert.rejects(unavailable.read(), { status: 503, message: /^2018_UI_IDE_HTTP_NO_DETAILS: Сервер APS отклонил запрос без пояснения \(HTTP 503\)\.$/ });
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
  assert.throws(() => connectionFromText(JSON.stringify({ ...fixed, origin: 'http://outside.example' })), /2034_UI_IDE_ORIGIN_INSECURE/);
  assert.throws(() => connectionFromText(JSON.stringify({ ...fixed, project: '' })), /2000_UI_IDE_CONNECTION_FIELDS/);
  for (const text of ['{"token":"aps_secret"', 'null', JSON.stringify({ ...fixed, origin: 'aps_secret' })]) {
    assert.throws(() => connectionFromText(text), error => !error.message.includes('aps_secret'));
  }
});

test('binary project files stream to the IDE, pin the chosen input and protect local and server edits', async t => {
  const { createHash } = require('node:crypto');
  const fs = require('node:fs/promises');
  const path = require('node:path');
  const { receiveInput, publishInput, analysisScript } = require('../../../src/app/ide_extension/project.cjs');
  const root = await fs.mkdtemp(path.join(require('node:os').tmpdir(), 'aps-inputs-'));
  t.after(() => fs.rm(root, { force: true, recursive: true }));
  const filename = 'сетка/экран.vtk', target = path.join(root, 'inputs', filename);
  const content = Buffer.alloc(800000, 0), replacement = Buffer.from([8, 0, 5]);
  const checksum = data => createHash('sha256').update(data).digest('hex');
  const row = { filename, reference: { size_bytes: content.length, sha256: checksum(content) } };
  let downloads = 0, corrupt = false, uploads = 0;
  const client = new WorkspaceClient(fixed, async (uri, options) => {
    const url = new URL(uri);
    assert.equal(options.headers.Authorization, 'Bearer ' + fixed.token);
    assert.equal(options.redirect, 'error');
    const base = '/api/v1/projects/' + fixed.project + '/inputs';
    if (url.pathname === base)
      return Response.json(url.searchParams.get('after') ? { inputs: [row] } : { inputs: [], next_after: 'another' });
    if (options.method === 'PUT') {
      uploads++;
      assert.equal(url.pathname, base + '/' + checksum(replacement));
      assert.equal(url.searchParams.get('filename'), filename);
      assert.equal(url.searchParams.get('replace_sha256'), checksum(content));
      assert.equal(url.searchParams.get('size_bytes'), String(replacement.length));
      assert.ok(!Buffer.isBuffer(options.body));
      assert.deepEqual(Buffer.from(await new Response(options.body).arrayBuffer()), replacement);
      return Response.json({ sha256: checksum(replacement), size_bytes: replacement.length },
        { headers: { 'X-APS-Input-Name': encodeURIComponent(filename) } });
    }
    assert.equal(url.pathname, base + '/' + checksum(content));
    downloads++;
    return new Response(corrupt ? replacement : content);
  });
  const clean = () => false, confirm = async () => true;
  await receiveInput(client, root, row, clean);
  assert.deepEqual(await fs.readFile(target), content);
  client.scriptInputs = async () => ({ runs: [] });
  const picks = ['study.py','Входной файл проекта','Ещё файлы',filename,'Запустить анализ'];
  const window = { showQuickPick: async choices => {
    assert.doesNotMatch(choices.map(c => c.label + c.description).join(), /[a-f0-9]{32}/);
    const label = picks.shift();
    return choices.find(c => c.label === label);
  } };
  const script = await analysisScript(window, client, { files: { 'study.py': {} } }, r => receiveInput(client, root, r, clean));
  assert.deepEqual(script.configuration.inputs[filename], { filename, sha256: checksum(content) });
  assert.equal(script.configuration.disk_bytes, 32 * 1024 ** 2 + 3 * content.length);
  const series = async sizes => {
    const inputs = sizes.map((mb, index) => ({ filename: index + '.eph', reference: { size_bytes: mb * 1024 ** 2 } }));
    picks.push('study.py', ...inputs.flatMap(item => ['Входной файл проекта', item.filename]), 'Запустить анализ');
    const selected = await analysisScript(window, { ...client, inputs: async () => ({ inputs }) },
      { files: { 'study.py': {} } }, async () => {});
    return selected.configuration.disk_bytes / 1024 ** 2;
  };
  picks.push('study.py','Расчёт','Координаты','Запустить анализ');
  let prompt;
  const binary = await analysisScript({ ...window, showInputBox: async args => { prompt = args.prompt; return 'table'; } },
    { scriptInputs: async (_, job) => job ? {outputs:[{title:'Координаты', description:'Файл', size_bytes:20*1024**2}]} :
      {runs:[{title:'Расчёт', job_id:'previous'}], project_input_bytes:108*1024**2} }, { files: { 'study.py': {} } });
  assert.match(prompt, /input_path/);
  assert.equal(binary.configuration.disk_bytes, 416 * 1024 ** 2);
  assert.equal(await series([]), 32);
  assert.equal(await series([108, 4]), 368);
  assert.equal(await series([108, 108]), 512);
  assert.equal(downloads, 1);
  await fs.writeFile(target, replacement);
  await assert.rejects(receiveInput(client, root, row, clean), /локальн/);
  assert.deepEqual(await fs.readFile(target), replacement);
  const send = (base, dirty = clean) => publishInput(client, root, 'inputs/' + filename, base, dirty, confirm);
  await assert.rejects(send('f'.repeat(64)), /измен/);
  await assert.rejects(send(checksum(content), () => true), /охран/);
  assert.equal(uploads, 0);
  assert.equal(await send(checksum(content)), checksum(replacement));
  assert.equal(uploads, 1);
  await fs.unlink(target);
  corrupt = true;
  await assert.rejects(receiveInput(client, root, row, clean), /байт|содержим/i);
  assert.deepEqual(await fs.readdir(path.dirname(target)), []);
  await fs.symlink(root, path.join(root, 'inputs', 'outside'));
  for (const unsafe of ['../test', '/etc/test', 'outside/link', '.git/config', 'a\\b', 'C:/file']) {
    await assert.rejects(receiveInput(client, root, { ...row, filename: unsafe }, clean));
    await assert.rejects(publishInput(client, root, 'inputs/' + unsafe, undefined, clean, confirm));
  }
  assert.equal(downloads, 2);
  const sameContent = new WorkspaceClient(fixed, async () => Response.json(
    { sha256: checksum(content), size_bytes: content.length },
    { headers: { 'X-APS-Input-Name': encodeURIComponent(filename) } }));
  await assert.rejects(sameContent.upload('new.vtk', checksum(content), content.length, content), /именем/);
  corrupt = false;
  await fs.writeFile(target, replacement);
  let edited = false;
  await assert.rejects(receiveInput(client, root, row, () => {
    const wasDirty = edited;
    edited = true;
    return wasDirty;
  }, checksum(replacement)), /охран/);
  assert.deepEqual(await fs.readFile(target), replacement);
  await receiveInput(client, root, row, clean, checksum(replacement));
  assert.deepEqual(await fs.readFile(target), content);
});
