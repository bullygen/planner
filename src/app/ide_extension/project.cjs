'use strict';

// Select explicit files only. Python parsing and all semantic checks belong
// to the server; opening or saving a project must not execute user builders.
function projectFiles(text) {
  const manifest = JSON.parse(text);
  if (manifest?.format_id !== 'aps-project-code-2.0' || !manifest.sections?.program)
    throw new Error('Нужен aps-project.json формата aps-project-code-2.0 с sections.program.');
  function file(name) {
    if (typeof name !== 'string') throw new Error('Нужен относительный путь файла.');
    const parts = name.split('/');
    if (Buffer.byteLength(name) > 240 || /[\\\x00-\x1f\x7f]/.test(name) || name.startsWith('-') ||
        parts.some(part => !part || ['.', '..', '.git', '.aps'].includes(part.toLowerCase())))
      throw new Error('Недопустимый путь в aps-project.json.');
    return name;
  }
  function path(symbol) {
    if (typeof symbol !== 'string' || !/^[^:]+\.py:[A-Za-z_]\w*$/.test(symbol))
      throw new Error('Символ manifest должен иметь вид relative/file.py:function.');
    return file(symbol.split(':')[0]);
  }
  const dependencies = manifest.dependencies ?? [];
  if (!Array.isArray(dependencies) || dependencies.length > 64 || dependencies.some(file => typeof file !== 'string')
      || new Set(dependencies).size !== dependencies.length)
    throw new Error('dependencies — список не более 64 Python-файлов.');
  const primary = path(manifest.sections.program.symbol);
  const generatorFiles = Object.values(manifest.generators ?? {}).flatMap(generator => {
    if (!Array.isArray(generator?.files) || generator.files.some(file => typeof file !== 'string'))
      throw new Error('files генератора должен быть списком Python-файлов.');
    const data = generator.data_files ?? [];
    if (!Array.isArray(data) || data.length > 64 || new Set(data).size !== data.length)
      throw new Error('data_files — список не более 64 разных текстовых файлов.');
    return [...generator.files.map(file => path(file + ':_generator')), ...data.map(name => {
      file(name);
      if (name.endsWith('.py') || name === 'aps-project.json') throw new Error('Python и manifest не являются data_files.');
      return name;
    })];
  });
  const worlds=Object.values(manifest.physical_worlds ?? {}).flatMap(stem=>{
    if(typeof stem!=='string' || !/^[A-Za-z][A-Za-z0-9_]*$/.test(stem))throw new Error('Проверьте имя файла мира.');
    return [stem+'.py',stem+'_inputs.json'];
  });
  const data=(manifest.data_files ?? []).map(name=>{
    if(!name.endsWith('.json') || name==='aps-project.json') throw new Error('Укажите отдельный файл данных проекта.');
    return file(name);
  });
  const files = [...new Set(['aps-project.json', path(manifest.entrypoint),
    ...Object.values(manifest.sections).map(section => path(section.symbol)),
    ...Object.values(manifest.parameters ?? {}).map(parameter => path(parameter.symbol)),
    ...dependencies.map(file => path(file + ':_dependency')), ...generatorFiles,...worlds,...data])];
  return { primary, files };
}

async function analysisScript(window, client, workspace) {
  const { distinctTitles, readableName, technicalField } = require('./presentation.cjs');
  const scripts = distinctTitles(Object.keys(workspace.files).filter(file => file.endsWith('.py'))
    .map(file => {
      const stem = file.slice(0, -3);
      return { title: technicalField(stem) ? 'Скрипт' : readableName(stem, 'Скрипт') + '.py', file };
    }), 'Скрипт');
  if (!scripts.length) throw new Error('Сохраните файл Python командой «APS: Сохранить файл на сервере».');
  const selected = await window.showQuickPick(scripts.map(({ title, file }) => ({ label: title, file })),
    { placeHolder: 'Файл анализа из проекта', ignoreFocusOut: true });
  if (!selected) return;
  const results = Object.create(null);
  async function pick(job) {
    let offset = 0;
    for (;;) {
      const page = await client.scriptInputs(offset, job);
      const rows = job ? page.outputs : page.runs;
      const items = distinctTitles(rows, job ? 'Результат' : 'Расчёт').map(row => ({
        label: row.title, row, description: job ? readableName(row.description, '') :
          (row.created_at ? new Date(row.created_at).toLocaleString() : ''),
      }));
      if (page.next_offset != null) items.push({ label: job ? 'Другие результаты' : 'Другие расчёты', next: page.next_offset });
      if (offset > 0) items.push({ label: 'К началу списка', next: 0 });
      if (!job) {
        const names = Object.keys(results).map((name, i) => readableName(name, 'Вход ' + (i + 1)));
        if (names.length === 64) items.length = 0;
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
    if (Object.hasOwn(results, value)) return 'Этот вход уже выбран. Укажите другое имя.';
  }
  for (;;) {
    const run = await pick();
    if (!run) return;
    if (run.finish) break;
    const { job_id, revision } = run.row;
    const output = await pick(job_id);
    if (!output) return;
    const alias = await window.showInputBox({ title: run.label + ', ' + output.label, ignoreFocusOut: true,
      prompt: 'Имя входа для read_result в Python', value: 'опыт' + (Object.keys(results).length + 1), validateInput });
    if (!alias) return;
    const { step, variant } = output.row;
    results[alias] = { job_id, revision, step, variant };
  }
  const configuration = { files: [selected.file], entrypoint: selected.file, inputs: {}, results,
    outputs: { report: { path: 'report.json', media_type: 'application/json', max_bytes: 1024 ** 2, json_schema: true } },
    argv: [], environment: {}, seed: 42, network: 'none', disk_bytes: 32 * 1024 ** 2, log_bytes: 1024 ** 2 };
  return { configuration, title: selected.label };
}

module.exports = { projectFiles, analysisScript };
