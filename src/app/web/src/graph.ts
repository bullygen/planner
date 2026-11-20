import type { Edge, Node } from '@xyflow/react';
import type { Entity } from './api.ts';

export type Step = { operation: string; obj?: string | null; after?: string | string[];
  attributes?: Record<string, unknown>; [key: string]: unknown };
export type Pipeline = Entity & { type: 'PipelineDefinition'; steps: Record<string, Step> };
export type Positions = Record<string, { x: number; y: number }>;

// Display levels only. Dispatch and cycle validation remain in MSB.
export function dependencyDepths(nodes: { id: string }[], edges: { source: string; target: string }[]) {
  const pending = new Map(nodes.map(node => [node.id, 0]));
  const children = new Map(nodes.map(node => [node.id, [] as string[]]));
  const depth = new Map(nodes.map(node => [node.id, 0]));
  for (const edge of edges) if (pending.has(edge.source) && pending.has(edge.target)) {
    pending.set(edge.target, pending.get(edge.target)! + 1); children.get(edge.source)!.push(edge.target);
  }
  const ready = nodes.filter(node => pending.get(node.id) === 0).map(node => node.id);
  for (let index = 0; index < ready.length; index++) {
    const id = ready[index];
    for (const child of children.get(id)!) {
      depth.set(child, Math.max(depth.get(child)!, depth.get(id)! + 1));
      pending.set(child, pending.get(child)! - 1);
      if (!pending.get(child)) ready.push(child);
    }
  }
  let last = 0;
  for (const value of depth.values()) last = Math.max(last, value);
  for (const [id, count] of pending) if (count) depth.set(id, last + 1);
  return depth;
}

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
  const depths = dependencyDepths(nodes, edges), lanes = new Map<number, number>();
  for (const node of nodes) if (pipeline.steps[node.id]) {
    const level = Math.max(1, depths.get(node.id) ?? 1), lane = lanes.get(level) ?? 0;
    lanes.set(level, lane + 1);
    if (!positions[node.id]) node.position = { x: 340 + (level - 1) * 280, y: 50 + lane * 140 };
  }
  return { nodes, edges };
}

export function newPipeline(name: string): Pipeline {
  return { type: 'PipelineDefinition', name, profile: { type: 'EngineProfile', name: 'selected' }, steps: {} };
}
