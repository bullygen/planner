'use strict';

const { randomUUID, createHash } = require('node:crypto');
const { projectFiles } = require('./project.cjs');

function gitBlob(text) {
  const bytes = Buffer.from(text);
  return createHash('sha1').update('blob ' + bytes.length + '\0').update(bytes).digest('hex');
}

// Monaco offsets count UTF-16 code units. Keep a surrogate pair or CRLF in the same edit.
function replacement(before, after) {
  let start = 0, end = before.length, tail = after.length;
  while (start < end && start < tail && before[start] === after[start]) start++;
  while (end > start && tail > start && before[end - 1] === after[tail - 1]) { end--; tail--; }
  const split = (text, index) => index > 0 && index < text.length &&
    (/[\uD800-\uDBFF]/.test(text[index - 1]) || text[index - 1] === '\r' && text[index] === '\n');
  if (split(before, start) || split(after, start)) start--;
  if (split(before, end) || split(after, tail)) { end++; tail++; }
  return { start, end, text: after.slice(start, tail) };
}

function proposalLines(before, after, ranges) {
  const original = before.split('\n'), proposed = after.split('\n');
  if (!ranges) {
    const change = replacement(before, after);
    const line = (source, offset) => source.slice(0, offset).split('\n').length - 1;
    const first = line(before, change.start);
    ranges = [[first, line(before, change.end) + 1, first, line(after, change.start + change.text.length) + 1]];
  }
  const ends = [];
  let start = 0;
  for (const text of original) {
    ends.push(start + text.replace(/\r$/, '').length);
    start += text.length + 1;
  }
  const rows = new Map();
  for (const [first, last, from, to] of ranges) {
    const lines = proposed.slice(from, to);
    if (!lines.length) lines.push('Удалить строку');
    lines.forEach((value, i) => {
      const index = first === last ? Math.max(0, first - 1) : Math.min(first + i, last - 1);
      const offset = ends[Math.min(index, ends.length - 1)];
      const text = value.trim() || 'Пустая строка';
      rows.set(offset, rows.has(offset) ? rows.get(offset) + '   ' + text : text);
    });
  }
  return Array.from(rows, ([offset, text]) => ({offset, text}));
}

function installPreview(vscode, context, hooks) {
  if (!vscode.workspace.onDidChangeTextDocument || !vscode.window.onDidChangeVisibleTextEditors) return;
  const clientId = randomUUID();
  const overlays = new Map(), changed = new Set(), writing = new Map(), restored = new WeakMap();
  let workspace, scope, declared, cursor = 0, seq = 0, revision = 0, sent, incoming;
  let polling = false, disposed = false, timer, changesAt = 0, lastMerge, activeSend = false, retryAt = 0;
  const decoration = vscode.window.createTextEditorDecorationType({ after: { contentText: '   Изменение из конструктора',
    color: new vscode.ThemeColor('editorCodeLens.foreground') } });
  const proposal = vscode.window.createTextEditorDecorationType({ after: { color: new vscode.ThemeColor('editorCodeLens.foreground') } });
  const shown = new Map();
  function showProposal(doc, local, text, ranges) {
    const editors = vscode.window.visibleTextEditors.filter(row => row.document === doc);
    if (text === undefined) {
      const previous = shown.get(doc);
      if (previous) {
        shown.delete(doc);
        for (const editor of new Set([...previous.editors, ...editors])) editor.setDecorations(proposal, []);
      }
      return;
    }
    if (shown.get(doc)?.text === text && editors.every(e => shown.get(doc).editors.includes(e))) return;
    const points = proposalLines(local, text, ranges).map(row => {
      const pos = doc.positionAt(row.offset);
      return {range:new vscode.Range(pos,pos),renderOptions:{after:{contentText:'   Из конструктора   ' + row.text}}};
    });
    for (const editor of editors) editor.setDecorations(proposal, points);
    shown.set(doc, {text,editors});
  }
  const eligible = name => declared?.has(name);
  function pathOf(doc) { try { return hooks.path(doc); } catch { return undefined; } }
  function mark(doc, offset) {
    for (const editor of vscode.window.visibleTextEditors.filter(row => row.document === doc)) {
      const point = doc.positionAt(offset ?? 0);
      editor.setDecorations(decoration, offset === undefined ? [] : [new vscode.Range(point, point)]);
    }
  }
  async function replace(doc, text) {
    const current = doc.getText();
    if (text === current) return true;
    const diff = replacement(current, text);
    const edit = new vscode.WorkspaceEdit();
    edit.replace(doc.uri, new vscode.Range(doc.positionAt(diff.start), doc.positionAt(diff.end)), diff.text);
    writing.set(doc, text);
    try { return await vscode.workspace.applyEdit(edit) && doc.getText() === text; }
    finally { writing.delete(doc); }
  }
  function changedDocument(doc) {
    if (!doc || doc.uri.scheme !== 'file' || !doc.uri.path.endsWith('.py')) return;
    if (writing.get(doc) === doc.getText()) return;
    const name = pathOf(doc);
    if (!name) return;
    showProposal(doc);
    const overlay = overlays.get(name);
    if (overlay?.text === doc.getText()) return;
    if (overlay) { mark(doc); overlays.delete(name); }
    changed.add(doc); revision++; changesAt = Date.now(); scheduleSend();
  }
  function scheduleSend() {
    clearTimeout(timer);
    timer = setTimeout(() => { void send().catch(() => {}); }, 180);
  }
  async function send() {
    if (disposed || !scope || !declared || !hooks.session() || activeSend || hooks.busy()) return;
    activeSend = true;
    const current = scope, version = revision, files = {};
    try {
      for (const doc of changed) {
        const name = pathOf(doc);
        if (!eligible(name) || doc.isClosed || await hooks.document(name) !== doc) continue;
        const text = doc.getText();
        if (gitBlob(text) !== hooks.session()?.state.files[name]?.git_blob) files[name] = text;
      }
      if (current !== scope || disposed || revision !== version) return;
      const signature = JSON.stringify(files);
      if (signature === sent || signature === '{}' && sent === undefined) return;
      await workspace.sendPreview(current, { client_id: clientId, seq: ++seq, ...(Object.keys(files).length ? { files } : { clear: true }) });
      if (scope === current) sent = signature;
    } finally { activeSend = false; if (!disposed && revision !== version) scheduleSend(); }
  }
  const offered = new Map();
  function compare(name, doc, text) {
    if (offered.get(name) === text) return;
    offered.set(name, text);
    void vscode.window.showInformationMessage('В конструкторе изменён ' + name + '.', 'Сравнить').then(choice => {
      if (choice && offered.get(name) === text && !disposed)
        return hooks.compare(name, doc.uri, text);
    });
  }
  async function render(current) {
    if (!current || !incoming || !declared) return;
    const event = incoming;
    const documents = new Set(vscode.window.visibleTextEditors.map(editor => editor.document));
    for (const [name, overlay] of overlays) {
      if (!overlay.document.isClosed && !Object.hasOwn(event.files ?? {}, name)) documents.add(overlay.document);
    }
    for (const doc of shown.keys()) if (!Object.hasOwn(event.files ?? {}, pathOf(doc))) documents.add(doc);
    for (const doc of documents) {
      const name = pathOf(doc);
      if (!eligible(name) || await hooks.document(name) !== doc || current !== scope || incoming !== event) continue;
      const previous = overlays.get(name);
      const text = event.files?.[name];
      if (typeof text !== 'string') {
        showProposal(doc);
        if (previous && doc.getText() === previous.text && await replace(doc, previous.original)) {
          restored.set(doc, doc.version);
          mark(doc);
        }
        overlays.delete(name); offered.delete(name);
        continue;
      }
      const local = doc.getText();
      if (previous?.text === text && local === text) continue;
      const autoSave = vscode.workspace.getConfiguration('files', doc.uri).get('autoSave', 'off');
      const independent = doc.isDirty && restored.get(doc) !== doc.version;
      if ((independent || gitBlob(local) !== hooks.session()?.state.files[name]?.git_blob) && !(previous && local === previous.text)) {
        showProposal(doc);
        if (text !== local) compare(name, doc, text);
        continue;
      }
      if (autoSave !== 'off' && local !== text) {
        showProposal(doc, local, text, event.line_changes?.[name]);
        continue;
      }
      showProposal(doc);
      if (local === text) continue;
      const firstChange = replacement(local, text).start;
      if (await replace(doc, text)) {
        overlays.set(name, { document: doc, original: previous?.original ?? local, text });
        mark(doc, firstChange);
      }
    }
  }
  async function tick() {
    if (disposed || polling || hooks.busy() || Date.now() < retryAt) return;
    polling = true;
    try {
      const session = hooks.session(), state = session?.state;
      if (!state?.graph_name) {
        if (scope) {
          incoming = {status:'clear'};
          await render(scope);
          workspace = scope = declared = incoming = undefined;
          changed.clear(); offered.clear();
        }
        return;
      }
      if (!vscode.window.visibleTextEditors.some(({document}) => pathOf(document)?.endsWith('.py'))) return;
      if (!scope || workspace?.base !== session.client.base || scope.head_commit !== state.head_commit ||
          scope.graph_name !== state.graph_name || scope.base_revision !== state.base_revision) {
        workspace = session.client;
        scope = { graph_name: state.graph_name, base_revision: state.base_revision, head_commit: state.head_commit };
        cursor = 0; sent = incoming = lastMerge = undefined; offered.clear(); declared = undefined;
      }
      const current = scope;
      if (!declared) {
        const names = state.project_manifest ? projectFiles((await workspace.file(state.project_manifest, state.head_commit)).text).files : ['workflow.py'];
        if (!hooks.current(state) || disposed) return;
        declared = new Set(names.filter(name => name.endsWith('.py')));
        for (const doc of vscode.workspace.textDocuments) if (doc.isDirty && !overlays.has(pathOf(doc))) changed.add(doc);
      }
      workspace = session.client;
      if (!vscode.window.visibleTextEditors.some(({document}) => eligible(pathOf(document)))) return;
      if (Date.now() - changesAt >= 180) await send();
      const event = await workspace.readPreview(current, cursor, clientId);
      if (!hooks.current(state) || disposed) return;
      if (event) {
        cursor = event.cursor;
        if (event.status === 'ready' || event.status === 'clear') incoming = event;
      }
      await render(current);
    } catch (error) {
      if (error.status === 401 || error.status === 403) {
        incoming = {status:'clear'};
        await render(scope);
        retryAt = Date.now() + 3000;
        if (error.status === 401) await hooks.renew?.();
        return;
      }
      const details = error.receipt?.details;
      if (error.status === 409 && details?.current_revision && !disposed) {
        const session = hooks.session();
        if (!session) return;
        const key = [session.state.head_commit, details.current_revision, details.accepted_graph, revision].join(':');
        if (lastMerge === key) return;
        lastMerge = key;
        await hooks.advance(details, overlays);
      }
    } finally { polling = false; }
  }
  const refresh = () => { void tick().catch(() => {}); };
  const poll = setInterval(refresh, 450);
  context.subscriptions.push(decoration, proposal,
    vscode.workspace.onDidChangeTextDocument(({document, contentChanges}) => { if (contentChanges.length) changedDocument(document); }),
    vscode.workspace.onDidSaveTextDocument(doc => {
      const name = pathOf(doc);
      if (overlays.delete(name)) mark(doc);
      changedDocument(doc);
    }),
    vscode.workspace.onDidCloseTextDocument(doc => {
      shown.delete(doc);
      overlays.delete(pathOf(doc));
      if (changed.delete(doc)) { revision++; scheduleSend(); }
    }),
    vscode.window.onDidChangeVisibleTextEditors(refresh),
    { dispose() {
      disposed = true; clearTimeout(timer); clearInterval(poll);
      if (workspace && scope && sent && sent !== '{}') void workspace.sendPreview(scope, { client_id: clientId, seq: ++seq, clear: true }).catch(() => {});
    } });
}
module.exports = { installPreview, replacement, proposalLines, gitBlob };
