import type { Edge, Node } from '@xyflow/react';
import type { Entity } from './api.ts';

export type Step = { operation: string; obj?: string | null; after?: string | string[];
  attributes?: Record<string, unknown>; [key: string]: unknown };
export type Pipeline = Entity & { type: 'PipelineDefinition'; steps: Record<string, Step> };
export type Positions = Record<string, { x: number; y: number }>;

export function editParameters(step: Step, values: Record<string, unknown>, keys = Object.keys(values)): Step {
  const edited = structuredClone(step);
  for (const key of keys) {
    if (['operation', 'obj', 'after', 'attributes'].includes(key)) throw new Error('Reserved step field');
    if (values[key] === undefined) {
      delete edited[key];
      if (edited.attributes) delete edited.attributes[key];
    } else if (Object.hasOwn(edited, key)) edited[key] = values[key];
    else edited.attributes = { ...edited.attributes, [key]: values[key] };
  }
  return edited;
}

// Presentation of existing MSB references. Execution/order belongs to planner.
export function references(value: unknown, known: Set<string>): string[] {
  if (typeof value === 'string' && value.startsWith('@') && !value.startsWith('@@')) {
    const body = value.slice(1);
    return [known.has(body) ? body : body.split('.')[0]];
  }
  if (Array.isArray(value)) return value.flatMap(item => references(item, known));
  if (value && typeof value === 'object') return Object.values(value).flatMap(item => references(item, known));
  return [];
}

export function projection(pipeline: Pipeline, bindings: Record<string, string>, positions: Positions) {
  const known = new Set([...Object.keys(bindings), ...Object.keys(pipeline.steps)]);
  const nodes: Node[] = [];
  const edges: Edge[] = [];
  for (const [id, entity] of Object.entries(bindings)) nodes.push({ id,
    type: 'input', data: { label: `${id}\n${entity}` }, position: positions[id] ?? { x: 30, y: 50 + nodes.length * 100 } });
  let previous = Object.keys(bindings).at(-1);
  for (const [id, step] of Object.entries(pipeline.steps)) {
    nodes.push({ id, data: { label: `${id}\n${step.operation}` },
      position: positions[id] ?? { x: 340, y: 50 + Object.keys(pipeline.steps).indexOf(id) * 110 } });
    const after = typeof step.after === 'string' ? [step.after] : (step.after ?? []);
    const explicit = step.obj === undefined ? (previous ? `@${previous}` : null) : step.obj;
    const dataSources = new Set(references([explicit, Object.fromEntries(Object.entries(step).filter(([key]) => !['obj', 'after', 'operation'].includes(key)))], known));
    for (const source of dataSources) if (known.has(source)) edges.push({ id: `data:${source}:${id}`, source, target: id, label: 'данные', deletable: false });
    for (const raw of after) {
      const source = raw.replace(/^@/, '');
      if (known.has(source)) edges.push({ id: `order:${source}:${id}`, source, target: id,
        label: 'порядок', style: { strokeDasharray: '5 4' }, deletable: false });
    }
    previous = id;
  }
  return { nodes, edges };
}

export function newPipeline(name: string): Pipeline {
  return { type: 'PipelineDefinition', name, profile: { type: 'EngineProfile', name: 'selected' }, steps: {} };
}
