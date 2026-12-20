import {diagnosticText} from '../../../ide_extension/presentation.cjs';
export type Execution = { argv: string[]; environment: Record<string, string>; inputs: Record<string, unknown>;
  seed: number; runtime_digest: string | null };
export type Fields = { argv: string; environment: string; inputs: string; seed: string };
type Field = keyof Execution;
const keys = ['argv', 'environment', 'inputs', 'seed', 'runtime_digest'] as const;
export const fieldNames: Record<Field, string> = { argv: 'Аргументы программы', environment: 'Переменные APS_USER',
  inputs: 'Входные файлы', seed: 'Seed подготовки', runtime_digest: 'Окружение' };

export function fields(value: Execution): Fields {
  return { argv: JSON.stringify(value.argv), environment: JSON.stringify(value.environment),
    inputs: JSON.stringify(value.inputs, null, 2), seed: String(value.seed) };
}

function normalized(text: string, key: Field): string {
  if (key === 'runtime_digest') return text;
  try {
    return JSON.stringify(JSON.parse(text), (_key, child) => child && typeof child === 'object' && !Array.isArray(child)
      ? Object.fromEntries(Object.keys(child).sort().map(name => [name, child[name]])) : child);
  } catch { return text; } // Keep incomplete JSON editable across a refresh.
}

export function mergeSettings(current: Execution, saved?: Fields, base?: Execution, selectedDigest?: string | null) {
  const server = { ...fields(current), runtime_digest: current.runtime_digest ?? '' };
  const values = { ...server };
  const conflicts: Field[] = [];
  if (!saved) return { values, conflicts, dirty: false };
  const local = { ...saved, runtime_digest: selectedDigest ?? '' };
  const previous = base && { ...fields(base), runtime_digest: base.runtime_digest ?? '' };
  let dirty = false;
  for (const key of keys) {
    const edit = normalized(local[key], key), head = normalized(server[key], key);
    if (edit === head) {
      values[key] = local[key]; // Keep the user's formatting in a focused text field.
      continue;
    }
    if (previous && edit === normalized(previous[key], key)) continue;
    values[key] = local[key];
    dirty = true;
    if (!previous || normalized(previous[key], key) !== head) conflicts.push(key);
  }
  return { values, conflicts, dirty };
}

export function execution(values: Fields, digest: string | null): Execution {
  if (!/^\d+$/.test(values.seed.trim()) || Number(values.seed) >= 2 ** 32)
    throw new Error(diagnosticText('2133_UI_PREPARATION_SEED_RANGE: Нужен неотрицательный целочисленный seed подготовки от 0 до 4294967295.'));
  return { argv: JSON.parse(values.argv), environment: JSON.parse(values.environment), inputs: JSON.parse(values.inputs),
    seed: Number(values.seed), runtime_digest: digest };
}
