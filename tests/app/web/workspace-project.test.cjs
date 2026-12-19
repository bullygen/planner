const assert = require('node:assert/strict');
const test = require('node:test');
const { mkdtempSync, mkdirSync, writeFileSync, readFileSync, rmSync } = require('node:fs');
const { tmpdir } = require('node:os');
const path = require('node:path');
const { createHash } = require('node:crypto');
const vm = require('node:vm');
const extensionPath = require.resolve('../../../src/app/ide_extension/extension.cjs');
const extensionRequire = require('node:module').createRequire(extensionPath);
const { workspaceFiles } = require('../../../src/app/ide_extension/project.cjs');

test('workspace selection includes graph, world, helpers and generators, with no escaping paths', () => {
  const state = { project_manifest:'main.py', project_primary:'src/main.py',
    project_files:['main.py','src/main.py','world.py','geometry.py','left.py','shared.py','right.py'] };
  assert.deepEqual(workspaceFiles(state), { primary:'src/main.py', files:state.project_files });
  for (const file of ['../outside.py', '/outside.py', 'src//other.py', 'src/.git/config.py', 'src\\other.py',
      'C:/outside.py', 'world.py', null]) {
    assert.throws(() => workspaceFiles({ ...state, project_files:[...state.project_files,file] }));
  }
  assert.throws(() => workspaceFiles({ ...state, project_files:['main.py'] }));
  assert.throws(() => workspaceFiles({ ...state, project_files:['src/main.py'] }));
});

test('a standalone workflow is separate from project modules', () => {
  assert.deepEqual(workspaceFiles({project_manifest:null,files:{'workflow.py':{}}}), {primary:'workflow.py',files:['workflow.py']});
  assert.deepEqual(workspaceFiles({project_manifest:null,files:{'main.py':{},'private.py':{}}}),
    {primary:'main.py',files:['main.py']});
});

for (const mode of ['as saved', 'after a lost bundle response', 'with a renamed graph', 'with a concurrent draft']) test('IDE publishes a whole project ' + mode, async () => {
  const lostResponse = mode === 'after a lost bundle response';
  const rewritten = mode === 'with a renamed graph' || mode === 'with a concurrent draft';
  const root = mkdtempSync(path.join(tmpdir(), 'aps-ide-project-'));
  try {
    mkdirSync(path.join(root, 'src'));
    const files = { 'main.py': 'from src.main import run_experiment\n', 'src/main.py': '# source\nresult = planner.inspect(item)\n',
      'world.py': 'def build_world():\n    raise RuntimeError("never execute")\n', 'private.py': '# excluded' };
    const documents = new Map();
    const uri = fsPath => ({ scheme: 'file', fsPath, toString: () => 'file://' + fsPath });
    for (const [name, text] of Object.entries(files)) {
      writeFileSync(path.join(root, name), text);
      const document = { uri: uri(path.join(root, name)), text, getText() { return this.text; }, isDirty: false,
        version: 1, positionAt(offset) { return offset; },
        async save() { writeFileSync(this.uri.fsPath, this.text); this.isDirty = false; return true; } };
      documents.set(name, document);
    }
    const commands = new Map(), storage = new Map(), calls = [], errors = [], shown = [];
    let hasManifest = true;
    const state = { version: 1, branch_id: 'work', base_revision: 'original', head_commit: 'initial', files: {}, project_manifest: 'main.py',
      project_primary:'src/main.py', project_files:['main.py','src/main.py','world.py'] };
    const canonical = '# accepted source\n' + files['src/main.py'];
    const accepted = { 'src/main.py': canonical, 'main.py': files['main.py'] + '\n' };
    const blob = text => createHash('sha1').update('blob ' + Buffer.byteLength(text) + '\0').update(text).digest('hex');
    class Client {
      constructor() { this.base = 'https://aps.example/workspace/one'; }
      async read() { return { ...state }; }
      async saveFiles(version, changes, key) {
        calls.push(['save', changes, key]);
        if (this.saved?.key === key) return this.saved.result;
        assert.equal(version, state.version);
        state.version++; state.head_commit = 'saved';
        state.files = Object.fromEntries(Object.entries(changes).map(([name, text]) => [name, { git_blob: blob(text) }]));
        const result = { version: state.version, code_commit: state.head_commit };
        this.saved = { key, result };
        if (lostResponse && calls.length === 1) throw new Error('connection lost after saved bundle');
        return result;
      }
      async validate() {
        return { entity: { name: 'program' }, bindings: { item: 'input' }, projection_hash: 'bundle',
          source_hash: createHash('sha256').update(state.head_commit === 'canonical' ? canonical : files['src/main.py']).digest('hex'), source_path: 'src/main.py',
          source_files: ['main.py', 'src/main.py', 'world.py'], code_commit: state.head_commit,
          source_map: { inspect: { path: 'src/main.py', start: [2, 0], end: [2, 30] } }, opaque_ranges: [] };
      }
      async apply(s, name, bindings) {
        assert.deepEqual(JSON.parse(JSON.stringify(bindings)), { item: 'input' });
        calls.push(['apply']); state.version++; state.applied_source_hash = 'bundle';
        state.applied_revision = state.base_revision = 'accepted';
        if (rewritten) {
          state.head_commit = 'canonical';
          for (const [name,text] of Object.entries(accepted)) state.files[name] = { git_blob: blob(text) };
          Object.assign(documents.get('main.py'), { isDirty: true, version: 2,
            text: mode === 'with a concurrent draft' ? '# private edit' : accepted['main.py'] });
          if (mode === 'with a concurrent draft')
            Object.assign(documents.get('src/main.py'), { text: '# later edit', isDirty: true, version: 2 });
        }
        return { workspace_version: state.version, revision: 'accepted' };
      }
      async revision(commit) {
        assert.equal(commit, 'canonical');
        return { commit, parent: 'saved', changes: Object.keys(accepted).map(path => ({ path, before: true, after: true })) };
      }
      async file(name, commit) {
        assert.ok(name in accepted && ['saved', 'canonical'].includes(commit));
        return { text: commit === 'saved' ? files[name] : accepted[name] };
      }
      async run(s, bindings, budget, environment, key) {
        calls.push(['run', s.version, bindings, budget, environment, key]);
        if (budget?.cpu_count === 100) throw Object.assign(new Error('budget rejected'), { status: 422 });
        if (lostResponse && calls.filter(call => call[0] === 'run').length === 1) throw new Error('lost job response');
        return { job_id: 'job' };
      }
    }
    const vscode = {
      Uri: { joinPath: (base, name) => uri(path.join(base.fsPath, name)) }, StatusBarAlignment: { Left: 1 },
      Position: class { constructor(line, character) { this.line = line; this.character = character; } },
      Range: class { constructor(start, end) { this.start = start; this.end = end; } },
      WorkspaceEdit: class { replace(uri, range, text) { this.file = uri.fsPath; this.text = text; } },
      Selection: class { constructor(start, end) { this.start = start; this.end = end; } },
      workspace: { workspaceFolders: [{ uri: uri(root) }], registerTextDocumentContentProvider: () => ({}),
        openTextDocument: async value => documents.get(path.relative(root, value.fsPath)),
        applyEdit: async edit => {
          Object.assign(documents.get(path.relative(root, edit.file)), { text: edit.text, isDirty: true, version: 2 }); return true;
        },
        fs: { stat: async value => {
          const name = path.relative(root, value.fsPath);
          if (documents.has(name) && (name !== 'main.py' || hasManifest)) return {};
          throw Object.assign(new Error('Missing file'), { code: 'FileNotFound' });
        },
          readFile: async () => Buffer.from('stale bindings.json must not override the program') } },
      window: { activeTextEditor: { document: documents.get('private.py') },
        createOutputChannel: () => ({ appendLine() {}, show() {} }), createStatusBarItem: () => ({ show() {} }),
        showErrorMessage: async text => { errors.push(text); }, showQuickPick: async choices => choices.find(choice=>choice.id==='inspect'),
        showTextDocument: async (document, options) => { shown.push([document.uri.fsPath, options]); } },
      commands: { registerCommand: (id, callback) => { commands.set(id, callback); return {}; } },
    };
    const context = { subscriptions: [], secrets: { get: async () => '{}' }, workspaceState: {
      get: key => storage.get(key), update: async (key, value) => { storage.set(key, value); },
    } };
    const module = { exports: {} };
    vm.runInNewContext(readFileSync(extensionPath, 'utf8'), {
      module, Buffer, require: name => name === 'vscode' ? vscode : name === './client.cjs' ? { WorkspaceClient: Client } : extensionRequire(name),
    });
    module.exports.activate(context);
    await commands.get('aps.apply')();
    if (lostResponse) {
      assert.equal(errors.pop(), 'connection lost after saved bundle');
      documents.get('main.py').text = 'def main(';
      documents.get('main.py').isDirty = true;
      await commands.get('aps.apply')();
      assert.match(errors.pop(), /Восстановлена предыдущая правка проекта/);
      assert.equal(documents.get('main.py').text, 'def main(');
      assert.deepEqual(calls[1], calls[0]);
      assert.equal(calls.filter(call => call[0] === 'apply').length, 0);
      documents.get('main.py').text = files['main.py'];
      await commands.get('aps.apply')();
    }
    if (mode === 'with a concurrent draft') {
      assert.match(errors.pop(), /локальные правки.*src\/main.py/);
      await commands.get('aps.runGraph')();
      assert.match(errors.pop(), /отличается от принятой/);
      assert.equal(documents.get('src/main.py').getText(), '# later edit');
      assert.equal(documents.get('main.py').getText(), '# private edit');
      assert.equal(readFileSync(path.join(root, 'main.py'), 'utf8'), files['main.py']);
      assert.equal(calls.filter(call => call[0] === 'run').length, 0);
      return;
    }
    assert.deepEqual(errors, []);
    if (rewritten) for (const [name,text] of Object.entries(accepted)) {
      assert.equal(documents.get(name).getText(), text);
      assert.equal(documents.get(name).isDirty, false);
      assert.equal(readFileSync(path.join(root, name), 'utf8'), text);
    }
    assert.deepEqual(Object.keys(calls[0][1]).sort(), ['main.py', 'src/main.py', 'world.py']);
    await commands.get('aps.selectNode')();
    assert.equal(shown[0][0], path.join(root, 'src/main.py'));
    const graphSettings = { budget: { cpu_count: 1, wall_time_s: 300 }, environment: { id: 'trainer', revision: 2 } };
    if (mode !== 'as saved') {
      documents.set('run.json', { getText: () => JSON.stringify({ budget: { wall_time_s: 20 },
        ...(lostResponse ? { graph: graphSettings } : {}) }) });
    }
    if (rewritten) {
      const settings = documents.get('run.json');
      const original = settings.getText;
      settings.getText = () => '{"graph":{"budget":{"cpu_count":100}}}';
      await commands.get('aps.runGraph')();
      assert.equal(errors.pop(), 'budget rejected');
      settings.getText = original;
    }
    await commands.get('aps.runGraph')();
    if (lostResponse) {
      assert.equal(errors.pop(), 'lost job response');
      documents.get('run.json').getText = () => '{"graph":{"budget":{"wall_time_s":2}}}';
      await commands.get('aps.runGraph')();
      const attempts = calls.filter(call => call[0] === 'run');
      assert.deepEqual(attempts[0], attempts[1]);
    }
    assert.deepEqual(errors, []);
    const submissions = calls.filter(call => call[0] === 'run');
    assert.equal(submissions.length, lostResponse || rewritten ? 2 : 1);
    if (rewritten) assert.notEqual(submissions[0][5], submissions[1][5]);
    assert.deepEqual(JSON.parse(JSON.stringify(submissions.at(-1).slice(3, 5))), lostResponse ?
      [graphSettings.budget, graphSettings.environment] : [null, null]);
    documents.get('world.py').text += '# unsaved\n';
    documents.get('world.py').isDirty = true;
    await commands.get('aps.runGraph')();
    assert.equal(calls.filter(call => call[0] === 'run').length, submissions.length);
    assert.match(errors[0], /world.py/);
    hasManifest = false;
    rmSync(path.join(root, 'main.py'));
    const saves = calls.filter(call => call[0] === 'save').length;
    await commands.get('aps.apply')();
    assert.match(errors[1], /main\.py/);
    assert.equal(calls.filter(call => call[0] === 'save').length, saves);
  } finally { rmSync(root, { recursive: true, force: true }); }
});

test('Python projects select only modules declared to the workspace', () => {
  const state = { project_manifest:'main.py', project_files:['main.py','world.py','telescope.py'] };
  assert.deepEqual(workspaceFiles(state), { primary:'main.py', files:state.project_files });
  assert.throws(() => workspaceFiles({ ...state, project_files:['main.py','../secret.py'] }));
  assert.deepEqual(workspaceFiles({ ...state, project_files:['main.py','data.json'] }).files, ['main.py','data.json']);
  assert.throws(() => workspaceFiles({ ...state, project_primary:'data.json', project_files:['main.py','data.json'] }));
});
