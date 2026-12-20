import {diagnosticText} from '../../../ide_extension/presentation.cjs';
// LibCST reports one-based lines and Unicode columns; VS Code uses UTF-16 offsets.
export function editorPoint(lines: string[], [line, column]: number[]) {
  if (!Number.isInteger(line) || !Number.isInteger(column) || line < 1 || line > lines.length || column < 0)
    throw new Error(diagnosticText('2168_UI_SOURCE_POSITION_INVALID: Некорректная позиция в карте исходника.'));
  const row = Array.from(lines[line - 1]);
  if (column > row.length) throw new Error(diagnosticText('2163_UI_SOURCE_COLUMN_INVALID: Карта исходника ссылается за пределы строки.'));
  return { line: line - 1, character: row.slice(0, column).join('').length };
}
