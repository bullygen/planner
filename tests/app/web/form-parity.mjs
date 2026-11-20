import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createPrecompiledValidator } from '../../../src/app/web/node_modules/@rjsf/validator-ajv8/lib/index.js';
import loaders from '../../../src/app/web/generated/validators.ts';

const { cases } = JSON.parse(await readFile(process.argv[2], 'utf8'));
for (const item of cases) {
  const { schema, functions } = (await loaders[item.id]()).default;
  const validator = createPrecompiledValidator(functions, schema);
  const result = validator.validateFormData(item.data, schema);
  assert.equal(result.errors.length, 0, item.id + ': ' + JSON.stringify(result.errors));
}
console.log(JSON.stringify({ status: 'PASS', schemas: cases.map(item => item.id) }));
