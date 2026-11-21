// LibCST reports one-based lines and Unicode columns; VS Code uses UTF-16 offsets.
export function editorPoint(lines: string[], [line, column]: number[]) {
  if (!Number.isInteger(line) || !Number.isInteger(column) || line < 1 || line > lines.length || column < 0)
    throw new Error('Некорректная позиция в карте исходника.');
  const row = Array.from(lines[line - 1]);
  if (column > row.length) throw new Error('Карта исходника ссылается за пределы строки.');
  return { line: line - 1, character: row.slice(0, column).join('').length };
}
