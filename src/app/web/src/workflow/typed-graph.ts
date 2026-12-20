import type { Entity } from '../api.ts';
import type { Pipeline, Step } from './graph.ts';
import {diagnosticText,readableName} from '../presentation.ts';

export type Port = { types: string[]; formats?: string[]; format_variants?: Record<string,string[]>; cardinality?: string; unit?: string | null;
  frame?: string | null; time_scale?: string | null };
export type PortOperation = { contract: { id: string; operation: string; task: string | null }; input_port: Port; output_port: Port };
export type ConnectionCheck = { status: 'COMPATIBLE' | 'INCOMPATIBLE' | 'UNKNOWN'; diagnostics: { field: string; message: string }[];
  unreported_context?: string[]; catalog_digest: string; scientific_validation: false };

export function operationFor(step: Step, operations: Record<string, PortOperation>) {
  return Object.values(operations).find(row => row.contract.operation === step.operation
    && row.contract.task === (step.task ?? step.attributes?.task ?? null));
}

export function trainingStepTitle(steps: Pipeline['steps'], id: string) {
  const initial = (step: Step) => step.initial_model ?? step.attributes?.initial_model;
  if (initial(steps[id])) return 'Адаптация';
  const transfers = Object.values(steps).filter(step => step.operation === 'train' && initial(step));
  if (transfers.some(step => initial(step) === '@' + id)) return 'Исходная сеть';
  return transfers.length ? 'Обучение с нуля' : 'Обучение';
}

const formatTitles = new Map([
  ['experiment-system', 'физический мир'],
  ['vlbi-slot-trajectories', 'обучающие траектории РСДБ'],
  ['vlbi-heldout-sessions', 'проверочные сеансы РСДБ'],
]);

export function formatLabel(format: string) {
  const name=format.replace(/(?:[-_/]v?\d+(?:\.\d+)+|[-_/]v\d+)$/i,'');
  return formatTitles.get(name)??readableName(name,'Данные').replace(/[-_]/g,' ');
}

const typeNames = new Map([
  ['DataProduct','Данные'], ['ExperimentIntent','Программа наблюдений'],
  ['ScheduleCandidate','Вариант расписания'], ['TwinRunResult','Результат исполнения'],
  ['SyntheticDataset','Синтетические измерения'], ['ScienceEvaluation','Научная оценка'],
]);

export function portLabel(port: Port | undefined) {
  if (!port) return 'Тип не описан';
  const types=port.types.map(type=>typeNames.get(type) ?? readableName(type,'Данные'));
  const formats=port.formats?.map(formatLabel);
  return [types.join(' | ') || 'Тип не описан', [...new Set(formats)].join(' | '), port.unit, port.frame, port.time_scale].filter(Boolean).join(', ');
}

export function connectObject(pipeline: Pipeline, source: string, target: string): Pipeline {
  if (!pipeline.steps[target] || source === target) throw new Error(diagnosticText('2180_UI_STEP_TARGET_INVALID: Выберите разные источник и операцию назначения'));
  return { ...pipeline, steps: { ...pipeline.steps, [target]: { ...pipeline.steps[target], obj: '@' + source } } };
}

export type TypeCatalogue = Record<string,{lineage?:string[]}>;
export type ConnectionContext = {operations?:Record<string,PortOperation>;items?:Record<string,Entity>;types?:TypeCatalogue;selected?:string|null};

export function outputPort(source:string, graph:Pipeline, bindings:Record<string,string>, context:ConnectionContext) {
  const step = graph.steps[source];
  if (step) return operationFor(step,context.operations ?? {})?.output_port;
  const item=context.items?.[bindings[source]];
  return item && {types:[item.type],formats:typeof item.format_id==='string'?[item.format_id]:[],cardinality:'one'};
}

// Unknown metadata stays subject to the server's compatibility check. Only
// a fully described match may be connected implicitly when adding a block.
export function portMatch(from?:Port, to?:Port, types:TypeCatalogue={}) {
  if (!from || !to) return 'unknown';
  let known=!!from.types.length && !!to.types.length;
  for (const key of ['cardinality','frame','unit','time_scale'] as const) {
    if (to[key]==null) continue;
    if (from[key]==null) known=false;
    else if (from[key]!==to[key]) return 'invalid';
  }
  let possible=false;
  for (const type of from.types) {
    const lineage=types[type]?.lineage ?? [type];
    const matches=to.types.includes('object') || to.types.some(value=>lineage.includes(value));
    if (!matches) known=false;
    if (matches || !types[type] || !to.types.length || type==='object' ||
      to.types.some(value=>!types[value] || types[value].lineage?.includes(type))) possible=true;
    const variant=lineage.find(base=>to.format_variants?.[base]);
    const accepted=variant ? to.format_variants![variant] : to.formats;
    if (accepted?.length) {
      if (!from.formats?.length) known=false;
      else if (!from.formats.some(value=>accepted.includes(value))) return 'invalid';
      else if (!from.formats.every(value=>accepted.includes(value))) known=false;
    }
  }
  if (from.types.length && !possible) return 'invalid';
  return known ? 'match' : 'unknown';
}

export function canWire(edges:{source:string;target:string}[],source:string,target:string,from?:Port,to?:Port,types?:TypeCatalogue){
  if (source===target || !to || portMatch(from,to,types)==='invalid') return false;
  const children=new Map<string,string[]>();
  for (const edge of edges) {
    const list=children.get(edge.source) ?? [];
    list.push(edge.target);
    children.set(edge.source,list);
  }
  const visited=new Set([target]);
  for (const id of visited) for (const child of children.get(id) ?? []) {
    if (child===source) return false;
    visited.add(child);
  }
  return true;
}

// A drop on the card is useful at low zoom. An explicit (but wrong) port
// must never be treated as a drop on the whole card.
export function droppedNode(event:MouseEvent|TouchEvent) {
  const pointer='changedTouches' in event ? event.changedTouches[0] : event;
  const element=pointer && document.elementFromPoint(pointer.clientX,pointer.clientY);
  if (!element || element.closest('.react-flow__handle')) return;
  return element.closest<HTMLElement>('.canvas .react-flow__node')?.dataset.id;
}
