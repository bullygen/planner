export {stepFields} from '../forms/blocks/fields.ts';
import { operationFor, outputPort, portMatch, type ConnectionContext } from './typed-graph.ts';
import type { Edge, Node } from '@xyflow/react';
import type { Branch, Entity } from '../api.ts';

export type Step = { operation: string; obj?: string | null; after?: string | string[];
  attributes?: Record<string, unknown>; [key: string]: unknown };
export type Pipeline = Entity & { type: 'PipelineDefinition'; steps: Record<string, Step>;
  provenance?: Record<string, unknown> & {python_return?: string|string[]|null} };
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

export function appendOperation(pipeline: Pipeline, bindings: Record<string,string>, operation: {operation:string;task?:string|null}, context?:ConnectionContext) {
  let index=1;
  while (pipeline.steps['step_'+index] || Object.hasOwn(bindings,'step_'+index)) index++;
  const id='step_'+index, steps=Object.entries(pipeline.steps);
  const parents=new Set(steps.flatMap(([,step])=>step.after ?? []));
  const last=steps.filter(([key])=>!parents.has(key));
  const previous=last.length===1 ? last[0][0] : undefined;
  let input=previous ?? Object.keys(bindings)[0];
  if (context) {
    const port=operationFor(operation,context.operations ?? {})?.input_port;
    const accepts=(key:string)=>portMatch(outputPort(key,pipeline,bindings,context),port,context.types)==='match';
    const candidates=[...last.map(([key])=>key),...Object.keys(bindings)].filter(accepts);
    input=context.selected && accepts(context.selected) ? context.selected : candidates.length===1 ? candidates[0] : '';
  }
  // The Python execution order is independent of the selected data port.
  const predecessor=previous ?? (input && pipeline.steps[input] ? input : undefined);
  const step={operation:operation.operation, obj:input ? '@'+input : null, after:predecessor ? [predecessor] : [],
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
    const last=Math.max(...columns.keys());
    // Keep a typical six-step experiment legible without zooming out on a laptop.
    const width=last>=9 ? 6 : last>=5 ? Math.ceil((last+1)/2) : last+1;
    for(let start=0;start<=last;start+=width){
      const reverse=Math.floor(start/width)%2===1;
      let height=0;
      for(let offset=0;offset<width;offset++){
        const column=columns.get(start+offset) ?? [];
        height=Math.max(height,column.length);
        const x=reverse?width-1-offset:offset;
        column.forEach((node,lane)=>{
          if(reverse)node.data.reversePorts=true;
          if(positions[node.id])return;
          node.position={x:x?355+(x-1)*315:30,y:50+(firstLane+lane)*172};
        });
      }
      firstLane+=height;
    }
  }
  return { nodes, edges };
}

function sessions(pipeline:Pipeline, bindings:Record<string,string>, graph:ReturnType<typeof projection>) {
  const steps=pipeline.steps, ids=Object.keys(steps);
  const starts=ids.filter(id=>steps[id].operation==='prepare');
  // Only a whole-object data dependency can carry one session into its next step.
  const source=new Map<string,string>();
  for(const edge of graph.edges) if(edge.id.startsWith('data:')) {
    const obj=steps[edge.target].obj;
    if(source.has(edge.target) || (obj!==undefined && obj!=='@'+edge.source)) return null;
    source.set(edge.target,edge.source);
  }
  const chains=[];
  for(const id of starts){
    const input=source.get(id);
    if(!input || !bindings[input])return null;
    const members=[id];
    for(const operation of ['schedule','check','simulate','synthesize','infer']){
      const next=ids.filter(k=>steps[k].operation===operation && source.get(k)===members.at(-1));
      if(next.length!==1)return null;
      members.push(next[0]);
    }
    chains.push({input,members});
  }
  return chains;
}

function orderedDepths(nodes:Node[],edges:Edge[]) {
  const depth=dependencyDepths(nodes,edges);
  return edges.some(e=>depth.get(e.source)!>=depth.get(e.target)!) ? null : depth;
}

export function comparisonSteps(pipeline:Pipeline, bindings:Record<string,string>) {
  const graph=projection(pipeline,bindings,{});
  const chains=sessions(pipeline,bindings,graph);
  if(chains?.length!==1 || !orderedDepths(graph.nodes,graph.edges))return null;
  const {input,members}=chains[0];
  const [,,plan,execution,measurements,estimate]=members;
  return {input,steps:{plan,execution,measurements,estimate}};
}

export type Saved = {revision:string; manifest:{pipeline:{obj:string;bindings:Record<string,string>}};
  result:{data:{steps:Record<string,{status:string}>}}};

export function comparisonResults(job:string,saved?:Saved,source?:Pick<Branch,'revision'|'project'>) {
  if(!saved?.manifest?.pipeline?.bindings || source?.revision!==saved.revision)return null;
  const {obj,bindings}=saved.manifest.pipeline;
  const items=source.project.items;
  const pipeline=items?.[obj] as Pipeline | undefined;
  if(!pipeline?.steps || Object.values(pipeline.steps).filter(step=>step.operation==='prepare').length!==1)return null;
  const session=comparisonSteps(pipeline,bindings);
  if(!session)return null;
  const world=items?.[bindings[session.input]]?.data as {optimization?:{variables?:{name:string}[]}}|undefined;
  if(!world?.optimization?.variables?.some(v=>v.name==='right_y_m'))return null;
  if(Object.values(session.steps).some(id=>saved.result.data.steps[id]?.status!=='COMPLETE'))return null;
  return Object.fromEntries(Object.entries(session.steps).map(([name,step])=>
    [name,{job_id:job,revision:saved.revision,step,variant:null}]));
}

/** A read-only view. Keep the actual steps and their positions for editing. */
export function workflowOverview(pipeline: Pipeline, bindings: Record<string, string>, graph: ReturnType<typeof projection>) {
  const steps = pipeline.steps;
  const ids = Object.keys(steps);
  if (graph.nodes.length > 400) return null;
  const training=ids.some(id=>steps[id].operation==='train');
  const chains=training ? [] : sessions(pipeline,bindings,graph);
  if (!chains || chains.length<2 && !training) return null;
  const depth = orderedDepths(graph.nodes, graph.edges);
  if (!depth) return null;
  ids.sort((a, b) => depth.get(a)! - depth.get(b)!);
  const groups = new Map<string, { id: string; label: string; members: string[] }>();
  const children = new Map(graph.nodes.map(n => [n.id, new Set<string>()]));
  const data = new Map(graph.nodes.map(n => [n.id, [] as string[]]));
  for (const edge of graph.edges) {
    children.get(edge.source)!.add(edge.target);
    if (edge.id.startsWith('data:')) data.get(edge.source)!.push(edge.target);
  }
  for (const id of ids) {
    if (groups.has(id)) continue;
    const step = steps[id];
    const session=chains.find(s=>s.members[0]===id);
    const members=session?.members ?? [id];
    let label: string;
    let chain: string[] = [];
    if (session) {
      label='Сеанс · '+bindings[session.input];
    } else if (step.operation === 'generate_training_instances') {
      label = 'Подготовка выборки';
      chain = ['solve_teacher', 'perturb_plans', 'select_simulation_batch', 'simulate_training', 'run_science_generator', 'build_dataset'];
    } else if (step.operation === 'propose') {
      label = 'Контрольный сеанс';
      if (data.get(id)!.some(next => steps[next].operation === 'repair')) chain.push('repair');
      chain.push('check', 'simulate', 'synthesize', 'infer');
    } else if (step.operation === 'train') {
      label = 'Обучение';
      const sample = (s: Step) => s.training_data ?? s.attributes?.training_data;
      for (const next of ids) {
        const other = steps[next];
        if (other.operation === 'train' && step.obj === other.obj && sample(step) === sample(other) &&
            children.get(members.at(-1)!)!.has(next)) members.push(next);
      }
      if (members.length === 1) continue;
    } else continue;
    for (const operation of chain) {
      const source = members.at(-1)!;
      const next = data.get(source)!;
      if (next.length !== 1 || steps[next[0]].operation !== operation) return null;
      const obj = steps[next[0]].obj;
      if (obj !== undefined && obj !== '@' + source) return null;
      members.push(next[0]);
    }
    const group = { id: 'stage-' + id, label, members };
    if (Object.hasOwn(steps, group.id) || Object.hasOwn(bindings, group.id)) return null;
    for (const member of members) {
      if (groups.has(member)) return null;
      groups.set(member, group);
    }
  }
  if (!groups.size) return null;
  const nodes: Node[] = [];
  for (const node of graph.nodes) {
    const group = groups.get(node.id);
    if (group && group.members[0] !== node.id) continue;
    nodes.push(group ? { id: group.id, data: { label: group.label, members: group.members },
      position: node.position, draggable: false, connectable: false }
      : { ...node, data: { ...node.data, reversePorts: false } });
  }
  const pairs = new Map<string, Edge>();
  for (const edge of graph.edges) {
    const source = groups.get(edge.source)?.id ?? edge.source;
    const target = groups.get(edge.target)?.id ?? edge.target;
    if (source === target) continue;
    const pair = JSON.stringify([source, target]);
    const other = pairs.get(pair);
    if (!other) pairs.set(pair, { ...edge, id: 'link-' + pairs.size, source, target });
    else if (other.label !== edge.label) {
      other.label = 'данные и порядок';
      delete other.style;
    }
  }
  const edges = [...pairs.values()];
  const columns = orderedDepths(nodes, edges);
  if (!columns) return null;
  // Align inputs with their consumers. Leave the top lane clear for the control session.
  const occupied = new Set<string>();
  for (const node of nodes) {
    const column = columns.get(node.id)!;
    const member = (node.data.members as string[] | undefined)?.[0] ?? node.id;
    const op = steps[member]?.operation ?? steps[data.get(member)![0]]?.operation;
    let lane = op === 'prepare' || op === 'propose' ? 0
      : op === 'train' ? 1 : op === 'generate_training_instances' ? 2 : 3;
    while (occupied.has(column + ':' + lane)) lane++;
    occupied.add(column + ':' + lane);
    node.position = { x: column * 350, y: lane * 184 };
  }
  return { nodes, edges };
}

export function newPipeline(name: string): Pipeline {
  return { type: 'PipelineDefinition', name, profile: { type: 'EngineProfile', name: 'project-source' }, steps: {} };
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

// Removing a source disconnects direct references. A parameter referring to
// that source must be edited explicitly, never silently rewritten or dropped.
export function removeBlock(pipeline:Pipeline,bindings:Record<string,string>,id:string) {
  const known=new Set([...Object.keys(pipeline.steps),...Object.keys(bindings)]);
  if (!known.has(id)) throw Error('Выберите блок на доске.');
  const output=pipeline.provenance?.python_return;
  if (output===id || Array.isArray(output) && output.includes(id))
    throw Error('Блок возвращается из функции. Сначала измените выбор в разделе «Результат функции».');
  const steps={...pipeline.steps}, inputs={...bindings};
  const before=steps[id]?.after;
  const predecessors=typeof before==='string'?[before]:before ?? [];
  delete steps[id];
  delete inputs[id];
  let previous=Object.keys(bindings).at(-1);
  for (const [key,step] of Object.entries(pipeline.steps)) {
    const {obj,after,...parameters}=step;
    const disconnect=obj==='@'+id || (obj===undefined && previous===id);
    previous=key;
    if (key===id) continue;
    if (references([parameters,disconnect ? null : obj],known).includes(id))
      throw Error('Блок используется в параметрах другого шага. Сначала измените ссылку в этом шаге.');
    const order=typeof after==='string'?[after]:after ?? [];
    const retained=order.filter(value=>value.replace(/^@/,'')!==id);
    if (disconnect || retained.length!==order.length)
      steps[key]={...step,...(disconnect?{obj:null}:{}),...(retained.length!==order.length?{after:[...new Set([...retained,...predecessors])]}:{})};
  }
  return {pipeline:{...pipeline,steps},bindings:inputs};
}
