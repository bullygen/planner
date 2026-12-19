'use strict';

function file(name) {
  if (typeof name !== 'string') throw new Error('Нужен относительный путь файла.');
  const parts = name.split('/');
  if (Buffer.byteLength(name) > 240 || /[\\\x00-\x1f\x7f]/.test(name) || name.startsWith('-') ||
      parts.some(part => !part || ['.', '..', '.git', '.aps'].includes(part.toLowerCase())))
    throw new Error('Недопустимый путь в проекте.');
  return name;
}

function workspaceFiles(state) {
  if (!state.project_manifest) {
    // An empty or unfinished main.py can be saved before its program parses.
    const primary = state.files?.['main.py'] && !state.files['workflow.py'] ? 'main.py' : 'workflow.py';
    return { primary, files: [primary] };
  }
  const files = state.project_files;
  const primary = state.project_primary || 'main.py';
  if (state.project_manifest !== 'main.py' || !Array.isArray(files) || files.length !== new Set(files).size
      || !files.includes('main.py') || !files.includes(primary) || !file(primary).endsWith('.py')
      || files.some(name => file(name).includes(':')))
    throw new Error('Проверьте функцию вычислений в main.py и имена файлов.');
  return { primary, files };
}

const fs = require('node:fs/promises');
const path = require('node:path');
const { constants } = require('node:fs');
const { createHash, randomUUID } = require('node:crypto');
const { distinctTitles, readableName, technicalField } = require('./presentation.cjs');

function inputTitle(name) {
  return name.split('/').map(part => part.split('.').map(word =>
    technicalField(word) ? 'Файл' : readableName(word, 'Файл')).join('.')).join('/');
}

async function pickInput(window, client) {
  let after = '';
  for (;;) {
    const page = await client.inputs(after);
    const items = distinctTitles(page.inputs.map(row => ({ title: inputTitle(row.filename), row })), 'Файл')
      .map(({ title, row }) => ({ label: title, row, description: row.reference.size_bytes + ' байт' }));
    if (page.next_after) items.push({ label: 'Ещё файлы', after: page.next_after });
    if (after) items.push({ label: 'К началу списка', after: '' });
    if (!items.length) throw Error('Сначала загрузите файл во входы проекта.');
    const pick = await window.showQuickPick(items, { placeHolder: 'Входной файл проекта', ignoreFocusOut: true });
    if (pick?.after === undefined) return pick?.row;
    after = pick.after;
  }
}

async function dataPath(root, local, dirty, create) {
  const parts = local.split('/');
  if (!['inputs', 'outputs'].includes(parts[0]) || parts.length < 2 || /[\\\0-\x1f\x7f]/.test(local) ||
      parts.some(v => !v || ['.', '..', '.git', '.aps'].includes(v.toLowerCase()) || /^[a-z]:/i.test(v)))
    throw Error('Укажите относительное имя файла в inputs или outputs.');
  let target = await fs.realpath(root);
  for (const dir of parts.slice(0, -1)) {
    target = path.join(target, dir);
    if (create) await fs.mkdir(target).catch(e => { if (e.code !== 'EEXIST') throw e; });
    if (!(await fs.lstat(target)).isDirectory()) throw Error('Путь должен состоять из обычных папок без ссылок.');
  }
  target = path.join(target, parts.at(-1));
  if (dirty(local)) throw Error('Сначала сохраните файл в редакторе.');
  const info = await fs.lstat(target).catch(e => { if (!create || e.code !== 'ENOENT') throw e; });
  if (info && !info.isFile()) throw Error('Выберите обычный файл без ссылок.');
  return target;
}

const openData = target => fs.open(target, constants.O_RDONLY | constants.O_NOFOLLOW);
async function checksum(file) {
  const hash = createHash('sha256');
  for await (const chunk of file.createReadStream({ start: 0, autoClose: false })) hash.update(chunk);
  return hash.digest('hex');
}

async function receiveInput(client, root, { filename, reference }, dirty, previous) {
  const local = 'inputs/' + filename;
  const target = await dataPath(root, local, dirty, true);
  async function localSum() {
    const file = await openData(target).catch(e => { if (e.code !== 'ENOENT') throw e; });
    if (!file) return;
    try { return await checksum(file); } finally { await file.close(); }
  }
  const existing = await localSum();
  if (existing === reference.sha256) return;
  const conflict = 'Сохраните локальные изменения под другим именем перед загрузкой.';
  if (existing && existing !== previous) throw Error(conflict);
  const temp = path.join(path.dirname(target), '.aps-' + randomUUID());
  const file = await fs.open(temp, 'wx', 0o600);
  try {
    const hash = createHash('sha256');
    let remaining = reference.size_bytes;
    for await (const chunk of await client.download(reference.sha256)) {
      remaining -= chunk.length;
      if (remaining < 0) throw Error('Превышено число заявленных байтов.');
      hash.update(chunk);
      await file.writeFile(chunk);
    }
    if (remaining !== 0 || hash.digest('hex') !== reference.sha256) throw Error('Содержимое файла изменилось.');
    await dataPath(root, local, dirty, true);
    if (!existing) await fs.link(temp, target);
    else if (await localSum() === existing) await fs.rename(temp, target);
    else throw Error(conflict);
  } finally {
    await file.close();
    await fs.rm(temp, { force: true });
  }
}

async function publishInput(client, root, local, previous, dirty, confirm) {
  const target = await dataPath(root, local, dirty, false);
  const filename = local.slice(local.indexOf('/') + 1);
  let after, current;
  do {
    const page = await client.inputs(after);
    current = page.inputs.find(r => r.filename === filename)?.reference.sha256;
    after = page.next_after;
  } while (after && !current);
  const file = await openData(target);
  try {
    const sha = await checksum(file);
    if (current === sha) return sha;
    if (current !== previous) throw Error('Файл в проекте изменился. Получите его перед заменой.');
    if (current && !await confirm()) return;
    if (dirty(local)) throw Error('Сначала сохраните файл в редакторе.');
    const size = (await file.stat()).size;
    const ref = await client.upload(filename, sha, size, file.createReadStream({ start: 0, autoClose: false }), previous);
    if (ref.sha256 !== sha || ref.size_bytes !== size) throw Error('Сервер получил другие данные.');
    return sha;
  } finally { await file.close(); }
}

async function analysisScript(window, client, workspace, receive) {
  const scripts = distinctTitles(Object.keys(workspace.files).filter(file => file.endsWith('.py'))
    .map(file => {
      const stem = file.slice(0, -3);
      return { title: technicalField(stem) ? 'Скрипт' : readableName(stem, 'Скрипт') + '.py', file };
    }), 'Скрипт');
  if (!scripts.length) throw new Error('Сохраните файл Python командой «APS: Сохранить файл на сервере».');
  const selected = await window.showQuickPick(scripts.map(({ title, file }) => ({ label: title, file })),
    { placeHolder: 'Файл анализа из проекта', ignoreFocusOut: true });
  if (!selected) return;
  const results = Object.create(null), inputs = Object.create(null), sizes = new Map();
  let projectBytes = 0;
  async function pick(job) {
    let offset = 0;
    for (;;) {
      const page = await client.scriptInputs(offset, job);
      if (!job) projectBytes = page.project_input_bytes ?? 0;
      const rows = job ? page.outputs : [...(page.manual_schedules ?? []), ...page.runs];
      const items = distinctTitles(rows, job ? 'Результат' : 'Расчёт').map(row => ({
        label: row.title, row, description: job ? readableName(row.description, '') :
          row.manual_schedule ? 'Ручная правка расписания' : (row.created_at ? new Date(row.created_at).toLocaleString() : ''),
      }));
      if (page.next_offset != null) items.push({ label: job ? 'Другие результаты' : 'Другие расчёты', next: page.next_offset });
      if (offset > 0) items.push({ label: 'К началу списка', next: 0 });
      if (!job) {
        const names = [...Object.keys(results), ...Object.keys(inputs)].map(inputTitle);
        if (names.length === 64) items.length = 0;
        else items.push({ label: 'Входной файл проекта', input: true });
        const start = { label: 'Запустить анализ', finish: true, description: names.join(', ') || 'Без входных результатов' };
        if (names.length) items.unshift(start);
        else items.push(start);
      }
      if (!items.length) throw new Error('В этом расчёте нет доступных результатов.');
      const choice = await window.showQuickPick(items, { title: selected.label, ignoreFocusOut: true,
        placeHolder: job ? 'Шаг расчёта или вариант L1' : 'Добавьте результат или запустите анализ', matchOnDescription: true });
      if (choice?.next == null) return choice;
      offset = choice.next;
    }
  }
  function validateInput(value) {
    if (!value.trim() || value !== value.trim() || /[\\/\x00-\x1f\x7f]|^-/.test(value) ||
        ['.', '..', '.aps', '.git'].includes(value.toLowerCase()) || Buffer.byteLength(value) > 240)
      return 'Укажите короткое имя без пути.';
    if (Object.hasOwn(results, value) || Object.hasOwn(inputs, value)) return 'Этот вход уже выбран. Укажите другое имя.';
  }
  for (;;) {
    const run = await pick();
    if (!run) return;
    if (run.finish) break;
    if (run.input) {
      const row = await pickInput(window, client);
      if (!row) continue;
      if (Object.hasOwn(results, row.filename)) throw Error('Имя файла уже занято результатом.');
      await receive(row);
      inputs[row.filename] = { filename: row.filename, sha256: row.reference.sha256 };
      sizes.set(row.filename, row.reference.size_bytes);
      continue;
    }
    const { job_id, revision, manual_schedule } = run.row;
    const output = manual_schedule ? run : await pick(job_id);
    if (!output) return;
    const reader = output.row.description === 'Файл' ? 'input_path' : 'read_result';
    const alias = await window.showInputBox({ title: manual_schedule ? run.label : run.label + ', ' + output.label, ignoreFocusOut: true,
      prompt: `Имя входа для ${reader} в Python`, value: 'опыт' + (Object.keys(results).length + 1), validateInput });
    if (!alias) return;
    const { step, variant } = output.row;
    results[alias] = manual_schedule ? { manual_schedule, revision } : { job_id, revision, step, variant };
    sizes.set(alias, output.row.size_bytes ?? 0);
  }
  const inputBytes = [...sizes.values()].reduce((total, size) => total + size, projectBytes);
  const configuration = { files: [selected.file], entrypoint: selected.file, inputs, results,
    outputs: { report: { path: 'report.json', media_type: 'application/json', max_bytes: 1024 ** 2, json_schema: true } },
    argv: [], environment: {}, seed: 42, network: 'none', log_bytes: 1024 ** 2,
    disk_bytes: Math.min(512 * 1024 ** 2, 32 * 1024 ** 2 + 3 * inputBytes) };
  return { configuration, title: selected.label };
}

module.exports = { workspaceFiles, analysisScript, receiveInput, publishInput, pickInput, inputTitle };
