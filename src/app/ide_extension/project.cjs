'use strict';

// Select explicit files only. Python parsing and all semantic checks belong
// to the server; opening or saving a project must not execute user builders.
function projectFiles(text) {
  const manifest = JSON.parse(text);
  if (manifest?.format_id !== 'aps-project-code-2.0' || !manifest.sections?.program)
    throw new Error('Нужен aps-project.json формата aps-project-code-2.0 с sections.program.');
  function path(symbol) {
    if (typeof symbol !== 'string' || !/^[^:]+\.py:[A-Za-z_]\w*$/.test(symbol))
      throw new Error('Символ manifest должен иметь вид relative/file.py:function.');
    const name = symbol.split(':')[0], parts = name.split('/');
    if (Buffer.byteLength(name) > 240 || /[\\\x00-\x1f\x7f]/.test(name) || name.startsWith('-') ||
        parts.some(part => !part || ['.', '..', '.git', '.aps'].includes(part.toLowerCase())))
      throw new Error('Недопустимый путь в aps-project.json.');
    return name;
  }
  const primary = path(manifest.sections.program.symbol);
  const files = [...new Set(['aps-project.json', path(manifest.entrypoint),
    ...Object.values(manifest.sections).map(section => path(section.symbol))])];
  return { primary, files };
}

module.exports = { projectFiles };
