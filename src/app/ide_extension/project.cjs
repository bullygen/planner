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

module.exports = { projectFiles };
