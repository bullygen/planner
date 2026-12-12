import type { Edge, Node } from '@xyflow/react';
import type { Entity } from '../api.ts';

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

export function missingBindings(bindings: Record<string,string>) {
  return Object.keys(bindings).filter(alias=>!bindings[alias]);
}

export function appendOperation(pipeline: Pipeline, bindings: Record<string,string>, operation: {operation:string;task?:string|null}) {
  let index=1;
  while (pipeline.steps['step_'+index] || Object.hasOwn(bindings,'step_'+index)) index++;
  const id='step_'+index, steps=Object.entries(pipeline.steps);
  const parents=new Set(steps.flatMap(([,step])=>step.after ?? []));
  const last=steps.filter(([key])=>!parents.has(key));
  const previous=last.length===1 ? last[0][0] : undefined;
  const input=previous ?? Object.keys(bindings)[0];
  const step={operation:operation.operation, obj:input ? '@'+input : null, after:previous ? [previous] : [],
    attributes:operation.task ? {task:operation.task} : {}};
  return {id,pipeline:{...pipeline,steps:{...pipeline.steps,[id]:step}}};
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
    type: 'input', data: { label: `${id}\n${entity || 'Выберите объект'}` }, position: positions[id] ?? { x: 30, y: 50 + nodes.length * 100 } });
  let previous = Object.keys(bindings).at(-1);
  for (const [index, [id, step]] of Object.entries(pipeline.steps).entries()) {
    nodes.push({ id, data: { label: `${id}\n${step.operation}` },
      position: positions[id] ?? { x: 340, y: 50 + index * 110 } });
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
  // Independent data inputs can carry separate experiments. Keep their execution
  // order edges visible without forcing the second experiment past the end of the first.
  const roots=new Map<string,string>();
  const inputs=Object.keys(bindings);
  if(inputs.length>1){
    const children=new Map<string,string[]>();
    for(const edge of edges)if(edge.id.startsWith('data:')){
      const list=children.get(edge.source) ?? [];
      list.push(edge.target);children.set(edge.source,list);
    }
    for(const input of inputs){
      const reached=new Set([input]);
      for(const id of reached){
        roots.set(id,roots.has(id)?'':input);
        for(const child of children.get(id) ?? [])reached.add(child);
      }
    }
  }
  const layoutEdges=edges.filter(e=>e.id.startsWith('data:') || !roots.get(e.source) || !roots.get(e.target)
    || roots.get(e.source)===roots.get(e.target));
  let firstLane=0;
  for(const group of roots.size?[...inputs,'']:['']){
    const branch=nodes.filter(node=>(roots.get(node.id) ?? '')===group);
    if(!branch.length)continue;
    const depths=dependencyDepths(branch,layoutEdges);
    const hasInput=branch.some(node=>!pipeline.steps[node.id]);
    const columns=new Map<number,Node[]>();
    for(const node of branch){
      const depth=depths.get(node.id) ?? 0;
      const level=hasInput ? (pipeline.steps[node.id]?Math.max(1,depth):0) : depth+1;
      const column=columns.get(level) ?? [];
      column.push(node);columns.set(level,column);
    }
    const last=Math.max(...columns.keys()),width=last>=9?6:last+1;
    for(let start=0;start<=last;start+=width){
      const reverse=Math.floor(start/width)%2===1;
      let height=0;
      for(let offset=0;offset<width;offset++){
        const column=columns.get(start+offset) ?? [];
        height=Math.max(height,column.length);
        const x=reverse?width-1-offset:offset;
        column.forEach((node,lane)=>{
          if(positions[node.id])return;
          node.position={x:x?340+(x-1)*280:30,y:50+(firstLane+lane)*140};
          if(reverse)node.data.reversePorts=true;
        });
      }
      firstLane+=height;
    }
  }
  return { nodes, edges };
}

export function newPipeline(name: string): Pipeline {
  return { type: 'PipelineDefinition', name, profile: { type: 'EngineProfile', name: 'selected' }, steps: {} };
}

export const graphPageSize = 160;

/** Display a subgraph. The original references remain in the pipeline and source. */
export function graphWindow(graph: { nodes: Node[]; edges: Edge[] }, page: number) {
  if (graph.nodes.length <= 400) return graph;
  const lastPage = Math.ceil(graph.nodes.length / graphPageSize) - 1;
  const start = Math.min(lastPage, Math.max(0, page)) * graphPageSize;
  const nodes = graph.nodes.slice(start, start + graphPageSize);
  const ids = new Set(nodes.map(node => node.id));
  return { nodes, edges: graph.edges.filter(edge => ids.has(edge.source) && ids.has(edge.target)) };
}
