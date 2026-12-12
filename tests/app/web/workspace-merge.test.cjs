const assert = require('node:assert/strict');
const test = require('node:test');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { createMergeWorkflow } = require('../../../src/app/ide_extension/merge.cjs');

async function fixture(options = {}) {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'aps-merge-editor-'));
  const folder = path.join(root, 'project'); await fs.mkdir(folder);
  const documents = new Map(), values = new Map(), calls = [], editorCalls = [], logs = [];
  const old = '# local user code\n', merged = '# graph and local user code\n';
  await fs.writeFile(path.join(folder, 'main.py'), old);
  function uri(file) { return { scheme: 'file', fsPath: file, toString: () => 'file://' + file }; }
  async function document(value) {
    if (!documents.has(value.fsPath)) documents.set(value.fsPath, { uri: value, text: await fs.readFile(value.fsPath, 'utf8'),
      version: 1, isDirty: false, getText() { return this.text; }, positionAt(offset) { return offset; },
      async save() { await fs.writeFile(this.uri.fsPath, this.text); this.isDirty = false; return true; } });
    return documents.get(value.fsPath);
  }
  class Edit {
    constructor() { this.rows = []; }
    replace(uri, range, text) { this.rows.push({ uri, text }); }
    insert(uri, position, text) { this.rows.push({ uri, text }); }
    createFile() {}
    deleteFile(uri) { this.rows.push({ uri, text: null }); }
  }
  const vscode = { Uri: { joinPath: (base, ...names) => uri(path.join(base.fsPath, ...names)), parse: value => uri(value.slice(7)) },
    Position: class {}, Range: class {}, WorkspaceEdit: Edit,
    workspace: { workspaceFolders: [{ uri: uri(folder) }], openTextDocument: document,
      fs: { createDirectory: target => fs.mkdir(target.fsPath, { recursive: true }), writeFile: (target, bytes) => fs.writeFile(target.fsPath, bytes) },
      async applyEdit(edit) {
        editorCalls.push(edit);
        for (const row of edit.rows) { const target = await document(row.uri); target.text = row.text; target.isDirty = true; target.version++; }
        return true;
      } },
    window: { showInputBox: async () => 'graph-edit', showQuickPick: async () => 'Сохранить текст результата' },
    commands: { executeCommand: async (...args) => { calls.push(['editor', ...args]); } },
  };
  let state = { version: 1, current_project_revision: 'accepted', head_commit: 'initial', graph_name: 'original' };
  let receipt;
  const client = { async read() { return { ...state }; },
    async mergePreview() { return { request_id: 'a'.repeat(32), version: 1, status: options.conflict ? 'conflicted' : 'ready',
      files: { 'main.py': { conflict: !!options.conflict, deleted: false, changed: !options.localOnly } } }; },
    async mergeFile() { return { base: '# base\n', local: old, incoming: options.localOnly ? '# base\n' : '# graph\n',
      merged: options.conflict ? '<<<<<<< workspace\nlocal\n=======\nremote\n>>>>>>> graph\n' : options.localOnly ? old : merged }; },
    async mergeApply(...args) {
      calls.push(['apply', ...args]);
      if (!receipt) {
        state = { ...state, version: 2, head_commit: 'merged', graph_name: 'graph-edit' };
        receipt = { status: 'merged', version: 2, code_commit: 'merged', graph_name: 'graph-edit', requires_apply: !!options.conflict };
        if (options.lostResponse) throw new Error('lost response after server commit');
      }
      return receipt;
    } };
  const merging = createMergeWorkflow({ vscode, context: { storageUri: uri(path.join(root, 'storage')) },
    connected: async () => client, saveProjection: async () => {}, getState: () => state, setState: value => { state = value; },
    retained: key => values.get(key), retain: async (key, value) => { values.set(key, value); },
    output: { appendLine: value => logs.push(value), show() {} }, comparison: (name, text) => ({ name, text }),
  });
  return { merging, values, calls, editorCalls, logs, document, uri, folder, merged, close: () => fs.rm(root, { recursive: true, force: true }) };
}

test('clean comparison writes reviewed source into the IDE only after the server receipt', async () => {
  const f = await fixture();
  try {
    await f.merging.compare();
    assert.equal(f.calls.filter(row => row[0] === 'apply').length, 0);
    assert.equal(f.calls[0][1], 'vscode.diff');
    await f.merging.apply();
    assert.equal(await fs.readFile(path.join(f.folder, 'main.py'), 'utf8'), f.merged);
    assert.equal(f.editorCalls.length, 1);
    assert.equal(f.values.get('aps.pendingMergeApply'), undefined);
    assert.ok(f.logs.includes('Слияние сохранено. Файлы соответствуют принятому коду вычислений.'));
  } finally { await f.close(); }
});

test('local-only edits are still displayed against the accepted graph instead of hiding the difference', async () => {
  const f = await fixture({ localOnly: true });
  try {
    await f.merging.compare();
    assert.equal(f.calls[0][1], 'vscode.diff');
    assert.equal(f.calls[0][2].text, '# base\n');
    assert.equal(f.calls.filter(row => row[0] === 'apply').length, 0);
  } finally { await f.close(); }
});

test('a lost merge reply retries the same receipt and never overwrites a newer local draft', async () => {
  const f = await fixture({ lostResponse: true });
  try {
    await f.merging.compare();
    await assert.rejects(f.merging.apply(), /lost response/);
    const doc = await f.document(f.uri(path.join(f.folder, 'main.py')));
    doc.text = '# new unsaved local work\n'; doc.isDirty = true; doc.version++;
    await assert.rejects(f.merging.apply(), /Новая локальная правка/);
    const calls = f.calls.filter(row => row[0] === 'apply');
    assert.deepEqual(calls[0], calls[1]);
    assert.equal(doc.text, '# new unsaved local work\n');
    assert.equal(f.editorCalls.length, 0);
  } finally { await f.close(); }
});

test('conflicts use the native merge editor and unresolved markers cannot be applied', async () => {
  const f = await fixture({ conflict: true });
  try {
    await f.merging.compare();
    assert.equal(f.calls[0][1], '_open.mergeEditor');
    await assert.rejects(f.merging.apply(), /маркеры конфликта/);
    assert.equal(f.calls.filter(row => row[0] === 'apply').length, 0);
    const stage = f.values.get('aps.sourceMerge').staged['main.py'];
    const output = await f.document(f.uri(stage.uri.slice(7)));
    output.text = '# resolved by the user\n'; output.isDirty = true;
    await f.merging.apply();
    assert.equal(await fs.readFile(path.join(f.folder, 'main.py'), 'utf8'), output.text);
    assert.deepEqual(f.calls.find(row => row[0] === 'apply')[3], { 'main.py': output.text });
  } finally { await f.close(); }
});
