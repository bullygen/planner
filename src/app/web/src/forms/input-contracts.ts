import {diagnosticText} from '../../../ide_extension/presentation.cjs';
import type {RJSFSchema} from '@rjsf/utils';
import { inputModel } from './input-model.js';
import { moduleModel } from './module-model.js';

export type FormDescriptor = { kind: string; title: string; schema: RJSFSchema; draft: Record<string, unknown>;
  source_schema_sha256?: string; unsupported_assertions?: string[] };

export type Path = (string | number)[];
export type Choice = { value: any; label: string; unit?: string; hint?: string; current?: unknown };
export type Choices = { options: Choice[]; error?: string; pending?: boolean; truncated?: boolean };
export type Description = { objects: { id: string; title: string; roles: string[]; stateful: boolean; state_sources?: Record<string, any> }[];
  truncated?: boolean; clock?: unknown; scientific_validation?: false };
export type Entry = { result?: Description; pending?: boolean; error?: string };
export type FormCatalogue = { input_forms: Record<string, any>; engines: Record<string, any>[]; system_inputs: Record<string, any> };
export type FormProject = { items?: Record<string, any> };

export type Helpers = {
  initial: (schema: any) => any;
  read: (root: any, path: Path) => any;
  replace: (root: any, path: Path, value: any) => any;
  choices: (root: any, schema: any) => Choice[];
  projectInputs: (project: FormProject, catalogue: FormCatalogue) => Choice[];
  projectEntities: (project: FormProject, types: string[]) => Choice[];
  inputAdapters: (item: any, catalogue: FormCatalogue) => Choice[];
  engineChoices: (catalogue: FormCatalogue, kind: string) => Choice[];
  parameterChoices: (root: any, path: Path, schema: any, project: FormProject, catalogue: FormCatalogue) => Choices;
  stateChoices: (root: any, path: Path, schema: any, project: FormProject, describe: (name: string, adapter?: string) => Entry) => Choices;
  adapterSelection: (root: any, path: Path, inputField: string, adapterField: string) => { adapter?: string; conflict?: boolean };
  variantSchema: (schema: any, value: any) => any;
  switchVariant: (schema: any, value: any, key: string, next: any) => any;
};
export const inputContract = inputModel;
export type ModuleHelpers = {
  roles: readonly {kind: string; title: string; optional?: boolean}[];
  choices: (catalogue: FormCatalogue, domain: string, kind: string, instrument?: boolean) => Choice[];
  select: (value: any, kind: string, id: string) => any;
  settingsSchema: (schema: any, value: any, catalogue: FormCatalogue) => any;
};
export const moduleContract = moduleModel;

export function canReadItem(scopes: string[] | undefined, name: string) {
  if (typeof name !== 'string' || !name) return false;
  const path = '/items/' + name.replace(/~/g, '~0').replace(/\//g, '~1');
  return scopes?.some(scope => !scope || path === scope || path.startsWith(scope + '/')) ?? false;
}

export function parseFieldJson(text: string) {
  try { return JSON.parse(text); }
  catch (error) {
    if (!(error instanceof SyntaxError)) throw error;
    throw new SyntaxError(diagnosticText('2078_UI_JSON_SYNTAX: Проверьте JSON. ') + error.message);
  }
}

export function formInput(value: Record<string, any>, id?: string) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error(diagnosticText('1964_UI_CONFIG_JSON_REQUIRED: Конфигурация должна быть JSON-объектом.'));
  const result = structuredClone(value);
  if (id?.startsWith('input:')) {
    if (result.provenance !== undefined && (result.provenance === null || typeof result.provenance !== 'object' || Array.isArray(result.provenance))) {
      throw new Error(diagnosticText('2138_UI_PROVENANCE_JSON_REQUIRED: Происхождение должно быть JSON-объектом.'));
    }
    result.provenance = { ...result.provenance, input_form: id.slice(6) };
  }
  return result;
}
