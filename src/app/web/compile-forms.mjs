// Official RJSF/Ajv compilation runs only in the bounded build process.
import { readFile, writeFile } from 'node:fs/promises';
import { compileSchemaValidatorsCode } from '@rjsf/validator-ajv8/compileSchemaValidators';

const snapshot = JSON.parse(await readFile('generated/schemas.json', 'utf8'));
const entries = [];
const unsupported = {};
function recursive(schema) {
  function visit(value, trail = []) {
    if (!value || typeof value !== 'object') return false;
    if (value.$ref?.startsWith('#/$defs/')) {
      const name = value.$ref.slice(8).replaceAll('~1', '/').replaceAll('~0', '~');
      if (trail.includes(name)) return true;
      return visit(schema.$defs?.[name], [...trail, name]);
    }
    return Object.entries(value).some(([key, child]) => key !== '$defs' && visit(child, trail));
  }
  return visit(schema);
}
let index = 0;
for (const [id, form] of Object.entries(snapshot.forms)) {
  const variable = 'form' + index++;
  if (form.unsupported_assertions?.length) {
    unsupported[id] = 'Unsupported schema assertions: ' + form.unsupported_assertions.join(', ');
    continue;
  }
  if (recursive(form.schema)) {
    unsupported[id] = 'Recursive schema requires JSON editing; MSB validation remains mandatory';
    continue;
  }
  console.log('Compiling ' + id);
  // The planner's Draft202012Validator uses formats as annotations (no
  // FormatChecker). Domain-specific checks still run in MSB on configure.
  const code = compileSchemaValidatorsCode(form.schema, { ajvOptionsOverrides: { validateFormats: false } });
  await writeFile('generated/' + variable + '.cjs', code);
  await writeFile('generated/' + variable + '.ts', `import * as functions from './${variable}.cjs';\nexport default { schema: ${JSON.stringify(form.schema)}, functions };\n`);
  entries.push(`${JSON.stringify(id)}: () => import('./${variable}.ts')`);
}
const solverField = snapshot.forms['operation:repair'].schema.properties.solver_method;
await writeFile('generated/validators.ts', 'export const solverField = ' + JSON.stringify(solverField) + ';\nexport default {\n' + entries.join(',\n') + '\n};\n');
await writeFile('generated/unsupported.json', JSON.stringify(unsupported, null, 2));
await writeFile('generated/commonjs.d.ts', "declare module '*.cjs';\n");
console.log(JSON.stringify({ compiled_forms: index - Object.keys(unsupported).length, unsupported }));
