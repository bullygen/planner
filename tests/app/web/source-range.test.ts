import test from 'node:test';
import assert from 'node:assert/strict';
import { editorPoint } from '../../../src/app/web/src/workspace/source-range.ts';

test('convert LibCST source columns to positions in the actual IDE document', () => {
  assert.deepEqual(editorPoint(['# 😀я', ''], [1, 3]), { line: 0, character: 4 });
  assert.deepEqual(editorPoint(['# 😀я', ''], [2, 0]), { line: 1, character: 0 });
  for (const location of [[0, 1], [1, -1], [1, 5], [2, 0.5]]) assert.throws(() => editorPoint(['# 😀я'], location));
});
