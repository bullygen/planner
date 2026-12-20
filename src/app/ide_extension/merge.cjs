'use strict';

const { randomUUID } = require('node:crypto');

function createMergeWorkflow({ vscode, context, connected, saveProjection, getState, setState, retained, retain, output, comparison }) {
  const folder = () => vscode.workspace.workspaceFolders[0].uri;
  function safePath(name) {
    if (typeof name !== 'string' || Buffer.byteLength(name) > 240 || /[\\\x00-\x1f\x7f]/.test(name) || name.startsWith('-') ||
        name.split('/').some(part => !part || ['.', '..', '.git', '.aps'].includes(part.toLowerCase()))) throw new Error('2027_UI_IDE_MERGE_PATH_INVALID: Некорректный путь сравнения.');
    return name;
  }
  async function local(path) {
    const uri = vscode.Uri.joinPath(folder(), safePath(path));
    const fs = require('node:fs/promises'), paths = require('node:path');
    const root = await fs.realpath(folder().fsPath);
    try {
      const resolved = await fs.realpath(uri.fsPath), relative = paths.relative(root, resolved);
      if (relative === '..' || relative.startsWith('..' + paths.sep) || paths.isAbsolute(relative)) throw new Error('1656_WORKSPACE_PATH_INVALID: Файл выходит из рабочей области.');
      const document = await vscode.workspace.openTextDocument(uri);
      return { uri, document, text: document.getText(), version: document.version };
    } catch (error) {
      if (error.code !== 'ENOENT' && error.code !== 'FileNotFound') throw error;
      // Creation is limited to a known parent in this workspace.
      let parent = paths.dirname(uri.fsPath);
      while (true) {
        try {
          const resolved = await fs.realpath(parent), relative = paths.relative(root, resolved);
          if (relative === '..' || relative.startsWith('..' + paths.sep) || paths.isAbsolute(relative)) throw new Error('1656_WORKSPACE_PATH_INVALID: Каталог выходит из рабочей области.');
          break;
        } catch (problem) {
          if (problem.code !== 'ENOENT') throw problem;
          const next = paths.dirname(parent); if (next === parent) throw problem; parent = next;
        }
      }
      return { uri, text: null };
    }
  }
  async function compare() {
    const client = await connected();
    if (retained('aps.pendingMergeApply')) throw new Error('2036_UI_IDE_PENDING_MERGE: Сначала повторите применение неподтверждённого слияния.');
    let pending = retained('aps.pendingMergePreview');
    if (!pending) {
      await saveProjection();
      const current = await client.read();
      const graph = current.active_workflow === undefined ? current.graph_name : current.active_workflow;
      if (!graph) throw new Error('2052_UI_IDE_SAVED_GRAPH_MISSING: В ветви пока нет сохранённых вычислений.');
      pending = { state: getState(), graph, revision: current.current_project_revision, key: randomUUID() };
      await retain('aps.pendingMergePreview', pending);
    }
    const preview = await client.mergePreview(pending.state, pending.graph, pending.revision, pending.key);
    if (!/^[a-f0-9]{32}$/.test(preview.request_id) || !context.storageUri) throw new Error('2033_UI_IDE_MERGE_STORAGE_UNAVAILABLE: Нет приватного каталога сравнения IDE.');
    const staged = {};
    for (const [path, status] of Object.entries(preview.files)) {
      safePath(path);
      const file = await client.mergeFile(preview.request_id, path), current = await local(path);
      if (current.text !== file.local || current.document?.isDirty) throw new Error('2032_UI_IDE_MERGE_SOURCE_CHANGED: Локальный файл ' + path + ' изменился. Сохраните его и повторите сравнение.');
      const target = vscode.Uri.joinPath(context.storageUri, 'source-merges', preview.request_id, path);
      const parent = vscode.Uri.joinPath(context.storageUri, 'source-merges', preview.request_id, ...path.split('/').slice(0, -1));
      await vscode.workspace.fs.createDirectory(parent);
      await vscode.workspace.fs.writeFile(target, Buffer.from(file.merged ?? ''));
      staged[path] = { uri: target.toString(), conflict: status.conflict, deleted: status.deleted };
      if (status.conflict && file.local !== null && file.incoming !== null && file.base !== null) {
        await vscode.commands.executeCommand('_open.mergeEditor', {
          base: comparison(path, file.base),
          input1: { uri: comparison(path, file.local), title: 'Личный код' },
          input2: { uri: comparison(path, file.incoming), title: 'Принятый код вычислений' }, output: target,
        });
      } else if (status.conflict || status.changed || file.local !== file.incoming) {
        const previous = status.changed || status.conflict ? file.local : file.incoming;
        await vscode.commands.executeCommand('vscode.diff', comparison(path, previous ?? ''), target,
          'APS: ' + path + (status.deleted ? ', предлагается удаление' : ', результат слияния'));
      }
    }
    await retain('aps.sourceMerge', { preview, staged });
    await retain('aps.pendingMergePreview', undefined);
    output.appendLine(preview.status === 'conflicted' ? 'Конфликты открыты в редакторе. Разрешите их в файлах результата, затем примените слияние.'
      : 'Сравнение готово. Проверьте изменения и выполните «APS: Применить объединённый код вычислений».');
    output.show(true);
  }
  async function apply() {
    const client = await connected();
    let pending = retained('aps.pendingMergeApply');
    if (!pending) {
      const selected = retained('aps.sourceMerge');
      if (!selected) throw new Error('2028_UI_IDE_MERGE_PREVIEW_REQUIRED: Сначала выполните «APS: Сравнить принятый и личный код вычислений».');
      const resolutions = {}, files = {};
      for (const [path, stage] of Object.entries(selected.staged)) {
        const source = await client.mergeFile(selected.preview.request_id, path), current = await local(path);
        if (current.text !== source.local || current.document?.isDirty) throw new Error('2032_UI_IDE_MERGE_SOURCE_CHANGED: После сравнения изменился ' + path + '. Сохраните черновик и повторите сравнение.');
        let merged = source.merged;
        if (stage.conflict) {
          const document = await vscode.workspace.openTextDocument(vscode.Uri.parse(stage.uri));
          merged = document.getText();
          if (/^(?:<<<<<<<|=======|\|\|\|\|\|\|\||>>>>>>>) /m.test(merged) || /^=======$/m.test(merged)) throw new Error('2026_UI_IDE_MERGE_MARKERS_REMAIN: В ' + path + ' остались маркеры конфликта.');
          if (source.incoming === null || source.local === null) {
            const choice = await vscode.window.showQuickPick(['Сохранить текст результата', 'Удалить файл'], { placeHolder: path + ': разрешение конфликта удаления' });
            if (!choice) return;
            if (choice === 'Удалить файл') merged = null;
          }
          resolutions[path] = merged;
        }
        files[path] = { local: source.local, merged };
      }
      pending = { id: selected.preview.request_id, version: selected.preview.version, resolutions, files, staged: selected.staged, key: randomUUID() };
      await retain('aps.pendingMergeApply', pending);
    }
    const result = pending.result ?? await client.mergeApply(pending.id, pending.version, pending.resolutions, pending.key);
    pending = { ...pending, result }; await retain('aps.pendingMergeApply', pending);
    const current = await client.read(); setState(current);
    if (current.version !== result.version || current.head_commit !== result.code_commit) {
      await retain('aps.pendingMergeApply', undefined);
      throw new Error('2031_UI_IDE_MERGE_SERVER_CHANGED: Слияние сохранено, но серверные файлы уже изменились. Локальный текст сохранён; обновите базу и повторите сравнение.');
    }
    for (const [path, text] of Object.entries(pending.resolutions)) {
      if (text === null) continue;
      const document = await vscode.workspace.openTextDocument(vscode.Uri.parse(pending.staged[path].uri));
      if (document.getText() !== text) {
        await retain('aps.pendingMergeApply', undefined);
        throw new Error('2029_UI_IDE_MERGE_RECEIPT_RECOVERED: Сервер сохранил прежнее разрешение конфликта. Новый текст результата оставлен в редакторе; сравните его с файлом на сервере.');
      }
    }
    const edits = new vscode.WorkspaceEdit(), documents = [], observed = [];
    for (const [path, file] of Object.entries(pending.files)) {
      const current = await local(path);
      if (current.text !== file.local && current.text !== file.merged || current.document?.isDirty) {
        await retain('aps.pendingMergeApply', undefined);
        throw new Error('2024_UI_IDE_MERGE_DRAFT_PRESERVED: Слияние сохранено на сервере. Новая локальная правка ' + path + ' оставлена без изменений; откройте сравнение с сервером.');
      }
      if (current.text === file.merged) continue;
      if (file.merged === null) {
        output.appendLine('Из принятого набора удалён ' + path + '; его локальная копия оставлена личным файлом.');
        continue;
      } else if (!current.document) {
        await vscode.workspace.fs.createDirectory(vscode.Uri.joinPath(folder(), ...path.split('/').slice(0, -1)));
        edits.createFile(current.uri, { overwrite: false });
        edits.insert(current.uri, new vscode.Position(0, 0), file.merged);
      } else {
        observed.push(current);
        edits.replace(current.uri, new vscode.Range(current.document.positionAt(0), current.document.positionAt(current.text.length)), file.merged);
      }
      if (file.merged !== null) documents.push([current.uri, file.merged]);
    }
    // VS Code applies versioned document edits. Rejected or later formatted
    // changes remain drafts and cannot pass the normal run/filesMatch fence.
    if (observed.some(row => row.document.version !== row.version || row.document.getText() !== row.text))
      throw new Error('2024_UI_IDE_MERGE_DRAFT_PRESERVED: Локальный документ изменился во время подготовки. Слияние сохранено на сервере; черновик не заменён.');
    if (!(await vscode.workspace.applyEdit(edits))) throw new Error('2025_UI_IDE_MERGE_EDIT_REJECTED: Сервер сохранил слияние; редактор отклонил локальную правку. Повторите команду для восстановления.');
    for (const [uri, expected] of documents) {
      const document = await vscode.workspace.openTextDocument(uri);
      if (document.getText() !== expected || document.isDirty && !(await document.save()) || document.getText() !== expected)
        throw new Error('2030_UI_IDE_MERGE_SAVE_CHANGED: Локальный результат изменился при сохранении. Серверный снимок сохранён, проверьте различия.');
    }
    await retain('aps.pendingMergeApply', undefined); await retain('aps.sourceMerge', undefined);
    output.appendLine(result.requires_apply ? 'Слияние сохранено в личном Git и файлах IDE. Проверьте код и примените вычисления перед запуском.'
      : 'Слияние сохранено. Файлы соответствуют принятому коду вычислений.');
    if (result.validation_code) output.appendLine('Черновик требует исправления: ' + result.validation_code);
    output.show(true);
  }
  return { compare, apply };
}

module.exports = { createMergeWorkflow };
