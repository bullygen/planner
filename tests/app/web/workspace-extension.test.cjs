const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const test = require('node:test');
const vm = require('node:vm');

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
  vm.runInNewContext(readFileSync('src/app/ide_extension/extension.cjs', 'utf8'), {
    module, require: name => name === './presentation.cjs' ? require('../../../src/app/ide_extension/presentation.cjs') : name === 'vscode' ? vscode : name === './client.cjs' ? { WorkspaceClient: Client }
      : name === './merge.cjs' ? require('../../../src/app/ide_extension/merge.cjs') : require(name),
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
