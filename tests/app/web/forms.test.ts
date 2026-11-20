import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { createPrecompiledValidator } from '../../../src/app/web/node_modules/@rjsf/validator-ajv8/lib/index.js';
import { retrieveSchema } from '../../../src/app/web/node_modules/@rjsf/utils/lib/index.js';
import loaders from '../../../src/app/web/generated/validators.ts';

const forms = JSON.parse(readFileSync(new URL('../../../src/app/web/generated/schemas.json', import.meta.url), 'utf8')).forms;

test('precompiled installed contracts validate and resolve without runtime code generation or mutation', async () => {
  // The browser enforces the same property with CSP. Do not install a permissive
  // fake validator just to render oneOf/anyOf, refs or optional parameters.
  const original = globalThis.Function;
  globalThis.Function = function () { throw new Error('Runtime code generation forbidden'); } as unknown as FunctionConstructor;
  try {
    for (const [id, load] of Object.entries(loaders)) {
      const { schema, functions } = (await load()).default;
      const validator = createPrecompiledValidator(functions, schema as any);
      const draft = structuredClone(forms[id].draft);
      validator.validateFormData(draft, schema as any);
      retrieveSchema(validator, schema as any, schema as any, draft);
      assert.deepEqual(draft, forms[id].draft, id);
    }
    const { schema, functions } = (await loaders['input:analysis_workflow']()).default;
    const validator = createPrecompiledValidator(functions, schema as any);
    const valid = { ...forms['input:analysis_workflow'].draft, name: 'explicit_processing' };
    assert.equal(validator.validateFormData(valid, schema as any).errors.length, 0);
    const invalid = { ...valid, steps: { analysis: { ...valid.steps.analysis, channels: [] } } };
    assert.ok(validator.validateFormData(invalid, schema as any).errors.some(error => error.name === 'minItems'));
  } finally { globalThis.Function = original; }
});
