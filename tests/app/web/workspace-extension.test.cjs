const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const test = require('node:test');
const vm = require('node:vm');
const extensionPath = require.resolve('../../../src/app/ide_extension/extension.cjs');
const extensionRequire = require('node:module').createRequire(extensionPath);

test('lost save response retries the old file and key after the local editor changes', async () => {
  const commands = new Map(), storage = new Map(), calls = [], errors = [];
  let text = '# first text', activePath = '/project/workflow.py';
  const state = { version: 1, branch_id: 'work', base_revision: 'original' };
  class Client {
    constructor() { this.base = 'https://aps.example/workspace/one'; }
    async read() { return { ...state }; }
    async save(...args) {
      calls.push(args);
      if (calls.length === 1) throw new Error('connection lost after commit');
      return { version: 2, code_commit: 'accepted' };
    }
  }
  const document = { get uri() { return { scheme: 'file', fsPath: activePath }; }, getText: () => text, isDirty: true,
    save: async () => { throw new Error('must not save a different local draft'); } };
  const vscode = {
    StatusBarAlignment: { Left: 1 },
    workspace: { workspaceFolders: [{ uri: { fsPath: '/project', toString: () => 'file:///project' } }],
      registerTextDocumentContentProvider: () => ({}), asRelativePath: uri => uri.fsPath.slice('/project/'.length) },
    window: { activeTextEditor: { document }, createOutputChannel: () => ({ appendLine() {}, show() {} }),
      createStatusBarItem: () => ({ show() {} }), showErrorMessage: async value => { errors.push(value); } },
    commands: { registerCommand: (id, callback) => { commands.set(id, callback); return {}; } },
  };
  const context = { subscriptions: [], secrets: { get: async () => '{}' }, workspaceState: {
    get: key => storage.get(key), update: async (key, value) => { storage.set(key, value); },
  } };
  const module = { exports: {} };
  vm.runInNewContext(readFileSync(extensionPath, 'utf8'), {
    module, require: name => name === 'vscode' ? vscode : name === './client.cjs' ? { WorkspaceClient: Client } : extensionRequire(name),
  });
  module.exports.activate(context);
  await commands.get('aps.save')();
  text = '# second text'; activePath = '/project/other.py';
  await commands.get('aps.save')();
  assert.equal(calls.length, 2);
  assert.deepEqual(calls[1], calls[0]);
  assert.equal(calls[1][1], 'workflow.py'); assert.equal(calls[1][2], '# first text');
  assert.ok(errors[1].includes('Восстановлена предыдущая правка'));
  assert.equal(storage.get('aps.pendingEdit:https://aps.example/workspace/one'), undefined);
  assert.ok(!storage.has('aps.pendingEdit'));
});

test('analysis selects published results by name and retries the same job without a manifest', async () => {
  const { WorkspaceClient } = extensionRequire('./client.cjs');
  const { gitBlob } = extensionRequire('./live-preview.cjs');
  const commands = new Map(), storage = new Map(), errors = [], sent = [], labels = [], shown = [];
  const files = { 'main.py': '# experiment', 'compare.py': '# analysis', 'draft.py': '# private', ['a'.repeat(32) + '.py']: '# private' };
  const state = { version: 3, branch_id: 'work', base_revision: 'base', current_project_revision: 'head',
    files: Object.fromEntries(Object.entries(files).map(([name, text]) => [name, { git_blob: gitBlob(text) }])) };
  const first = { job_id: 'a'.repeat(32), revision: 'c'.repeat(64), title: 'Успокоение 5 с', created_at: '2026-01-02T03:04:05Z' };
  const second = { job_id: 'b'.repeat(32), revision: 'd'.repeat(64), title: 'Успокоение 8 с', created_at: '2026-01-02T03:05:05Z' };
  const manifest = { entrypoint: 'main.py', files: ['main.py'] };
  const options = { budget: { cpu_count: 1 }, environment: { id: 'local', revision: 1 } };
  let loseApply = true, loseRun = true, dirty = false, runtime = true;
  class Client extends WorkspaceClient {
    constructor() {
      super({ origin: 'https://aps.localhost', token: 'aps_private', project: 'aps_' + 'e'.repeat(32), workspace: 'f'.repeat(32) });
    }
    async read() { return { ...state }; }
    async save() { return { version: ++state.version, code_commit: 'saved' }; }
    async generator(name, base_revision) { return { version: state.version, base_revision, configuration: manifest }; }
    async job(id, result) {
      return result ? { manifest: { job_id: id }, analysis_report: { 'Прирост, с': 2.5 } } : { status: 'COMPLETE' };
    }
    async request(path, body, key) {
      const url = new URL(this.base + path);
      if (url.pathname.endsWith('/script-inputs')) {
        const job = url.searchParams.get('job_id');
        if (job === first.job_id) return { outputs: [{ title: 'Исполнение', description: 'L3', step: 'execute', variant: null }] };
        if (job === second.job_id) return { outputs: [{ title: 'Вариант 2', description: 'Шум 120 мЯн', step: 'optimize', variant: '/front/1' }] };
        return url.searchParams.get('offset') === '20' ? { runs: [second] } : { runs: [first], next_offset: 20 };
      }
      sent.push({ path, body, key });
      if (path === '/scripts') {
        if (loseApply) { loseApply = false; throw new Error('lost apply'); }
        return { workspace_version: ++state.version, revision: 'applied', definition_name: body.name,
          script_request: 'pinned', code_files: { [body.configuration.entrypoint]: 'saved' } };
      }
      if (!runtime) throw Object.assign(new Error('image'), { status: 422, receipt: { code: 'LAUNCH_ENVIRONMENT_REQUIRED' } });
      if (loseRun) { loseRun = false; throw new Error('lost run'); }
      return { job_id: 'accepted' };
    }
  }
  const uri = name => ({ scheme: 'file', fsPath: '/project/' + name });
  const doc = name => ({ uri: uri(name), getText: () => files[name], isDirty: dirty && name === 'compare.py' });
  const picks = ['compare.py', undefined], names = ['короткое', 'длинное'];
  const vscode = {
    Uri: { joinPath: (_, name) => uri(name) }, StatusBarAlignment: { Left: 1 },
    workspace: { workspaceFolders: [{ uri: { fsPath: '/project' } }], asRelativePath: uri => uri.fsPath.slice(9),
      registerTextDocumentContentProvider: () => ({}), fs: { stat: async () => {
        if (!files['run.json']) throw Object.assign(new Error('missing'), { code: 'FileNotFound' });
      } },
      openTextDocument: async uri => uri.content !== undefined ? uri : doc(uri.fsPath.slice(9)) },
    window: { activeTextEditor: { document: doc('main.py') }, showTextDocument: async doc => shown.push(doc.content), createOutputChannel: () => ({ appendLine() {}, show() {} }),
      createStatusBarItem: () => ({ show() {} }), showErrorMessage: async message => errors.push(message),
      showQuickPick: async choices => {
        labels.push(...choices.map(c => [c.label, c.description, c.detail].join(' ')));
        const expected = picks.shift();
        return choices.find(c => c.label === expected);
      },
      showInputBox: async ({ validateInput }) => {
        if (!validateInput) return 'manual';
        if (names.length === 1) assert.ok(validateInput('короткое'));
        assert.ok(validateInput('../outside'));
        const value = names.shift();
        assert.ok(!validateInput(value));
        return value;
      } },
    commands: { registerCommand: (id, command) => { commands.set(id, command); return {}; } },
  };
  const module = { exports: {} };
  vm.runInNewContext(readFileSync(extensionPath, 'utf8'), { module, Buffer,
    require: name => name === 'vscode' ? vscode : name === './client.cjs' ? { WorkspaceClient: Client } :
      name === 'node:fs/promises' ? { realpath: async s => s } : extensionRequire(name) });
  module.exports.activate({ subscriptions: [], secrets: { get: async () => '{}' },
    workspaceState: { get: key => storage.get(key), update: async (key, value) => storage.set(key, value) } });
  const analyze = commands.get('aps.runAnalysis');
  assert.equal(typeof analyze, 'function');
  await analyze();
  assert.deepEqual(errors, []);
  assert.equal(sent.length, 0);
  files['run.json'] = JSON.stringify(options);
  picks.push('compare.py', first.title, 'Исполнение', 'Другие расчёты', second.title, 'Вариант 2', 'Запустить анализ');
  await analyze();
  assert.equal(errors.pop(), 'lost apply', JSON.stringify(labels));
  await analyze();
  assert.equal(errors.pop(), 'lost run');
  dirty = true;
  await analyze();
  assert.deepEqual(errors, []);
  assert.equal(sent.length, 4);
  assert.deepEqual(sent[0], sent[1]);
  assert.deepEqual(sent[2], sent[3]);
  const config = JSON.parse(JSON.stringify(sent[0].body.configuration));
  assert.deepEqual(config.files, ['compare.py']);
  assert.equal(config.entrypoint, 'compare.py');
  assert.deepEqual(config.results, {
    короткое: { job_id: first.job_id, revision: first.revision, step: 'execute', variant: null },
    длинное: { job_id: second.job_id, revision: second.revision, step: 'optimize', variant: '/front/1' },
  });
  assert.equal(config.outputs.report.path, 'report.json');
  assert.equal(config.outputs.report.json_schema, true);
  assert.equal(sent[2].body.script_request, 'pinned');
  assert.deepEqual({ ...sent[2].body.environment }, options.environment);
  assert.match(labels.join(), /120 мЯн/);
  assert.doesNotMatch(labels.join(), /[a-f]{16}|\/front\/|revision|job_id/);
  await commands.get('aps.result')();
  assert.deepEqual(JSON.parse(shown.pop()), { 'Прирост, с': 2.5 });
  await commands.get('aps.runScript')();
  assert.match(errors.pop(), /compare.py/);
  assert.equal(sent.length, 4);
  dirty = false;
  files['script.json'] = JSON.stringify(manifest);
  await commands.get('aps.applyScript')();
  await commands.get('aps.runScript')();
  assert.deepEqual(errors, []);
  assert.deepEqual(sent.slice(-2).map(row => row.path), ['/scripts', '/scripts/jobs']);
  assert.deepEqual(JSON.parse(JSON.stringify(sent[4].body.configuration)), manifest);
  delete files['run.json'];
  picks.push('compare.py', 'Запустить анализ');
  await analyze();
  assert.deepEqual(errors, []);
  assert.equal(sent.at(-1).body.environment, null);
  assert.equal(sent.at(-1).body.budget, null);
  runtime = false;
  await commands.get('aps.runScript')();
  assert.match(errors.pop(), /run.json/);
  runtime = true;
  files['run.json'] = JSON.stringify(options);
  await commands.get('aps.runScript')();
  assert.deepEqual({ ...sent.at(-1).body.environment }, options.environment);
  delete files['script.json'];
  await commands.get('aps.applyGenerator')();
  await commands.get('aps.runScript')();
  assert.deepEqual(errors, []);
  assert.equal(sent.at(-2).body.base_revision, 'head');
  assert.deepEqual(sent.slice(-2).map(row => row.path), ['/scripts', '/scripts/jobs']);
});
