'use strict';
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const { install, localFile } = require('../../../src/app/ide_extension/scm.cjs');

test('Git history distinguishes cleaned names and compares the selected file on both sides', async t => {
  const context = { subscriptions: [] }, commands = {};
  t.after(() => context.subscriptions.forEach(item => item?.dispose?.()));
  const client = {
    history: async () => ({ commits: [{ message: 'Изменил мир', timestamp: 1, commit: 'new' }] }),
    revision: async () => ({ parent: 'old', changes: ['world.py', 'world_deadbeef.py'].map(
      path => ({ path, before: true, after: true })) }),
  };
  let labels, comparison;
  const vscode = {
    scm: { createSourceControl: () => ({ inputBox: {}, createResourceGroup: () => ({}) }) },
    workspace: { registerTextDocumentContentProvider() {}, createFileSystemWatcher: () =>
      ({ onDidCreate() {}, onDidDelete() {}, onDidChange() {} }) },
    RelativePattern: class {}, Uri: { from: value => value },
    window: { showQuickPick(options) {
      if (options[0].commit) return options[0];
      labels = options.map(option => option.label);
      return options[1];
    } },
    commands: { executeCommand(...args) { comparison = args; } },
  };
  install(vscode, context, {}, () => client, () => ({ id: 'local' }), null, null, null,
    (name, handler) => { commands[name] = handler; });
  await commands['aps.gitHistory']();
  const [command, left, right, title] = comparison;
  assert.deepEqual({ command, labels, paths: [left.path, right.path], revisions: [left.query, right.query] }, {
    command: 'vscode.diff', labels: ['world.py', 'world.py (2)'],
    paths: ['/world_deadbeef.py', '/world_deadbeef.py'], revisions: ['old', 'new'],
  });
  assert.ok(title.startsWith(labels[1]));
});

test('SCM compares Git blobs and never stages a symlink or binary as a deletion', async t => {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'aps-scm-files-'));
  t.after(() => fs.rm(root, { recursive: true, force: true }));
  const content = Buffer.from('Проверка\n');
  await fs.writeFile(path.join(root, 'file'), content);
  assert.deepEqual(await localFile(root, 'file'), { text: content.toString(),
    hash: createHash('sha1').update('blob ' + content.length + '\0').update(content).digest('hex') });
  await fs.symlink('missing', path.join(root, 'link'));
  for (const name of ['link', 'link/child']) assert.equal(await localFile(root, name), undefined);
  await fs.writeFile(path.join(root, 'binary'), Buffer.of(0, 1));
  assert.equal(await localFile(root, 'binary'), undefined);
  assert.equal(await localFile(root, 'missing/child'), null);
});
