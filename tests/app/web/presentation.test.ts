import test from 'node:test';
import assert from 'node:assert/strict';
import {readableName, shownJson} from '../../../src/app/web/src/presentation.ts';

test('display retains scientific values and removes technical fields from nested records',()=>{
  const text=shownJson({source:{version:2, fingerprint:'1234567890abcdef', passport_id:'laboratory-core',
    revision:'550e8400-e29b-41d4-a716-446655440000', sefd_jy:1000, source:'Каталог'}});
  assert.deepEqual(JSON.parse(text),{source:{sefd_jy:1000,source:'Каталог'}});
  assert.equal(readableName('Радиометр 550e8400-e29b-41d4-a716-446655440000'),'Радиометр');
  assert.equal(readableName('S02 (1.42 ГГц)'), 'S02 (1.42 ГГц)');
});
