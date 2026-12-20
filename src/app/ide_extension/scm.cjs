'use strict';

const { distinctTitles, readableName } = require('./presentation.cjs');
const { createHash, randomUUID } = require('node:crypto');
const fs = require('node:fs/promises');
const { constants } = require('node:fs');
const path = require('node:path');

const ignored = '**/{.git,.aps,.vscode,.venv,venv,node_modules,__pycache__}/**';
const maxBytes = 512 * 1024;

// Files outside the text contract are never implicitly turned into deletions.
async function localFile(root, name) {
  const target = path.resolve(root, name);
  if (!target.startsWith(root + path.sep)) throw Error('1656_WORKSPACE_PATH_INVALID: Файл вне рабочей папки');
  let file;
  try {
    // Check each existing component so a missing target behind a symlink
    // cannot appear as a deletion from the private Git tree.
    let entry = root;
    for (const part of path.relative(root, target).split(path.sep)) {
      entry = path.join(entry, part);
      if ((await fs.lstat(entry)).isSymbolicLink()) return undefined;
    }
    if (!(await fs.lstat(target)).isFile() || await fs.realpath(target) !== target) return undefined;
    file = await fs.open(target, constants.O_RDONLY | constants.O_NOFOLLOW);
    if ((await file.stat()).size > maxBytes) return undefined;
    const bytes = await file.readFile();
    if (bytes.length > maxBytes || bytes.includes(0)) return undefined;
    const text = bytes.toString('utf8');
    if (!Buffer.from(text).equals(bytes)) return undefined;
    return { text, hash: createHash('sha1').update('blob ' + bytes.length + '\0').update(bytes).digest('hex') };
  } catch (e) {
    if (e.code === 'ENOENT') return null;
    throw e;
  } finally { if (file) await file.close(); }
}

function install(vscode, context, folder, connect, current, publish, retained, retain, register) {
  const source = vscode.scm.createSourceControl('apsGit', 'Git, APS', folder.uri);
  const staged = source.createResourceGroup('staged', 'Подготовленные изменения');
  const changes = source.createResourceGroup('working', 'Изменения');
  staged.hideWhenEmpty = true;
  source.inputBox.placeholder = 'Сообщение коммита';
  source.acceptInputCommand = { command: 'aps.gitCommit', title: 'Создать коммит' };
  const chosen = new Map();
  let base, tree, generation = 0, timer, stopped = false;
  const local = name => vscode.Uri.joinPath(folder.uri, name);
  const snapshot = (workspace, commit, name) => vscode.Uri.from({ scheme: 'aps-git', authority: workspace,
    path: '/' + name, query: commit ?? 'empty' });
  const groupRow = (name, kind, state, isStaged) => ({
    resourceUri: local(name), name, contextValue: isStaged ? 'apsStaged' : 'apsWorking',
    decorations: { tooltip: kind, strikeThrough: kind === 'Удалён' },
    command: { command: 'vscode.diff', title: 'Изменения', arguments: [
      snapshot(state.id, tree[name] ? state.head_commit : null, name),
      kind === 'Удалён' ? snapshot(state.id, null, name) : local(name), name + ', ' + kind] },
  });
  async function refresh() {
    const serial = ++generation;
    const state = current();
    if (!state) { staged.resourceStates = []; changes.resourceStates = []; source.count = 0; chosen.clear(); tree = base = undefined; return; }
    const client = await connect();
    const files = base === state.head_commit && tree ? tree : (await client.revision(state.head_commit)).files;
    const root = await fs.realpath(folder.uri.fsPath);
    const discovered = await vscode.workspace.findFiles(new vscode.RelativePattern(folder, '**/*'), ignored, 257);
    if (serial !== generation || stopped) return;
    source.inputBox.placeholder = discovered.length === 257
      ? 'Сообщение коммита, показаны первые 257 файлов и все отслеживаемые' : 'Сообщение коммита';
    const names = new Set([...Object.keys(files), ...discovered.map(uri => path.relative(folder.uri.fsPath, uri.fsPath))]);
    const entries = [];
    for (const name of [...names].sort()) {
      if (!files[name] && /^(inputs|outputs)\//.test(name)) continue;
      if (!name || name.startsWith('-') || name.includes('\\') || /[\x00-\x1f\x7f]/.test(name) || Buffer.byteLength(name) > 240 ||
          name.split('/').some(component => ['.git', '.aps'].includes(component.toLowerCase()))) continue;
      const value = await localFile(root, name);
      if (value === undefined || (!value && !files[name]) || (value && value.hash === files[name]?.git_blob)) continue;
      entries.push([name, value, !value ? 'Удалён' : files[name] ? 'Изменён' : 'Добавлен']);
    }
    if (stopped || serial !== generation || state.head_commit !== current()?.head_commit) return;
    if (base !== state.head_commit) chosen.clear();
    base = state.head_commit; tree = files;
    const workingRows = [], stagedRows = [], present = new Set();
    for (const [name, value, kind] of entries) {
      present.add(name);
      if (chosen.has(name) && chosen.get(name) !== (value?.text ?? null)) chosen.delete(name);
      const isStaged = chosen.has(name);
      (isStaged ? stagedRows : workingRows).push(groupRow(name, kind, state, isStaged));
    }
    for (const name of chosen.keys()) if (!present.has(name)) chosen.delete(name);
    changes.resourceStates = workingRows; staged.resourceStates = stagedRows; source.count = entries.length;
  }
  function schedule() {
    if (stopped) return;
    clearTimeout(timer); timer = setTimeout(() => void refresh().catch(() => {}), 180);
  }
  context.subscriptions.push(source, { dispose() { stopped = true; clearTimeout(timer); } },
    vscode.workspace.registerTextDocumentContentProvider('aps-git', { async provideTextDocumentContent(uri) {
      const client = await connect();
      if (uri.authority !== current()?.id) throw Error('2057_UI_IDE_SCM_WORKSPACE_CHANGED: Рабочая область изменилась');
      return uri.query === 'empty' ? '' : (await client.file(uri.path.slice(1), uri.query)).text;
    } }));
  const watcher = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(folder, '**/*'));
  context.subscriptions.push(watcher, watcher.onDidCreate(schedule), watcher.onDidDelete(schedule), watcher.onDidChange(schedule));
  register('aps.gitStage', async row => {
    if (!row?.name || base !== current()?.head_commit) return;
    const value = await localFile(await fs.realpath(folder.uri.fsPath), row.name);
    if (value === undefined) throw Error('1647_WORKSPACE_FILE_LIMIT: Нужен текстовый файл до 512 KiB');
    if (chosen.size >= 32 && !chosen.has(row.name)) throw Error('2054_UI_IDE_SCM_FILE_COUNT: В одном коммите можно подготовить до 32 файлов');
    chosen.set(row.name, value?.text ?? null); await refresh();
  });
  register('aps.gitUnstage', async row => { chosen.delete(row?.name); await refresh(); });
  register('aps.gitRefresh', refresh);
  register('aps.gitCommit', async () => {
    const client = await connect();
    let pending = retained('aps.pendingScm');
    if (!pending) {
      await refresh();
      if (!chosen.size) throw Error('2056_UI_IDE_SCM_SELECTION_REQUIRED: Сначала нажмите + у нужных файлов');
      const message = source.inputBox.value.trim();
      if (!message || message.length > 200 || /[\r\n]/.test(message)) throw Error('2055_UI_IDE_SCM_MESSAGE_INVALID: Введите сообщение до 200 символов в одну строку');
      pending = { version: current().version, changes: Object.fromEntries(chosen), message, key: randomUUID() };
      await retain('aps.pendingScm', pending);
    }
    try {
      const receipt = await client.saveFiles(pending.version, pending.changes, pending.key, pending.message);
      await retain('aps.pendingScm', undefined);
      chosen.clear(); source.inputBox.value = ''; await publish(receipt, pending.changes); await refresh();
    } catch (error) {
      if (error.status >= 400 && error.status < 500) await retain('aps.pendingScm', undefined);
      throw error;
    }
  });
  register('aps.gitHistory', async () => {
    const client = await connect();
    let cursor;
    do {
      const page = await client.history(cursor);
      const options = page.commits.map(c => ({ label: readableName(c.message,'Изменение файлов'), description: new Date(c.timestamp * 1000).toLocaleString(),
        detail: readableName(c.author,'Автор проекта'), commit: c.commit }));
      if (page.next) options.push({ label: 'Более ранние коммиты', next: page.next });
      const item = await vscode.window.showQuickPick(options, { title: 'История Git' });
      if (!item) return;
      if (item.next) { cursor = item.next; continue; }
      const revision = await client.revision(item.commit);
      const files = distinctTitles(revision.changes.map(row => ({ title: row.path, row })), 'Файл');
      const file = await vscode.window.showQuickPick(files.map(({ title, row }) => ({ label: title, row })), { title: item.label });
      if (file) await vscode.commands.executeCommand('vscode.diff',
        snapshot(current().id, file.row.before ? revision.parent : null, file.row.path),
        snapshot(current().id, file.row.after ? item.commit : null, file.row.path), file.label + ', ' + item.description);
      return;
    } while (cursor);
  });
  schedule(); return schedule;
}

module.exports = { install, localFile };
