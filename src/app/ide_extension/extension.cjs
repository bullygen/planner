'use strict';

const vscode = require('vscode');
const { randomUUID } = require('node:crypto');
const { WorkspaceClient } = require('./client.cjs');

function activate(context) {
  let client, state, validation, busy = false;
  const bootstrap = require('node:process').env.APS_WORKSPACE_CONNECTION_FILE;
  const apiCa = require('node:process').env.APS_API_CA_FILE;
  let transport;
  const createClient = value => {
    if (apiCa && !transport) transport = require('./tls.cjs').tlsTransport(apiCa);
    return new WorkspaceClient(value, transport);
  };
  const output = vscode.window.createOutputChannel('APS');
  const comparisons = new Map();
  context.subscriptions.push(vscode.workspace.registerTextDocumentContentProvider('aps-compare', {
    provideTextDocumentContent(uri) { return comparisons.get(uri.toString()) || ''; },
  }));
  const status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 20);
  status.text = 'APS: подключить'; status.command = 'aps.connect'; status.show();
  const folder = () => vscode.workspace.workspaceFolders?.[0];
  const scope = () => folder()?.uri.toString();
  const key = () => 'aps.connection:' + scope();
  const retained = name => context.workspaceState.get(name + ':' + client.base);
  const retain = (name, value) => context.workspaceState.update(name + ':' + client.base, value);
  const documentPath = document => {
    const base = folder();
    if (!base || document.uri.scheme !== 'file' || !document.uri.fsPath.startsWith(base.uri.fsPath + '/')) throw new Error('Откройте файл этой рабочей области.');
    return vscode.workspace.asRelativePath(document.uri, false);
  };
  const setStatus = () => { status.text = (state ? 'APS: ' + state.branch_id + ' · v' + state.version : 'APS: подключить') + (busy ? ' · команда…' : ''); };
  async function connected() {
    if (!folder()) throw new Error('Сначала откройте папку проекта.');
    if (bootstrap) {
      const value = await require('./bootstrap.cjs').loadBootstrap(bootstrap, folder().uri.fsPath);
      if (!client || value.token !== client.value.token) {
        const candidate = createClient(value);
        if (client && candidate.base !== client.base) throw new Error('Сервер изменил идентичность рабочей области.');
        const current = await candidate.read();
        if (current.id !== value.workspace || current.project_id !== value.project) throw new Error('Не совпала рабочая область APS.');
        await context.secrets.store(key(), JSON.stringify(candidate.value));
        if (!client) state = current;
        client = candidate;
        setStatus();
      }
    }
    if (!client) {
      const saved = await context.secrets.get(key());
      if (!saved) throw new Error('Подключите APS с помощью scoped token.');
      client = createClient(JSON.parse(saved)); state = await client.read(); setStatus();
    }
    return client;
  }
  async function bindings() {
    if (state?.project_manifest) return {};
    const path = vscode.Uri.joinPath(folder().uri, 'bindings.json');
    try { return JSON.parse(Buffer.from(await vscode.workspace.fs.readFile(path)).toString('utf8')); }
    catch (error) { if (error.code === 'FileNotFound') return {}; throw new Error('Проверьте bindings.json: нужен JSON словарь входов.'); }
  }
  async function configuration(name) {
    try {
      const document = await vscode.workspace.openTextDocument(vscode.Uri.joinPath(folder().uri, name));
      if (document.isDirty) throw new Error('Сначала сохраните ' + name);
      return JSON.parse(document.getText());
    } catch (error) { throw new Error(name + ': ' + error.message); }
  }
  async function filesMatch(selected) {
    const current = await client.read();
    if (!Array.isArray(selected) || !selected.length) throw new Error('Укажите явный список файлов программы.');
    const fs = require('node:fs/promises'), paths = require('node:path');
    const root = await fs.realpath(folder().uri.fsPath);
    for (const name of selected) {
      if (!Object.hasOwn(current.files, name)) throw new Error('Сначала сохраните ' + name + ' командой APS.');
      const uri = vscode.Uri.joinPath(folder().uri, name), resolved = await fs.realpath(uri.fsPath);
      const relative = paths.relative(root, resolved);
      if (relative === '..' || relative.startsWith('..' + paths.sep) || paths.isAbsolute(relative)) throw new Error('Файл выходит из папки проекта: ' + name);
      const metadata = current.files[name];
      const document = await vscode.workspace.openTextDocument(uri);
      const raw = Buffer.from(document.getText());
      const blob = require('node:crypto').createHash('sha1').update('blob ' + raw.length + '\0').update(raw).digest('hex');
      if (document.isDirty || blob !== metadata.git_blob) throw new Error('Файл ' + name + ' отличается от принятой серверной копии. Сохраните его командой APS.');
    }
    return current;
  }
  async function projectionFiles() {
    const uri = vscode.Uri.joinPath(folder().uri, 'aps-project.json');
    try { await vscode.workspace.fs.stat(uri); }
    catch (error) {
      if (error.code === 'FileNotFound' && !state?.project_manifest) return { primary: 'workflow.py', files: ['workflow.py'] };
      if (error.code === 'FileNotFound') throw new Error('Восстановите aps-project.json: принятая рабочая область использует полный проект.');
      throw error;
    }
    const document = await vscode.workspace.openTextDocument(uri);
    return require('./project.cjs').projectFiles(document.getText());
  }
  async function saveProjection() {
    await connected();
    // Replay the original bundle before reading possibly invalid new edits.
    let pending = retained('aps.pendingProjection');
    if (!pending) {
      output.appendLine('Читаю manifest и объявленные файлы проекта.');
      const { files } = await projectionFiles(), changes = {};
      const fs = require('node:fs/promises'), paths = require('node:path');
      const root = await fs.realpath(folder().uri.fsPath);
      for (const name of files) {
        const uri = vscode.Uri.joinPath(folder().uri, name), resolved = await fs.realpath(uri.fsPath);
        const relative = paths.relative(root, resolved);
        if (relative === '..' || relative.startsWith('..' + paths.sep) || paths.isAbsolute(relative))
          throw new Error('Файл выходит из папки проекта: ' + name);
        const document = await vscode.workspace.openTextDocument(uri);
        changes[name] = document.getText();
      }
      pending = { version: state.version, changes, key: randomUUID() };
      await retain('aps.pendingProjection', pending);
    }
    output.appendLine('Сохраняю файлы проекции: ' + Object.keys(pending.changes).length);
    const result = await client.saveFiles(pending.version, pending.changes, pending.key);
    state = { ...state, version: result.version, head_commit: result.code_commit,
      project_manifest: Object.hasOwn(pending.changes, 'aps-project.json') ? 'aps-project.json' : null };
    validation = undefined; setStatus(); await retain('aps.pendingProjection', undefined);
    output.appendLine('Сервер сохранил черновик проекта · v' + state.version);
    // A lost response must not overwrite subsequent edits in any file.
    const documents = [];
    for (const [name, text] of Object.entries(pending.changes)) {
      const document = await vscode.workspace.openTextDocument(vscode.Uri.joinPath(folder().uri, name));
      if (document.getText() !== text) throw new Error('Восстановлена предыдущая правка проекта; сохраните текущий текст отдельной командой.');
      documents.push(document);
    }
    for (const document of documents)
      if (document.isDirty && !(await document.save())) throw new Error('Сервер сохранил черновик, но локальный файл не записан.');
    output.appendLine('Сохранены объявленные файлы проекта · v' + state.version);
  }
  async function saveDocument() {
    await connected();
    const editor = vscode.window.activeTextEditor;
    if (!editor) throw new Error('Выберите документ для сохранения.');
    const path = documentPath(editor.document), text = editor.document.getText();
    // Retry information remains local and private; the remote draft keeps
    // rejected edits. Never refresh the CAS version silently after a conflict.
    const pending = retained('aps.pendingEdit') || { path, text, version: state.version, key: randomUUID() };
    await retain('aps.pendingEdit', pending);
    const result = await client.save(pending.version, pending.path, pending.text, pending.key);
    state = { ...state, version: result.version, head_commit: result.code_commit };
    validation = undefined; setStatus(); await retain('aps.pendingEdit', undefined);
    output.appendLine('Сохранён файл ' + pending.path + ' · v' + state.version);
    if (pending.path !== path || pending.text !== text) throw new Error('Восстановлена предыдущая правка; сохраните текущий текст отдельной командой.');
    if (editor.document.isDirty && !(await editor.document.save())) throw new Error('Сервер сохранил черновик, но локальный файл не записан.');
  }
  function register(id, command) {
    context.subscriptions.push(vscode.commands.registerCommand(id, async () => {
      if (busy) { void vscode.window.showInformationMessage('Дождитесь завершения текущей команды APS.'); return; }
      busy = true; setStatus();
      try { await command(); }
      catch (error) {
        if (['invalid', 'conflict', 'rejected'].includes(error.receipt?.status)) {
          if (id === 'aps.save' || id === 'aps.validate' || id === 'aps.apply') await retain('aps.pendingEdit', undefined);
          if (id === 'aps.validate' || id === 'aps.apply') await retain('aps.pendingProjection', undefined);
          if (id === 'aps.apply') await retain('aps.pendingApply', undefined);
          if (id === 'aps.mergeGraph') await retain('aps.pendingMergeApply', undefined);
        }
        if (id === 'aps.runGraph' && ['WORKSPACE_UNAPPLIED', 'WORKSPACE_CONFLICT'].includes(error.receipt?.code)) {
          await retain('aps.pendingRun', undefined);
        }
        if (error.status >= 400 && error.status < 500) {
          if (id === 'aps.compareGraph') await retain('aps.pendingMergePreview', undefined);
          if (id === 'aps.applyScript') await retain('aps.pendingScriptApply', undefined);
          if (id === 'aps.runScript') await retain('aps.pendingScriptRun', undefined);
        }
        // Tokens, request headers and source text never go into the output log.
        output.appendLine(error.receipt?.code || error.message || 'APS error'); output.show(true);
        void vscode.window.showErrorMessage(error.status === 409 ? 'Конфликт APS: текст сохранён. Используйте «Обновить базу и показать различия».' : error.message);
      } finally { busy = false; setStatus(); }
    }));
  }
  register('aps.connect', async () => {
    if (!folder()) throw new Error('Сначала откройте папку проекта.');
    const values = {};
    for (const [name, prompt] of [['origin', 'HTTPS origin APS'], ['project', 'project_id'], ['workspace', 'workspace_id'], ['token', 'Scoped token APS (срок ограничен)']]) {
      const value = await vscode.window.showInputBox({ prompt, password: name === 'token', ignoreFocusOut: true });
      if (value === undefined) return;
      values[name] = value;
    }
    const candidate = createClient(values), opened = await candidate.read();
    await context.secrets.store(key(), JSON.stringify(candidate.value));
    client = candidate; state = opened; setStatus();
    void vscode.window.showInformationMessage('APS подключён: ' + state.branch_id);
  });
  register('aps.pull', async () => {
    await connected();
    const current = await client.read();
    const path = current.project_manifest ? require('./project.cjs').projectFiles((await client.file(current.project_manifest)).text).primary : 'workflow.py';
    const file = await client.file(path);
    const document = await vscode.workspace.openTextDocument({ language: 'python', content: file.text });
    // Opening an untitled copy cannot overwrite an unsaved local file.
    await vscode.window.showTextDocument(document);
  });
  register('aps.save', saveDocument);
  const merging = require('./merge.cjs').createMergeWorkflow({ vscode, context, connected, saveProjection,
    getState: () => state, setState: value => { state = value; validation = undefined; setStatus(); }, retained, retain, output,
    comparison: (path, text) => {
      const uri = vscode.Uri.parse('aps-compare:/' + randomUUID() + '/' + path);
      comparisons.set(uri.toString(), text); return uri;
    } });
  register('aps.compareGraph', merging.compare);
  register('aps.mergeGraph', merging.apply);
  register('aps.refresh', async () => {
    await connected();
    if (retained('aps.pendingRun') || retained('aps.pendingApply') || retained('aps.pendingEdit') || retained('aps.pendingProjection') || retained('aps.pendingScriptApply') || retained('aps.pendingScriptRun') || retained('aps.pendingMergePreview') || retained('aps.pendingMergeApply'))
      throw new Error('Сначала повторите неподтверждённую команду с сохранённым ключом.');
    const current = await client.read();
    const selected = current.project_manifest ? require('./project.cjs').projectFiles((await client.file(current.project_manifest)).text).files : ['workflow.py'];
    for (const path of selected) {
      const remote = await client.file(path), uri = vscode.Uri.parse('aps-compare:/' + randomUUID() + '/' + path);
      comparisons.set(uri.toString(), remote.text);
      await vscode.commands.executeCommand('vscode.diff', uri, vscode.Uri.joinPath(folder().uri, path), 'APS: сервер ↔ ' + path);
    }
    state = { ...current, base_revision: current.current_project_revision }; validation = undefined; setStatus();
    output.appendLine('База обновлена; локальный текст сохранён. Следующая команда применит явную новую правку.');
  });
  register('aps.validate', async () => {
    await saveProjection(); validation = await client.validate(state, await bindings());
    output.appendLine('Граф проверен · ' + validation.entity.name);
    if (validation.opaque_ranges.length) output.appendLine('Соседний Python остаётся кодом; команда запускает только управляемый граф.');
    output.show(true);
  });
  register('aps.apply', async () => {
    await connected();
    let pending = retained('aps.pendingApply');
    if (!pending) {
      await saveProjection(); validation = await client.validate(state, await bindings());
      pending = { state, graphName: validation.entity.name, bindings: validation.bindings ?? await bindings(), scope: validation.scope,
        source_hash: validation.projection_hash ?? validation.source_hash, key: randomUUID() };
      await retain('aps.pendingApply', pending);
    }
    const result = await client.apply(pending.state, pending.graphName, pending.bindings, pending.key);
    state = { ...state, version: result.workspace_version, base_revision: result.revision,
      applied_revision: result.revision, graph_name: pending.graphName, applied_source_hash: pending.source_hash };
    await retain('aps.pendingApply', undefined);
    setStatus(); output.appendLine('Принята ревизия ' + result.revision); output.show(true);
    if (pending.scope === 'selected_function_region') output.appendLine('Запуск графа выполнит только выбранный участок. Функции подготовки мира, целей и анализа сохранены; они не выполняются этой командой.');
  });
  register('aps.runGraph', async () => {
    await connected();
    let pending = retained('aps.pendingRun');
    if (!pending) {
      validation = await client.validate(state, await bindings());
      const current = await filesMatch(validation.source_files ?? ['workflow.py']);
      if (current.version !== state.version || current.head_commit !== validation.code_commit ||
          (validation.projection_hash ?? validation.source_hash) !== current.applied_source_hash)
        throw new Error('Сначала сохраните и примените изменённый граф.');
      pending = { version: state.version, bindings: validation.bindings ?? await bindings(), budget: null, environment: null, key: randomUUID() };
    }
    await retain('aps.pendingRun', pending);
    const result = await client.run({ version: pending.version }, pending.bindings, pending.budget, pending.environment, pending.key);
    await retain('aps.lastJob', result.job_id);
    await retain('aps.pendingRun', undefined);
    output.appendLine('Задание принято: ' + result.job_id); output.show(true);
  });
  register('aps.applyScript', async () => {
    await connected();
    let pending = retained('aps.pendingScriptApply');
    if (!pending) {
      await saveDocument();
      const manifest = await configuration('script.json');
      const current = await filesMatch(manifest.files);
      const name = await vscode.window.showInputBox({ prompt: 'Имя новой версии программы', value: 'program_' + Date.now(), ignoreFocusOut: true });
      if (!name) return;
      pending = { state: { ...current, base_revision: state.base_revision }, name, configuration: manifest, key: randomUUID() };
      await retain('aps.pendingScriptApply', pending);
    }
    const result = await client.applyScript(pending.state, pending.name, pending.configuration, pending.key);
    await retain('aps.acceptedScript', { ...result, configuration: pending.configuration });
    state = { ...state, version: result.workspace_version, base_revision: result.revision };
    await retain('aps.pendingScriptApply', undefined);
    setStatus(); output.appendLine('Принята программа ' + result.definition_name); output.show(true);
  });
  register('aps.runScript', async () => {
    await connected();
    let pending = retained('aps.pendingScriptRun');
    if (!pending) {
      const accepted = retained('aps.acceptedScript');
      if (!accepted) throw new Error('Сначала примените программу.');
      const manifest = await configuration('script.json');
      if (JSON.stringify(manifest) !== JSON.stringify(accepted.configuration)) throw new Error('Примените изменения script.json перед новым запуском.');
      const current = await filesMatch(Object.keys(accepted.code_files)), options = await configuration('run.json');
      if (!options.environment?.id || !Number.isInteger(options.environment.revision)) throw new Error('В run.json выберите утверждённое окружение с образом.');
      pending = { version: current.version, script: accepted.script_request, budget: options.budget ?? null,
        environment: options.environment, key: randomUUID() };
      await retain('aps.pendingScriptRun', pending);
    }
    const result = await client.runScript(pending.version, pending.script, pending.budget, pending.environment, pending.key);
    await retain('aps.lastJob', result.job_id);
    await retain('aps.pendingScriptRun', undefined);
    output.appendLine('RunScript принят: ' + result.job_id); output.show(true);
  });
  register('aps.result', async () => {
    await connected();
    let id = retained('aps.lastJob');
    if (!id) {
      const jobs = (await client.jobs()).jobs;
      const chosen = await vscode.window.showQuickPick(jobs.map(job => ({ label: job.id, description: job.status })), { placeHolder: 'Задание рабочей области' });
      id = chosen?.label;
    }
    if (!id) return;
    const job = await client.job(id);
    const value = job.status === 'COMPLETE' ? await client.job(id, true) : job;
    const document = await vscode.workspace.openTextDocument({ language: 'json', content: JSON.stringify(value, null, 2) });
    await vscode.window.showTextDocument(document);
  });
  register('aps.selectNode', async () => {
    await connected();
    if (!validation) validation = await client.validate(state, await bindings());
    const id = await vscode.window.showQuickPick(Object.keys(validation.source_map), { placeHolder: 'Блок графа' });
    if (!id) return;
    const uri = vscode.Uri.joinPath(folder().uri, validation.source_map[id].path ?? validation.source_path ?? 'workflow.py');
    const document = await vscode.workspace.openTextDocument(uri);
    const text = document.getText(), hash = require('node:crypto').createHash('sha256').update(text).digest('hex');
    if (hash !== validation.source_hash) throw new Error('SourceMap устарел: проверьте текущий граф.');
    const span = validation.source_map[id], lines = text.split('\n');
    const position = ([line, column]) => new vscode.Position(line - 1, Array.from(lines[line - 1]).slice(0, column).join('').length);
    const selection = new vscode.Selection(position(span.start), position(span.end));
    await vscode.window.showTextDocument(document, { selection });
  });
  register('aps.disconnect', async () => {
    if (client) { try { await client.request('/disconnect', {}); } catch { /* Local deletion also works after expiration. */ } }
    await context.secrets.delete(key()); client = state = validation = undefined; setStatus();
  });
  context.subscriptions.push(output, status);
  context.subscriptions.push({ dispose: () => transport?.dispose?.() });
  if (bootstrap && folder()) {
    busy = true; setStatus();
    void (async () => {
      try {
        await connected();
        output.appendLine('Подключена личная рабочая область APS.');
      } catch (error) {
        output.appendLine('Автоматическое подключение APS не подтверждено.');
        const reason = error.cause?.code;
        const known = new Set(['DEPTH_ZERO_SELF_SIGNED_CERT', 'UNABLE_TO_VERIFY_LEAF_SIGNATURE', 'SELF_SIGNED_CERT_IN_CHAIN',
          'CERT_HAS_EXPIRED', 'ERR_TLS_CERT_ALTNAME_INVALID', 'ECONNREFUSED', 'ENOTFOUND', 'UND_ERR_CONNECT_TIMEOUT']);
        const message = error.message + (known.has(reason) ? ' · ' + reason : '');
        output.appendLine(message);
        void vscode.window.showErrorMessage(message);
      } finally { busy = false; setStatus(); }
    })();
  }
}

module.exports = { activate };
