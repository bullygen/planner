const assert = require('node:assert/strict');
const test = require('node:test');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const { createHash } = require('node:crypto');

test('preparation review preserves local drafts and adoption retries the original receipt', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'aps-preparation-ide-'));
  try {
    const text = '# own generator\n'; fs.writeFileSync(path.join(root, 'prepare.py'), text);
    const uri = name => ({ scheme: 'file', fsPath: name, toString: () => 'file://' + name });
    const document = { uri: uri(path.join(root, 'prepare.py')), text, isDirty: false, getText() { return this.text; } };
    const commands = new Map(), retained = new Map(), calls = [], errors = [], reviews = [];
    const blob = createHash('sha1').update('blob ' + Buffer.byteLength(text) + '\0').update(text).digest('hex');
    let state = { version: 5, branch_id: 'work', current_project_revision: 'accepted-script', files: { 'prepare.py': { git_blob: blob } } };
    let accepted;
    class Client {
      constructor() { this.base = 'https://aps.example/workspace/one'; }
      async read() { return { ...state }; }
      async jobs() { return {jobs:[{id:'a'.repeat(32),status:'COMPLETE'}]}; }
      async job() { return { result: { data: { outputs: ['project'] }, artifacts: { project: { media_type: 'application/json' } } } }; }
      async preparationPreview(...args) { calls.push(['preview', ...args]); return { status: 'ready', request_id: 'a'.repeat(32), version: 5, entities: [], producer: {revision:'a'.repeat(32),frequency_hz:1.42e9} }; }
      async preparation() { return { files: { 'prepare.py': {} }, entities: [] }; }
      async adoptPreparation(...args) {
        calls.push(['adopt', ...args]);
        if (!accepted) { accepted = { objects: ['world', 'program'], revision: 'adopted', workspace_version: 6 }; state.version = 6; throw new Error('lost accepted response'); }
        return accepted;
      }
    }
    const vscode = { StatusBarAlignment: { Left: 1 }, Uri: { joinPath: (base, ...parts) => uri(path.join(base.fsPath, ...parts)) },
      workspace: { workspaceFolders: [{ uri: uri(root) }], registerTextDocumentContentProvider: () => ({}),
        openTextDocument: async value => value.content !== undefined ? value : document },
      commands: { registerCommand: (name, fn) => { commands.set(name, fn); return {}; } },
      window: { createOutputChannel: () => ({ appendLine() {}, show() {} }), createStatusBarItem: () => ({ show() {} }),
        showInputBox: async () => 'job', showErrorMessage: async value => { errors.push(value); },
        showQuickPick: async choices => choices[0], showTextDocument: async value => { reviews.push(value); } },
    };
    const context = { subscriptions: [], secrets: { get: async () => '{}' }, workspaceState: {
      get: key => retained.get(key), update: async (key, value) => { retained.set(key, value); },
    } };
    const module = { exports: {} };
    vm.runInNewContext(fs.readFileSync('src/app/ide_extension/extension.cjs', 'utf8'), { module, Buffer,
      require: name => name === './presentation.cjs' ? require('../../../src/app/ide_extension/presentation.cjs') : name === 'vscode' ? vscode : name === './client.cjs' ? { WorkspaceClient: Client }
        : name === './merge.cjs' ? require('../../../src/app/ide_extension/merge.cjs') : require(name),
    });
    module.exports.activate(context);
    await commands.get('aps.previewPreparation')();
    assert.equal(reviews.length, 1,errors.join(" ")); assert.equal(errors.length, 0);
    assert.doesNotMatch(reviews[0].content,/revision|a{32}/);
    assert.match(reviews[0].content,/1420000000/);
    document.isDirty = true;
    await commands.get('aps.adoptPreparation')();
    assert.match(errors.pop(), /prepare.py/); assert.equal(calls.filter(c => c[0] === 'adopt').length, 0);
    document.isDirty = false;
    await commands.get('aps.adoptPreparation')();
    assert.equal(errors.pop(), 'lost accepted response');
    document.text = '# newer draft\n'; document.isDirty = true;
    await commands.get('aps.adoptPreparation')();
    const submissions = calls.filter(c => c[0] === 'adopt');
    assert.deepEqual(submissions[0], submissions[1]);
    assert.equal(document.text, '# newer draft\n'); assert.equal(document.isDirty, true);
    assert.equal(retained.get('aps.pendingPreparationApply:https://aps.example/workspace/one'), undefined);
  } finally { fs.rmSync(root, { recursive: true, force: true }); }
});
