'use strict';

const vscode = require('vscode');
const { randomUUID } = require('node:crypto');
const { readableName, shownJson } = require('./presentation.cjs');
const { WorkspaceClient, connectionFromText } = require('./client.cjs');
const { gitBlob, installPreview, replacement } = require('./live-preview.cjs');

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
  let refreshScm, shownHead;
  const setStatus = () => {
    if (!refreshScm && state && vscode.scm && folder()) {
      refreshScm = require('./scm.cjs').install(vscode, context, folder(), connected, () => state, async (receipt, changes) => {
        state = { ...state, version: receipt.version, head_commit: receipt.code_commit }; validation = undefined; setStatus();
        await syncSavedFiles(receipt, changes);
      }, retained, retain, register);
    }
    if (shownHead !== state?.head_commit) { shownHead = state?.head_commit; refreshScm?.(); }
    status.text = (state ? 'APS: ' + readableName(state.branch_id,'Рабочая ветвь') : 'APS: подключить') + (busy ? ', команда…' : ''); };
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
  async function configuration(name, optional = false) {
    const uri = vscode.Uri.joinPath(folder().uri, name);
    if (optional) {
      try { await vscode.workspace.fs.stat(uri); }
      catch (error) { if (error.code === 'FileNotFound') return {}; throw error; }
    }
    try {
      const document = await vscode.workspace.openTextDocument(uri);
      if (document.isDirty) throw new Error('Сначала сохраните ' + name);
      return JSON.parse(document.getText());
    } catch (error) { throw new Error(name + ': ' + error.message); }
  }
  async function projectDocument(name) {
    const fs = require('node:fs/promises'), paths = require('node:path');
    const root = await fs.realpath(folder().uri.fsPath);
    const uri = vscode.Uri.joinPath(folder().uri, name), resolved = await fs.realpath(uri.fsPath);
    const relative = paths.relative(root, resolved);
    if (relative === '..' || relative.startsWith('..' + paths.sep) || paths.isAbsolute(relative)) throw new Error('Файл выходит из папки проекта: ' + name);
    return vscode.workspace.openTextDocument(uri);
  }
  async function filesMatch(selected) {
    const current = await client.read();
    if (!Array.isArray(selected) || !selected.length) throw new Error('Укажите явный список файлов программы.');
    for (const name of selected) {
      if (!Object.hasOwn(current.files, name)) throw new Error('Сначала сохраните ' + name + ' командой APS.');
      const metadata = current.files[name];
      const document = await projectDocument(name);
      const blob = gitBlob(document.getText());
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
      for (const name of files) {
        const document = await projectDocument(name);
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
    output.appendLine('Черновик проекта сохранён');
    // A lost response must not overwrite subsequent edits in any file.
    const documents = [];
    for (const [name, text] of Object.entries(pending.changes)) {
      const document = await vscode.workspace.openTextDocument(vscode.Uri.joinPath(folder().uri, name));
      if (document.getText() !== text) throw new Error('Восстановлена предыдущая правка проекта; сохраните текущий текст отдельной командой.');
      documents.push(document);
    }
    for (const document of documents)
      if (document.isDirty && !(await document.save())) throw new Error('Сервер сохранил черновик, но локальный файл не записан.');
    await syncSavedFiles(result, pending.changes);
    output.appendLine('Файлы проекта сохранены');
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
    output.appendLine('Сохранён файл ' + pending.path);
    if (pending.path !== path || pending.text !== editor.document.getText()) throw new Error('Восстановлена предыдущая правка; сохраните текущий текст отдельной командой.');
    if (editor.document.isDirty && !(await editor.document.save())) throw new Error('Сервер сохранил черновик, но локальный файл не записан.');
    await syncSavedFiles(result, { [pending.path]: pending.text });
  }
  async function syncSavedFiles(receipt, changes) {
    if (!receipt.synchronized_files?.length) return;
    const revision = await client.revision(receipt.code_commit);
    const drafts = await syncGitFiles(revision, receipt.synchronized_files, changes);
    if (drafts.length) throw new Error('Файлы сохранены в Git. Сравните локальные правки с принятым содержимым: ' + drafts.join(', '));
  }
  async function syncGitFiles(revision, paths, submitted = {}) {
    const edits = new vscode.WorkspaceEdit(), updates = [], drafts = [];
    for (const path of paths) {
      const change = revision.changes.find(row => row.path === path);
      const before = Object.hasOwn(submitted, path) ? submitted[path] : change?.before === false ? null : (await client.file(path, revision.parent)).text;
      const { text } = await client.file(path, revision.commit);
      let document;
      try { document = await projectDocument(path); }
      catch (error) {
        if (error.code !== 'ENOENT') throw error;
        if (before === null && path === 'aps-project.json') {
          try { await require('node:fs/promises').writeFile(vscode.Uri.joinPath(folder().uri, path).fsPath, text, { flag: 'wx' }); continue; }
          catch (creation) { if (creation.code !== 'EEXIST') throw creation; }
        }
        drafts.push(path); continue;
      }
      if (document.getText() === text) {
        if (document.isDirty && (!(await document.save()) || document.getText() !== text)) drafts.push(path);
        continue;
      }
      if (document.isDirty || document.getText() !== before) { drafts.push(path); continue; }
      updates.push({ document, version: document.version, text, path });
      edits.replace(document.uri, new vscode.Range(document.positionAt(0), document.positionAt(before.length)), text);
    }
    if (!updates.length) return drafts;
    if (updates.some(row => row.document.version !== row.version) || !(await vscode.workspace.applyEdit(edits)))
      return [...drafts, ...updates.map(row => row.path)];
    for (const { document, text, path } of updates) {
      if (document.getText() !== text || !(await document.save()) || document.getText() !== text) drafts.push(path);
    }
    return drafts;
  }
  function register(id, command) {
    context.subscriptions.push(vscode.commands.registerCommand(id, async (...args) => {
      if (busy) { void vscode.window.showInformationMessage('Дождитесь завершения текущей команды APS.'); return; }
      busy = true; setStatus();
      try { await command(...args); }
      catch (error) {
        if (['invalid', 'conflict', 'rejected'].includes(error.receipt?.status)) {
          if (id === 'aps.save' || id === 'aps.validate' || id === 'aps.apply') await retain('aps.pendingEdit', undefined);
          if (id === 'aps.validate' || id === 'aps.apply') await retain('aps.pendingProjection', undefined);
          if (id === 'aps.apply') await retain('aps.pendingApply', undefined);
          if (id === 'aps.mergeGraph') await retain('aps.pendingMergeApply', undefined);
          if (id === 'aps.adoptPreparation') await retain('aps.pendingPreparationApply', undefined);
        }
        const errorName = String(error.receipt?.code ?? '').replace(/^[0-9]{4}_/, '');
        if (id === 'aps.runGraph' && (error.status === 422 || ['WORKSPACE_UNAPPLIED', 'WORKSPACE_CONFLICT',
            'INPUT_INVALID', 'COMPUTE_BUDGET_INVALID', 'RESOURCE_CAPACITY_EXCEEDED', 'ENVIRONMENT_INVALID',
            'ENVIRONMENT_NOT_FOUND', 'ENVIRONMENT_DISABLED'].includes(errorName))) {
          await retain('aps.pendingRun', undefined);
        }
        if (error.status >= 400 && error.status < 500) {
          if (id === 'aps.shareSelection') await retain('aps.pendingSelection', undefined);
          if (id === 'aps.compareGraph') await retain('aps.pendingMergePreview', undefined);
          if (id === 'aps.previewPreparation') await retain('aps.pendingPreparationPreview', undefined);
          if (['aps.applyScript', 'aps.applyGenerator', 'aps.runAnalysis'].includes(id)) await retain('aps.pendingScriptApply', undefined);
          if (id === 'aps.runScript' || id === 'aps.runAnalysis') await retain('aps.pendingScriptRun', undefined);
        }
        // Tokens, request headers and source text never go into the output log.
        const message = errorName === 'LAUNCH_ENVIRONMENT_REQUIRED' && (id === 'aps.runAnalysis' || id === 'aps.runScript')
          ? 'Укажите окружение с образом в run.json и выполните «APS: Запустить принятую программу».'
          : error.status === 409 && ['aps.publishInput','aps.getInput','aps.runAnalysis'].includes(id)
            ? 'Данные проекта изменились. Проверьте локальные изменения и получите файл снова.'
          : error.status === 409 ? 'Конфликт APS: текст сохранён. Используйте «Обновить базу и показать различия».'
          : readableName(error.message, 'Ошибка APS');
        output.appendLine(readableName(error.receipt?.code || message, 'Ошибка APS')); output.show(true);
        void vscode.window.showErrorMessage(message);
      } finally { busy = false; setStatus(); }
    }));
  }
  register('aps.connect', async () => {
    if (!folder()) throw new Error('Сначала откройте папку проекта.');
    const text = await vscode.window.showInputBox({
      prompt: 'Вставьте подключение редактора из APS', password: true, ignoreFocusOut: true,
    });
    if (!text) return;
    const candidate = createClient(connectionFromText(text)), opened = await candidate.read();
    await context.secrets.store(key(), JSON.stringify(candidate.value));
    client = candidate; state = opened; setStatus();
    void vscode.window.showInformationMessage('APS подключён. ' + readableName(state.branch_id,'Рабочая ветвь'));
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
  register('aps.openSelection', async () => {
    await connected();
    const { selection, current } = await client.request('/selection');
    if (!selection) throw new Error('Выберите блок в проекции исходника и передайте его участок в IDE.');
    if (!current) throw new Error('После передачи выделения изменился файл или проект. Передайте выделение повторно.');
    const checked = await filesMatch([selection.file]);
    if (checked.head_commit !== selection.code_commit || checked.current_project_revision !== selection.revision)
      throw new Error('Рабочая область изменилась.');
    const document = await vscode.workspace.openTextDocument(vscode.Uri.joinPath(folder().uri, selection.file));
    if (document.isDirty || require('node:crypto').createHash('sha256').update(document.getText()).digest('hex') !== selection.sha256)
      throw new Error('Текст в редакторе отличается от переданного текста.');
    const point = value => new vscode.Position(value.line, value.character);
    await vscode.window.showTextDocument(document, { selection: new vscode.Selection(point(selection.range.start), point(selection.range.end)) });
  });
  register('aps.shareSelection', async () => {
    await connected();
    let pending = retained('aps.pendingSelection');
    if (!pending) {
      const editor = vscode.window.activeTextEditor;
      if (!editor) throw new Error('Выберите файл в рабочей области.');
      const path = documentPath(editor.document), selection = editor.selection;
      const point = value => ({ line: value.line, character: value.character });
      const range = { start: point(selection.start), end: point(selection.end) };
      const sha256 = require('node:crypto').createHash('sha256').update(editor.document.getText()).digest('hex');
      const current = await filesMatch([path]);
      pending = { body: { version: current.version, base_revision: current.current_project_revision, path, sha256, range }, key: randomUUID() };
      await retain('aps.pendingSelection', pending);
    }
    const receipt = await client.shareSelection(pending.body, pending.key);
    await retain('aps.pendingSelection', undefined);
    output.appendLine('Выделение передано в APS: ' + receipt.selection.file);
    void vscode.window.showInformationMessage('Файл и диапазон доступны в панели «Агент».');
  });
  function comparison(path, text) {
    const uri = vscode.Uri.parse('aps-compare:/' + randomUUID() + '/' + path);
    comparisons.set(uri.toString(), text);
    return uri;
  }
  const merging = require('./merge.cjs').createMergeWorkflow({ vscode, context, connected, saveProjection,
    getState: () => state, setState: value => { state = value; validation = undefined; setStatus(); }, retained, retain, output, comparison });
  register('aps.compareGraph', merging.compare);
  register('aps.mergeGraph', merging.apply);
  register('aps.refresh', async () => {
    await connected();
    if (retained('aps.pendingRun') || retained('aps.pendingApply') || retained('aps.pendingEdit') || retained('aps.pendingProjection') || retained('aps.pendingScriptApply') || retained('aps.pendingScriptRun') || retained('aps.pendingMergePreview') || retained('aps.pendingMergeApply') || retained('aps.pendingPreparationPreview') || retained('aps.pendingPreparationApply'))
      throw new Error('Сначала повторите неподтверждённую команду с сохранённым ключом.');
    const current = await client.read();
    const selected = current.project_manifest ? require('./project.cjs').projectFiles((await client.file(current.project_manifest)).text).files : ['workflow.py'];
    for (const path of selected) {
      const remote = await client.file(path), uri = comparison(path, remote.text);
      await vscode.commands.executeCommand('vscode.diff', uri, vscode.Uri.joinPath(folder().uri, path), 'APS: сравнить с файлом ' + path);
    }
    state = { ...current, base_revision: current.current_project_revision }; validation = undefined; setStatus();
    output.appendLine('База обновлена; локальный текст сохранён. Следующая команда применит явную новую правку.');
  });
  register('aps.validate', async () => {
    await saveProjection(); validation = await client.validate(state, await bindings());
    output.appendLine('Вычисления проверены.');
    if (validation.opaque_ranges.length) output.appendLine('Запуск выполнит только выбранный участок программы.');
    output.show(true);
  });
  register('aps.apply', async () => {
    await connected();
    let pending = retained('aps.pendingApply');
    if (!pending) {
      await saveProjection(); validation = await client.validate(state, await bindings());
      const current = await client.read();
      if (current.active_workflow && current.active_workflow !== validation.entity.name)
        throw new Error('Ветка уже содержит схему вычислений. Сравните с принятым кодом и сохраните прежнее имя программы.');
      pending = { state, graphName: validation.entity.name, bindings: validation.bindings ?? await bindings(), scope: validation.scope,
        source_hash: validation.projection_hash ?? validation.source_hash, key: randomUUID() };
      await retain('aps.pendingApply', pending);
    }
    const result = await client.apply(pending.state, pending.graphName, pending.bindings, pending.key);
    const current = await client.read();
    if (current.version !== result.workspace_version || current.applied_revision !== result.revision) {
      await retain('aps.pendingApply', undefined);
      throw new Error('После применения рабочая область изменилась. Откройте сравнение с сервером перед следующей правкой.');
    }
    let drafts = [];
    if (current.head_commit !== pending.state.head_commit) {
      const revision = await client.revision(current.head_commit);
      if (revision.parent !== pending.state.head_commit) throw new Error('История файлов изменилась. Сравните личную копию с серверной.');
      drafts = await syncGitFiles(revision, revision.changes.map(row => row.path));
    }
    state = current;
    validation = undefined;
    await retain('aps.pendingApply', undefined);
    setStatus(); output.appendLine('Изменения сохранены'); output.show(true);
    if (drafts.length) throw new Error('Вычисления приняты. Сравните локальные правки в файлах ' + drafts.join(', ') + ' с принятыми файлами.');
    if (pending.scope === 'selected_function_region') output.appendLine('Запуск выполнит только выбранный участок. Функции подготовки мира, целей и анализа остаются в исходнике.');
  });
  register('aps.runGraph', async () => {
    await connected();
    let pending = retained('aps.pendingRun');
    if (!pending) {
      validation = await client.validate(state, await bindings());
      const current = await filesMatch(validation.source_files ?? ['workflow.py']);
      if (current.version !== state.version || current.head_commit !== validation.code_commit ||
          (validation.projection_hash ?? validation.source_hash) !== current.applied_source_hash)
        throw new Error('Сначала сохраните файл и примените вычисления.');
      const { graph = {} } = await configuration('run.json', true);
      if (!graph || typeof graph !== 'object' || Array.isArray(graph) ||
          Object.keys(graph).some(key => !['budget', 'environment'].includes(key)))
        throw new Error('В поле graph файла run.json укажите budget или environment.');
      pending = { version: state.version, bindings: validation.bindings ?? await bindings(),
        budget: graph.budget ?? null, environment: graph.environment ?? null, key: randomUUID() };
    }
    await retain('aps.pendingRun', pending);
    const result = await client.run({ version: pending.version }, pending.bindings, pending.budget, pending.environment, pending.key);
    await retain('aps.lastJob', result.job_id);
    await retain('aps.pendingRun', undefined);
    output.appendLine('Задание принято в очередь'); output.show(true);
  });
  const dirtyFile = local => vscode.workspace.textDocuments.some(doc =>
    doc.isDirty && doc.uri.fsPath === vscode.Uri.joinPath(folder().uri, local).fsPath);
  async function receive(row) {
    const key = 'aps.input:' + row.filename;
    await require('./project.cjs').receiveInput(client, folder().uri.fsPath, row, dirtyFile, retained(key)?.local);
    await retain(key, { server: row.reference.sha256, local: row.reference.sha256 });
  }
  register('aps.getInput', async () => {
    const row = await require('./project.cjs').pickInput(vscode.window, await connected());
    if (!row) return;
    await receive(row);
    void vscode.window.showInformationMessage('Файл сохранён в папке inputs.');
  });
  register('aps.publishInput', async () => {
    await connected();
    const files = await vscode.workspace.findFiles(new vscode.RelativePattern(folder(), '{inputs,outputs}/**/*'), null);
    if (!files.length) throw Error('Поместите файл в папку inputs или outputs проекта.');
    const choices = files.map(document => vscode.workspace.asRelativePath(document, false));
    const item = await vscode.window.showQuickPick(choices.map(local => ({ label: require('./project.cjs').inputTitle(local), local })),
      { placeHolder: 'Файл для публикации', ignoreFocusOut: true });
    if (!item) return;
    const key = 'aps.input:' + item.local.slice(item.local.indexOf('/') + 1);
    const sha = await require('./project.cjs').publishInput(client, folder().uri.fsPath, item.local, retained(key)?.server,
      dirtyFile, async () => await vscode.window.showWarningMessage('Заменить файл во входах проекта?', { modal: true }, 'Заменить') === 'Заменить');
    if (sha) {
      await retain(key, { server: sha, local: item.local.startsWith('inputs/') ? sha : retained(key)?.local });
      void vscode.window.showInformationMessage('Входной файл опубликован.');
    }
  });
  async function applyProgram(mode) {
    await connected();
    const analysis = mode === 'analysis';
    let pending = retained('aps.pendingScriptApply');
    if (!pending) {
      let config, generatorObject, expected, name;
      if (mode === 'generator') {
        generatorObject = await vscode.window.showInputBox({ prompt: 'Имя подготовленного объекта проекта', ignoreFocusOut: true });
        if (!generatorObject) return;
        const workspace = await client.read();
        expected = await client.generator(generatorObject, workspace.current_project_revision);
        config = expected.configuration;
      } else if (analysis) {
        expected = await client.read();
        const script = await require('./project.cjs').analysisScript(vscode.window, client, expected, receive);
        if (!script) return;
        config = script.configuration;
        expected.base_revision = expected.current_project_revision;
        name = 'Анализ ' + script.title + ' ' + new Date().toISOString().slice(0, 19).replace('T', ' ') + ' UTC';
      } else {
        await saveDocument();
        config = await configuration('script.json');
        expected = state;
      }
      const current = await filesMatch(config.files);
      if (current.version !== expected.version || ((generatorObject || analysis) && expected.base_revision !== current.current_project_revision))
        throw new Error('Файлы или ветвь изменились во время выбора. Повторите команду.');
      if (!name) name = await vscode.window.showInputBox({ prompt: 'Название программы', value: 'program_' + Date.now(), ignoreFocusOut: true });
      if (!name) return;
      pending = { state: { version: current.version, base_revision: expected.base_revision },
        generatorObject, analysis, name, configuration: config, key: randomUUID() };
      await retain('aps.pendingScriptApply', pending);
    } else if (Boolean(pending.generatorObject) !== (mode === 'generator') || Boolean(pending.analysis) !== analysis) {
      throw new Error('Сначала повторите прежнюю команду закрепления программы.');
    }
    const result = await client.applyScript(pending.state, pending.name, pending.configuration, pending.key);
    await retain('aps.acceptedScript', { ...result, configuration: pending.configuration, generatorObject: pending.generatorObject, analysis });
    state = { ...state, version: result.workspace_version, base_revision: result.revision };
    await retain('aps.pendingScriptApply', undefined);
    setStatus(); output.appendLine('Принята программа ' + readableName(result.definition_name, 'анализа')); output.show(true);
    return true;
  }
  register('aps.applyScript', () => applyProgram('script'));
  register('aps.applyGenerator', () => applyProgram('generator'));
  register('aps.runAnalysis', async () => {
    await connected();
    const pending = retained('aps.pendingScriptRun');
    if (pending && !pending.analysis) throw new Error('Повторите команду «APS: Запустить принятую программу».');
    if (pending || await applyProgram('analysis')) await runProgram();
  });
  register('aps.runScript', runProgram);
  async function runProgram() {
    await connected();
    let pending = retained('aps.pendingScriptRun');
    if (!pending) {
      const accepted = retained('aps.acceptedScript');
      if (!accepted) throw new Error('Сначала примените программу.');
      if (!accepted.generatorObject && !accepted.analysis) {
        const manifest = await configuration('script.json');
        if (JSON.stringify(manifest) !== JSON.stringify(accepted.configuration)) throw new Error('Примените изменения script.json перед новым запуском.');
      }
      const current = await filesMatch(Object.keys(accepted.code_files)), options = await configuration('run.json', accepted.analysis);
      if ((!accepted.analysis || options.environment != null) && (!options.environment?.id || !Number.isInteger(options.environment.revision)))
        throw new Error('В run.json выберите утверждённое окружение с образом.');
      pending = { version: current.version, script: accepted.script_request, budget: options.budget ?? null,
        environment: options.environment ?? null, analysis: accepted.analysis, key: randomUUID() };
      await retain('aps.pendingScriptRun', pending);
    }
    const result = await client.runScript(pending.version, pending.script, pending.budget, pending.environment, pending.key);
    await retain('aps.lastJob', result.job_id);
    await retain('aps.pendingScriptRun', undefined);
    output.appendLine('Скрипт принят в очередь'); output.show(true);
  }
  register('aps.result', async () => {
    await connected();
    let id = retained('aps.lastJob');
    if (!id) {
      const jobs = (await client.jobs()).jobs;
      const chosen = await vscode.window.showQuickPick(jobs.map((job, i) => ({ label: 'Задание ' + (i + 1), description: job.status, id: job.id })), { placeHolder: 'Задание рабочей области' });
      id = chosen?.id;
    }
    if (!id) return;
    const job = await client.job(id);
    const value = job.status === 'COMPLETE' ? await client.job(id, true) : job;
    const report = Object.hasOwn(value, 'analysis_report') ? value.analysis_report : value;
    const document = await vscode.workspace.openTextDocument({ language: 'json', content: shownJson(report) });
    await vscode.window.showTextDocument(document);
  });
  register('aps.previewPreparation', async () => {
    await connected();
    let pending = retained('aps.pendingPreparationPreview');
    if (!pending) {
      const jobs = (await client.jobs()).jobs.filter(row => row.status === 'COMPLETE');
      if (!jobs.length) throw new Error('В этой рабочей области пока нет завершённых заданий.');
      const choices = jobs.map((row, i) => ({
        label: row.id === retained('aps.lastJob') ? 'Последний запуск' : 'Запуск ' + (i + 1),
        description: row.created_at ? new Date(row.created_at).toLocaleString() : row.operation,
        id: row.id,
      }));
      const job = (await vscode.window.showQuickPick(choices, { placeHolder: 'Завершённое задание подготовки' }))?.id;
      if (!job) return;
      const result = await client.job(job, true);
      const declared = result.result?.data?.outputs;
      const outputs = (Array.isArray(declared) ? declared : []).filter(name => result.result.artifacts?.[name]?.media_type === 'application/json');
      if (!outputs.length) throw new Error('У задания нет объявленного JSON-выхода.');
      const outputName = outputs.length === 1 ? outputs[0] : (await vscode.window.showQuickPick(outputs.map((name,i)=>({label:readableName(name,'Выход '+(i+1)),name})), { placeHolder: 'Выход со снимком конфигураций' }))?.name;
      if (!outputName) return;
      pending = { state: await client.read(), job, outputName, key: randomUUID() };
      await retain('aps.pendingPreparationPreview', pending);
    }
    const preview = await client.preparationPreview(pending.state, pending.job, pending.outputName, pending.key);
    const snapshot = await client.preparation(preview.request_id);
    const current = await filesMatch(Object.keys(snapshot.files));
    if (current.version !== preview.version) {
      await retain('aps.pendingPreparationPreview', undefined);
      throw new Error('Рабочая область изменилась; повторите проверку снимка.');
    }
    await retain('aps.preparedSnapshot', { preview, files: Object.keys(snapshot.files) });
    await retain('aps.pendingPreparationPreview', undefined);
    const document = await vscode.workspace.openTextDocument({ language: 'json', content: shownJson({
      producer: preview.producer, changes: preview.entities, configurations: snapshot.entities,
    }) });
    await vscode.window.showTextDocument(document);
    output.appendLine(preview.status === 'conflicted' ? 'Есть конфликт имён. Задайте новые имена в генераторе и подготовьте новый снимок.'
      : 'Снимок открыт для просмотра. Команда «Принять подготовленные мир и цели» проверит все конфигурации и сохранит их вместе.');
    output.show(true);
  });
  register('aps.adoptPreparation', async () => {
    await connected();
    let pending = retained('aps.pendingPreparationApply');
    if (!pending) {
      const selected = retained('aps.preparedSnapshot');
      if (!selected) throw new Error('Сначала проверьте подготовленный снимок.');
      if (selected.preview.status === 'conflicted') throw new Error('Исправьте конфликты имён в генераторе и подготовьте новый снимок.');
      const current = await filesMatch(selected.files);
      if (current.version !== selected.preview.version) throw new Error('Рабочая область изменилась; повторите проверку снимка.');
      pending = { preview: selected.preview.request_id, version: selected.preview.version, key: randomUUID() };
      await retain('aps.pendingPreparationApply', pending);
    }
    const accepted = await client.adoptPreparation(pending.preview, pending.version, pending.key);
    state = await client.read(); validation = undefined;
    await retain('aps.pendingPreparationApply', undefined); await retain('aps.preparedSnapshot', undefined);
    setStatus(); output.appendLine('Подготовленные конфигурации приняты: ' + accepted.objects.join(', '));
    output.appendLine('Принятие снимка не переписывает генератор и не является научной проверкой.'); output.show(true);
  });
  register('aps.selectNode', async () => {
    await connected();
    if (!validation) validation = await client.validate(state, await bindings());
    const blocks = Object.keys(validation.source_map).map((id,i)=>({label:readableName(id,'Блок '+(i+1)),id}));
    const id = (await vscode.window.showQuickPick(blocks, { placeHolder: 'Блок вычислений' }))?.id;
    if (!id) return;
    const uri = vscode.Uri.joinPath(folder().uri, validation.source_map[id].path ?? validation.source_path ?? 'workflow.py');
    const document = await vscode.workspace.openTextDocument(uri);
    const text = document.getText(), hash = require('node:crypto').createHash('sha256').update(text).digest('hex');
    if (hash !== validation.source_hash) throw new Error('Исходник блока изменился. Повторите проверку вычислений.');
    const span = validation.source_map[id], lines = text.split('\n');
    const position = ([line, column]) => new vscode.Position(line - 1, Array.from(lines[line - 1]).slice(0, column).join('').length);
    const selection = new vscode.Selection(position(span.start), position(span.end));
    await vscode.window.showTextDocument(document, { selection });
  });
  register('aps.disconnect', async () => {
    if (client) { try { await client.request('/disconnect', {}); } catch { /* Local deletion also works after expiration. */ } }
    await context.secrets.delete(key()); client = state = validation = undefined; setStatus();
  });
  installPreview(vscode, context, {
    session: () => client && state ? { client, state } : undefined,
    current: previous => state === previous,
    busy: () => busy,
    path: documentPath,
    document: projectDocument,
    compare: (path, local, text) => vscode.commands.executeCommand('vscode.diff', comparison(path, text), local, 'Изменение из конструктора, ' + path),
    renew: connected,
    async advance(details, overlays) {
      if (busy) return;
      busy = true;
      setStatus();
      try {
        await connected();
        const current = await client.read();
        if (current.head_commit !== state.head_commit || current.base_revision !== state.base_revision) {
          state = current;
          validation = undefined;
          return;
        }
        if (!details.accepted_graph || current.current_project_revision !== details.current_revision) return;
        const preview = await client.mergePreview(current, details.accepted_graph, details.current_revision);
        const entries = Object.entries(preview.files ?? {});
        if (preview.status !== 'ready' || entries.some(([, file]) => file.deleted || file.conflict)) return;
        const updates = [];
        for (const [path] of entries.filter(([, file]) => file.changed)) {
          const doc = await projectDocument(path), overlay = overlays.get(path), text = doc.getText();
          const known = current.files[path]?.git_blob;
          const untouched = !doc.isDirty && gitBlob(text) === known;
          const projected = overlay && text === overlay.text && gitBlob(overlay.original) === known;
          if (!untouched && !projected) {
            void vscode.window.showInformationMessage('В ' + path + ' есть личная правка. Сравните её с принятым кодом вычислений.');
            return;
          }
          const file = await client.mergeFile(preview.request_id, path);
          if (file.conflict || typeof file.merged !== 'string' || typeof file.local !== 'string' || gitBlob(file.local) !== known) return;
          updates.push({ path, doc, version: doc.version, text: file.merged });
        }
        if (updates.some(item => item.doc.version !== item.version)) return;
        const result = await client.mergeApply(preview.request_id, current.version, {});
        if (result.status !== 'merged') return;
        const fresh = await client.read();
        if (fresh.head_commit !== result.code_commit) return;
        const edits = new vscode.WorkspaceEdit();
        const clean = updates.filter(item => item.doc.version === item.version);
        for (const { doc, text } of clean) {
          if (doc.getText() === text) continue;
          const diff = replacement(doc.getText(), text);
          edits.replace(doc.uri, new vscode.Range(doc.positionAt(diff.start), doc.positionAt(diff.end)), diff.text);
        }
        if (clean.length && await vscode.workspace.applyEdit(edits)) {
          for (const { doc, text } of clean) if (doc.getText() === text && doc.isDirty) await doc.save();
        }
        state = fresh;
        validation = undefined;
      } finally { busy = false; setStatus(); }
    },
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
        const message = error.message + (known.has(reason) ? ', ' + reason : '');
        output.appendLine(message);
        void vscode.window.showErrorMessage(readableName(message,'Ошибка APS'));
      } finally { busy = false; setStatus(); }
    })();
  }
}

module.exports = { activate };
