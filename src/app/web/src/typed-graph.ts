import type { Pipeline, Step } from './graph.ts';

export type Port = { types: string[]; formats?: string[]; cardinality?: string; unit?: string | null;
  frame?: string | null; time_scale?: string | null };
export type PortOperation = { contract: { id: string; operation: string; task: string | null }; input_port: Port; output_port: Port };
export type ConnectionCheck = { status: 'COMPATIBLE' | 'INCOMPATIBLE' | 'UNKNOWN'; diagnostics: { field: string; message: string }[];
  unreported_context?: string[]; catalog_digest: string; scientific_validation: false };

export function operationFor(step: Step, operations: Record<string, PortOperation>) {
  return Object.values(operations).find(row => row.contract.operation === step.operation
    && row.contract.task === (step.task ?? step.attributes?.task ?? null));
}

export function portLabel(port: Port | undefined) {
  if (!port) return 'Тип не описан';
  return [port.types.join(' | ') || 'Тип не описан', port.formats?.join(' | '), port.unit, port.frame, port.time_scale].filter(Boolean).join(' · ');
}

export function connectObject(pipeline: Pipeline, source: string, target: string): Pipeline {
  if (!pipeline.steps[target] || source === target) throw new Error('Выберите разные источник и операцию назначения');
  return { ...pipeline, steps: { ...pipeline.steps, [target]: { ...pipeline.steps[target], obj: '@' + source } } };
}
