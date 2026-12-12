import type { Branch } from '../api.ts';

export type ContextCatalogue = { types: Record<string, { lineage: string[]; description: string;
  presentation_schema: Record<string, any>; field_descriptions: Record<string, string> }>;
  operations: Record<string, { level: string | null; contract: Record<string, any> }>;
  engines: { kind: string; plugin_id: string; plugin_version: string; capabilities: Record<string, unknown> }[];
  field_help: { entries: { owner: string; path: string[]; scenarios: string[]; formats?: string[];
    layer: string; guide: string; description: string; unit: string | null }[] } };
export type ObjectRecord = { path: string; name: string; type: string | null; value: Record<string, any>;
  ancestors: { type: string; value: Record<string, any>; relative: string[] }[] };
export const engineLevels: Record<string, string> = { outer: 'L1', scheduler: 'L2', twin: 'L3', observation: 'L4', science: 'L4', training: 'L5' };
const escape = (value: string) => value.replace(/~/g, '~0').replace(/\//g, '~1');

export function projectObjects(branch: Branch, catalogue: ContextCatalogue, maximum = 1000) {
  const result: ObjectRecord[] = [];
  let truncated = false;
  function visit(value: any, schema: Record<string, any>, path: string, ancestors: ObjectRecord['ancestors'], member = false) {
    if (!value || typeof value !== 'object') return;
    if (result.length >= maximum) { truncated = true; return; }
    const typed = typeof value.type === 'string' && catalogue.types[value.type];
    if (member || schema.$ref && typed) {
      const type = typeof value.type === 'string' ? value.type : null;
      const record = { path, name: String(value.name ?? path.split('/').at(-1)), type, value, ancestors };
      result.push(record);
      const declared = type ? catalogue.types[type] : undefined;
      const parents = [...ancestors, ...(type ? [{ type, value, relative: [] as string[] }] : [])];
      for (const [key, childSchema] of Object.entries(declared?.presentation_schema.properties ?? {})) {
        if (!(key in value) || key === 'provenance' || key === 'payload_refs' || key === 'items') continue;
        visit(value[key], childSchema as Record<string, any>, path + '/' + escape(key),
          parents.map(parent => ({ ...parent, relative: [...parent.relative, key] })));
      }
      if (declared?.lineage.includes('BaseContainer') && value.items && typeof value.items === 'object') {
        for (const [key, child] of Object.entries(value.items)) visit(child, {}, path + '/items/' + escape(key),
          parents.map(parent => ({ ...parent, relative: [...parent.relative, 'items', key] })), true);
      }
      return;
    }
    if (schema.anyOf) {
      const candidate = schema.anyOf.find((item: any) => item.$ref || item.type === (Array.isArray(value) ? 'array' : 'object'));
      if (candidate) visit(value, candidate, path, ancestors);
    } else if (Array.isArray(value) && schema.items) {
      value.forEach((child, index) => visit(child, Array.isArray(schema.items) ? schema.items[index] ?? {} : schema.items,
        path + '/' + index, ancestors.map(parent => ({ ...parent, relative: [...parent.relative, String(index)] }))));
    } else if (schema.additionalProperties?.$ref) {
      for (const [key, child] of Object.entries(value)) visit(child, schema.additionalProperties, path + '/' + escape(key),
        ancestors.map(parent => ({ ...parent, relative: [...parent.relative, key] })));
    }
  }
  for (const [key, item] of Object.entries(branch.project.items ?? {})) {
    if (item.type === 'PipelineDefinition' && branch.active_workflow !== undefined && key !== branch.active_workflow) continue;
    visit(item, {}, '/items/' + escape(key), [], true);
  }
  return { objects: result, truncated };
}

export function selectedEngines(objects: ObjectRecord[], catalogue: ContextCatalogue) {
  const selected = objects.filter(item => item.type === 'EngineProfile').flatMap(profile => Object.entries(engineLevels)
    .filter(([kind]) => typeof profile.value[kind] === 'string' && profile.value[kind])
    .map(([kind, level]) => ({ path: profile.path, profile: profile.name, kind, level, id: profile.value[kind] as string,
      specification: catalogue.engines.find(engine => engine.kind === kind && engine.plugin_id === profile.value[kind]),
      scope: profile.ancestors.some(parent => parent.type === 'PipelineDefinition') ? 'pipeline-metadata' : 'configuration' })));
  for (const item of objects) {
    // The external L5 public API selects a module from this scenario field,
    // optionally overridden by train(..., module=...). These are declared inputs.
    const module = item.type === 'ScenarioSnapshot' ? item.value.config?.training_module : null;
    if (typeof module === 'string' && module) selected.push({ path: item.path + '/config/training_module', profile: item.name,
      kind: 'training', level: 'L5', id: module, scope: 'configuration',
      specification: catalogue.engines.find(engine => engine.kind === 'training' && engine.plugin_id === module) });
    if (item.type === 'PipelineDefinition') for (const [name, value] of Object.entries(item.value.steps ?? {})) {
      const step = value as Record<string, any>;
      const module = step.module ?? step.attributes?.module;
      if (step.operation === 'train' && typeof module === 'string' && module && !module.startsWith('@')) selected.push({
        path: item.path + '/steps/' + escape(name), profile: item.name + '/' + name, kind: 'training', level: 'L5',
        id: module, scope: 'operation-parameter', specification: catalogue.engines.find(engine => engine.kind === 'training' && engine.plugin_id === module) });
    }
  }
  return selected;
}

export function projectBlocks(objects: ObjectRecord[], catalogue: ContextCatalogue) {
  return objects.filter(item => item.type === 'PipelineDefinition').flatMap(pipeline => Object.entries(pipeline.value.steps ?? {}).map(([id, raw]) => {
    const step = raw as Record<string, any>;
    const task = step.task ?? step.attributes?.task ?? null;
    const descriptor = Object.values(catalogue.operations).find(item => item.contract.operation === step.operation && item.contract.task === task);
    const helpLevels = [...new Set(catalogue.field_help.entries.filter(item => item.owner === 'operation:' + step.operation).map(item => item.layer))];
    const roleLevel = /^L[1-5](\.|$)/.test(descriptor?.contract.role ?? '') ? descriptor!.contract.role.split('.')[0]
      : descriptor?.contract.role === 'training' ? 'L5' : null;
    return { pipeline: pipeline.name, id, step, descriptor, level: descriptor?.level || roleLevel || helpLevels.join(', ') || 'Не описан' };
  }));
}

export function fieldMeaning(record: ObjectRecord, path: string[], catalogue: ContextCatalogue) {
  const contexts = [{ type: record.type, value: record.value, relative: path },
    ...record.ancestors.map(parent => ({ ...parent, relative: [...parent.relative, ...path] }))];
  let operationDescription = '';
  if (record.type === 'PipelineDefinition' && path[0] === 'steps' && path.length >= 3) {
    const step = record.value.steps?.[path[1]];
    if (step?.operation) {
      const relative = path.slice(path[2] === 'attributes' ? 3 : 2);
      contexts.push({ type: 'operation:' + step.operation, value: step, relative });
      const descriptor = Object.values(catalogue.operations).find(item => item.contract.operation === step.operation
        && item.contract.task === (step.task ?? step.attributes?.task ?? null));
      let schema = descriptor?.contract.parameters_schema;
      for (const key of relative) schema = schema?.properties?.[key] ?? (/^\d+$/.test(key) ? schema?.items : undefined);
      operationDescription = schema?.description ?? '';
    }
  }
  const rows = contexts.flatMap(context => catalogue.field_help.entries.filter(row => row.owner === context.type
    && row.path.length === context.relative.length && row.path.every((part, index) => part === '*' || part === context.relative[index])
    && (!row.formats?.length || row.formats.includes(context.value.format_id))
    && (!row.scenarios.length || row.scenarios.includes(context.value.scenario?.scenario ?? context.value.scenario))));
  const description = rows.map(row => row.description).filter((value, index, list) => list.indexOf(value) === index).join(' ')
    || operationDescription || (path.length === 1 && record.type ? catalogue.types[record.type]?.field_descriptions[path[0]] : '') || '';
  return { description, units: [...new Set(rows.map(row => row.unit).filter(Boolean))],
    guides: [...new Set(rows.map(row => row.guide))] };
}
