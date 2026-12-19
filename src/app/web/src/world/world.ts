import {workflowNames} from '../forms/blocks/fields.ts';
export {modelSections} from '../forms/blocks/fields.ts';
import { MarkerType, type Edge, type Node } from '@xyflow/react';
import { dependencyDepths, projection } from '../workflow/graph.ts';
import type { Pipeline, Positions } from '../workflow/graph.ts';
import type { Entity } from '../api.ts';
import { boardEdges, distinctTitles, projectLabels, stepLabel } from '../presentation.ts';
import { catalogueTarget } from './goals.ts';
import { formatLabel } from '../workflow/typed-graph.ts';

export type Component = { id: string; title: string; kind: string; roles: string[]; input_ref?: string };
export type World = Entity & { data: { system_id: string; components: Component[]; mounts: Record<string, any>[];
  connections: Record<string, any>[]; model_bindings?: Record<string, any>[]; [key: string]: any } };
export type WorldSelection = { section: string; id: string };
export const componentNode = (id: string) => 'component:' + id;
export const modelNode = (name: string) => 'model:' + name;
export const instrumentModelNode = (id: string) => 'instrument-model:' + id;

export function linkedWorld(items: Record<string, Entity>, before:Record<string,string>, bindings:Record<string,string>,
  current?:string, required?:string):World|undefined {
  const prior=Object.keys(before).find(alias=>before[alias]===current);
  const names=[required,prior && bindings[prior],bindings.world,...Object.values(bindings)];
  for(const name of names){
    const entity=name && items[name];
    if(entity && entity.format_id==='experiment-system-1.0' && Array.isArray((entity.data as World['data'])?.components))
      return entity as World;
  }
}

export function soapSurfaces(input?:Entity){
  const scene=input?.scenario as Record<string,any>|undefined;
  if(scene?.profile?.twin!=='soap')return [];
  const geometry=scene.config?.soap_payload?.geometry;
  return [['polygons','Грань'],['solar_panels','Солнечная панель']].flatMap(([key,title])=>{
    const rows=geometry?.[key]?.parameters;
    return Array.isArray(rows) ? rows.flatMap((row,index)=>row && typeof row==='object' ?
      [{key:key+'/'+index,label:title+' '+(index+1),row}] : []) : [];
  });
}

export function instrumentBinding(world: World, componentId: string, items: Record<string, Entity>) {
  const binding = (world.data.model_bindings ?? []).find(row => row.component_id === componentId && String(row.object_id).startsWith('instrument:'));
  if (!binding) return null;
  const input = items[binding.input_ref] as any;
  const id = String(binding.object_id).slice('instrument:'.length);
  const definition = input?.scenario?.config?.system_instruments?.[id];
  if (!definition || !Object.hasOwn(definition, 'measurement_model')) return null;
  return { input, id, definition, model: definition.measurement_model };
}

/** A provider may expose a mode alone or link it to specific observations of this receiver. */
export function receiverMode(world: World, component: string, bound: NonNullable<ReturnType<typeof instrumentBinding>>,
  schema: Record<string, any> = {}) {
  const parameters = bound.model?.parameters, fields = schema.properties ?? {};
  if (!parameters || !(fields.mode || typeof parameters.mode === 'string')) return null;
  const field = fields.mode ?? {};
  const choices: Record<string,any>[] = field.oneOf ?? (field.enum ?? []).map((value: string) => ({const:value}));
  const modes = distinctTitles(choices.flatMap(choice => typeof choice.const === 'string'
    ? [{value:choice.const, title:choice.title ?? field['x-enum-labels']?.[choice.const] ?? choice.const}] : []), 'Режим');
  const observations: Record<string,any>[] = world.data.observations ?? [];
  const scans = distinctTitles(observations.flatMap(row =>
    typeof row?.id === 'string' && row.id && Array.isArray(row.instrument_ids) && row.instrument_ids.includes(component)
      ? [{value:row.id, title:row.title ?? row.id}] : []), 'Экспозиция');
  const hasOn = !!fields.on || Array.isArray(parameters.on);
  const hasReference = !!fields.reference || typeof parameters.reference === 'string';
  function apply(mode: string, on: string[], reference: string) {
    if (!mode.trim() || modes.length && !modes.some(item => item.value === mode))
      throw Error('Выберите режим работы прибора.');
    const required = (key: string) => schema.required?.includes(key) ||
      schema.if?.properties?.mode?.const === mode && schema.then?.required?.includes(key);
    if (required('on') && !on.length || required('reference') && !reference)
      throw Error('Выберите обязательные экспозиции.');
    const selected = reference ? [...on, reference] : on;
    if (new Set(selected).size !== selected.length || selected.some(id => !scans.some(scan => scan.value === id)))
      throw Error('Выберите разные экспозиции этого прибора.');
    const input = structuredClone(bound.input);
    const next = input.scenario.config.system_instruments[bound.id].measurement_model.parameters;
    next.mode = mode;
    if (hasOn) {
      if (on.length) next.on = on;
      else delete next.on;
    }
    if (hasReference) {
      if (reference) next.reference = reference;
      else delete next.reference;
    }
    return input;
  }
  return {modes, scans, hasOn, hasReference, mode:parameters.mode ?? field.default ?? '', parameters, apply};
}

/** Show the declared measurement profile of the common world or its single native input. */
export function worldScienceProfile(world: World, items: Record<string, Entity>, engines: Record<string, any>[] = []) {
  const links=world.data.model_bindings ?? [];
  const inputs=new Set(links.map(b=>b.input_ref).filter(Boolean));
  const joint=world.data.joint_science;
  if(!joint && inputs.size!==1)return null;
  const [name]=inputs;
  const input=joint ? world : items[name];
  const scene=joint ? {profile:joint,config:{science:joint.config}} : input?.scenario as
    {profile?:{observation?:string;science?:string};config?:Record<string,any>} | undefined;
  const observation=scene?.profile?.observation;
  if((!joint && input?.type!=='ExperimentIntent') || typeof observation!=='string' || !observation)return null;
  const used=new Set((world.data.observations ?? []).flatMap((r:{instrument_ids?:string[]})=>r.instrument_ids ?? []));
  const bound=new Set(links.filter(b=>(joint || b.input_ref===name) && b.object_id).map(b=>b.component_id));
  const instruments=world.data.components.filter(c=>used.has(c.id) && bound.has(c.id) && c.roles.includes('instrument'));
  if(!instruments.length)return null;
  const specification = (kind: string, id?: string) => engines.find(e=>e.kind===kind && e.plugin_id===id)?.capabilities?.world_model;
  const model = specification('observation', observation), estimate = specification('science', scene?.profile?.science);
  const configuration = scene?.config as Record<string, any> | undefined;
  const provider = model?.provider_path?.reduce((value:any,key:string)=>value?.[key], configuration);
  return {input, observation, science:scene?.profile?.science, instruments, model, estimate,
    provider: typeof provider === 'string' ? provider.toUpperCase() : undefined};
}

export function worldProjection(world: World, pipeline: Pipeline, bindings: Record<string, string>, positions: Positions,
  items: Record<string, Entity>, visibleModels: string[] = [], engines: Record<string, any>[] = [], draftOrigin?: string) {
  const nodes: Node[] = [], edges: Edge[] = [];
  const labelFor=projectLabels(items,world.name);
  const data = world.data ?? {};
  const components = (Array.isArray(data.components) ? data.components : []).filter(row => row && typeof row.id === 'string');
  const modelBindings = (Array.isArray(data.model_bindings) ? data.model_bindings : []).filter(row => row && typeof row === 'object');
  const mounts = (Array.isArray(data.mounts) ? data.mounts : []).filter(row => row && typeof row === 'object');
  const connections = (Array.isArray(data.connections) ? data.connections : []).filter(row => row && typeof row === 'object');
  const physicalRelations = new Set([...mounts.flatMap(row => [row.instrument_id, row.carrier_id]),
    ...connections.flatMap(row => [row.transmitter_id, row.receiver_id])]);
  const targets = components.filter(catalogueTarget);
  const scheduled = new Set((Array.isArray(data.observations) ? data.observations : []).map(row=>row?.target_id));
  // A new target can be placed and edited before it has an observation. Large catalogues stay in the table.
  const catalogueIds = new Set(targets.filter(row => !physicalRelations.has(row.id) && !positions[componentNode(row.id)]
    && (scheduled.has(row.id) || targets.length > 24)).map(row => row.id));
  const physicalComponents = components.filter(row => !catalogueIds.has(row.id));
  const titles = new Map<string, number>();
  for (const component of components) titles.set(component.title, (titles.get(component.title) ?? 0) + 1);
  const componentIds = new Set(components.map(row => row.id));
  const modelNames = [...new Set([...visibleModels, ...modelBindings.filter(item => !catalogueIds.has(item.component_id))
    .map(item => item.input_ref).filter(Boolean)])] as string[];
  for (const [index, name] of modelNames.entries()) {
    const model = items[name] as any;
    const surfaces=soapSurfaces(model);
    nodes.push({ id: modelNode(name), type: 'world', position: positions[modelNode(name)] ?? { x: 10, y: 60 + index * 170 },
      data: { kind: 'model', ref: name, label: labelFor(name), subtitle: model?.scenario?.profile?.twin ? 'L3. ' + model.scenario.profile.twin : 'Вход внешней модели',
        description: surfaces.length ? 'Поверхности SOAP, '+surfaces.length : model?.scenario?.scenario ?? (typeof model?.format_id==='string' ? formatLabel(model.format_id) : 'Вход недоступен') } });
  }
  const mounted = new Map(mounts.map(m => [m.instrument_id, m.carrier_id]));
  const carrierRows = new Map<string,number>(), instrumentRows = new Map<string,number>();
  // Place spacecraft payloads together above the ground network, irrespective of insertion order.
  const carriers = physicalComponents.filter(c=>!mounted.has(c.id));
  const spacecraft = carriers.filter(c=>c.kind==='spacecraft');
  const ground = carriers.filter(c=>c.kind!=='spacecraft');
  const groups = spacecraft.length > 1 ? [spacecraft, ground] : [carriers];
  const columns = new Map<string, number>();
  let top = 25, lastColumn = 0;
  for (const group of groups) {
    let nextColumn = 0;
    let row = top;
    const wide = physicalComponents.length > 8 || (group===spacecraft && spacecraft.length>1);
    for (const carrier of group) {
      const children = physicalComponents.filter(c=>mounted.get(c.id)===carrier.id);
      const width = Math.max(1, children.length);
      if (nextColumn && (!wide || nextColumn + width > 4)) {
        row += 300;
        nextColumn = 0;
      }
      columns.set(carrier.id, nextColumn + (width-1)/2);
      carrierRows.set(carrier.id, row);
      children.forEach((child,i)=>{
        columns.set(child.id,nextColumn+i);
        instrumentRows.set(child.id,row+145);
      });
      nextColumn += width;
      lastColumn = Math.max(lastColumn,nextColumn-1);
    }
    top = row + 340;
  }
  const offsetX = lastColumn * 330;
  const groundNode=(name:string)=>'ground-drive:'+name;
  const groundModels=new Set(modelNames.filter(name=>(items[name] as any)?.scenario?.config?.ground_drive?.engine==='antenna'));
  for(const [index,name] of [...groundModels].entries()){
    const id=groundNode(name);
    nodes.push({id,type:'world',position:positions[id] ?? {x:10,y:60+(modelNames.length+index)*170},
      data:{kind:'ground_drive',ref:name,label:'Привод наземных антенн',subtitle:'L3. antenna',description:labelFor(name)}});
  }
  for (const [index, component] of physicalComponents.entries()) {
    const bound = modelBindings.some(item => item.component_id === component.id && item.input_ref && item.object_id);
    const targets = new Set<string>((data.observations ?? []).filter((o:any)=>o.instrument_ids?.includes(component.id))
      .map((o:any)=>components.find(c=>c.id===o.target_id)?.title ?? o.target_id));
    const tx = modelBindings.find(b=>b.component_id===component.id && String(b.object_id).startsWith('transmitter:'));
    const mount = tx && (items[tx.input_ref]?.scenario as any)?.config?.system_transmitters?.[tx.object_id.slice(12)]?.mount;
    const purpose = targets.size ? 'Экспозиция для '+[...targets].join(', ')
      : mount?.axis_drive ? 'Азимут и угол места относительно корпуса КА' : '';

    const y=instrumentRows.get(component.id) ?? carrierRows.get(component.id);
    const layout=mounts.length && y!==undefined ? {x:(mounted.has(component.id)?560:530) + 330*(columns.get(component.id) ?? 0),y}
      : {x:360+(index%2)*280,y:30+Math.floor(index/2)*170};
    nodes.push({ id: componentNode(component.id), type: 'world', position: positions[componentNode(component.id)] ?? layout,
      data: { kind: 'component', ref: component.id, label: titles.get(component.title) === 1 ? component.title : component.title+', '+component.id, subtitle: component.kind,
        incomingLinks: connections.filter(link=>link.receiver_id===component.id).map(link=>link.id),
        roles: component.roles, description: purpose || (bound ? 'Задана привязка модели' : 'Модель не привязана') } });
    if(!mounted.has(component.id)) edges.push({ id: 'member:' + component.id, source: componentNode(component.id), target: 'world', sourceHandle: 'member', targetHandle: 'member',
      label: 'состав', className: 'world-edge-member', deletable: false });
  }
  const detectors:{node:string; input:string; instrument:string; observation:string; science?:string}[]=[];
  let measurementIndex = 0;
  for (const component of physicalComponents) {
    const instrument = instrumentBinding(world, component.id, items);
    if (!instrument) continue;
    if (!instrument.model) {
      const node=nodes.find(row=>row.id===componentNode(component.id));
      if(node && !String(node.data.description).startsWith('Экспозиция'))node.data.description='Прибор использует состояние носителя';
      continue;
    }
    const id = instrumentModelNode(component.id);
    detectors.push({node:id,input:instrument.input.name,instrument:instrument.id,
      observation:instrument.model.observation,science:instrument.model.science});
    nodes.push({ id, type: 'world', position: positions[id] ?? { x: 10, y: 60 + (modelNames.length + groundModels.size + measurementIndex++) * 170 },
      data: { kind: 'instrument_model', ref: component.id,
        label: instrument.model.observation,
        subtitle: 'Прибор, ' + component.title, description: 'L4.generate, ' + instrument.id } });
    const node = nodes.find(row => row.id === componentNode(component.id));
    if (node && !String(node.data.description).startsWith('Экспозиция')) node.data.description = 'Прибор использует состояние носителя';
    edges.push({ id: 'measurement:' + component.id, source: id, target: componentNode(component.id),
      sourceHandle: 'measurement', targetHandle: 'model', label: 'модель измерения',
      className: 'world-edge-measurement', deletable: false });
  }
  const scienceProfile=worldScienceProfile(world,items,engines);
  const profileId=scienceProfile ? 'science-profile:'+scienceProfile.input.name : '';
  if(scienceProfile){
    const {model, observation, provider, instruments, input}=scienceProfile;
    nodes.push({id:profileId,type:'world',position:positions[profileId] ?? {x:970+offsetX,y:650},
      data:{kind:'science_profile',ref:input.name,subtitle:'L4. '+(model?.scope ?? 'профиль наблюдений'),
        label:model?.title ?? observation,
        description:[observation,provider].filter(Boolean).join(', ')}});
    for(const instrument of instruments)edges.push({id:'profile-feed:'+instrument.id,
      source:componentNode(instrument.id),sourceHandle:'member',target:profileId,targetHandle:'participants',
      className:'world-edge-measurement',deletable:false});
  }
  nodes.push({ id: 'world', type: 'world', position: positions.world ?? { x: 1000+offsetX, y: 70 },
    data: { kind: 'system', label: data.system_id || labelFor(world.name,'Мир'), subtitle: 'Общий состав и программа', description: labelFor(world.name,'Мир') } });
  const goalCount = (Array.isArray(data.observations) ? data.observations.length : 0) + (Array.isArray(data.transfers) ? data.transfers.length : 0);
  const sourceCount = new Set((Array.isArray(data.observations) ? data.observations : [])
    .map((row: any) => row?.target_id).filter((id: unknown) => typeof id === 'string')).size;
  nodes.push({ id: 'goal-collection', type: 'world', position: positions['goal-collection'] ?? { x: 1000+offsetX, y: 270 },
    data: { kind: 'goals', label: 'Список целей', subtitle: `Задания: ${goalCount}, Источники: ${sourceCount}`, description: 'Задания и связанные источники' } });
  edges.push({ id: 'program-goals', source: 'goal-collection', target: 'world', sourceHandle: 'goals', targetHandle: 'goals',
    label: 'цели', className: 'world-edge-data', deletable: false });
  for (const [index, row] of modelBindings.entries()) {
    if (catalogueIds.has(row.component_id) || !modelNames.includes(row.input_ref) || !componentIds.has(row.component_id)) continue;
    const parent=mounted.get(row.component_id);
    // The mount already leads to this physical input through the carrier.
    // Keep the instrument binding in the saved model and its inspector.
    if(parent && modelBindings.some(b=>b.component_id===parent && b.input_ref===row.input_ref && b.object_id))continue;
    const input=groundModels.has(row.input_ref) && String(row.object_id).startsWith('station:')
      ? groundNode(row.input_ref) : modelNode(row.input_ref);
    edges.push({ id: 'binding:' + index, source: input, target: componentNode(row.component_id), sourceHandle: 'model', targetHandle: 'model',
      label: row.object_id || 'выбрать объект модели', className: 'world-edge-model', deletable: false });
  }
  for (const [index, row] of mounts.entries()) edges.push({ id: 'mount:' + index, type:'straight',
    source: componentNode(row.instrument_id), target: componentNode(row.carrier_id), sourceHandle: 'mount', targetHandle: 'carrier',
    label: 'установлен на', className: 'world-edge-mount', deletable: false });
  for (const row of connections) {
    const received = connections.filter(link=>link.receiver_id===row.receiver_id);
    const carrier = spacecraft.find(c=>c.id===mounted.get(row.transmitter_id));
    const receiver = components.find(c=>c.id===row.receiver_id);
    const downlink = carrier && receiver && ['antenna','ground_antenna','ground_station'].includes(receiver.kind);
    const sender = carrier && (titles.get(carrier.title)===1 ? carrier.title : carrier.title+', '+carrier.id);
    const label = downlink ? 'Запись '+sender+' для '+receiver.title : 'Передача данных на '+(receiver?.title ?? row.receiver_id);
    edges.push({id:'connection:'+row.id, source:componentNode(row.transmitter_id), target:componentNode(row.receiver_id),
      type:'default', markerEnd:{type:MarkerType.ArrowClosed,color:'#aa5922'}, sourceHandle:'link-out',
      targetHandle:received[0]?.id===row.id ? 'link-in' : 'link-in:'+row.id, label, ariaLabel:label,
      labelStyle:{fontSize:14,fontWeight:600,fill:'#713c16',pointerEvents:'all',cursor:'pointer'},
      labelBgPadding:[7,4],
      className:'world-edge-link', deletable:false});
  }
  const aliases = Object.entries(bindings).filter(([, name]) => name === world.name || name === draftOrigin).map(([alias]) => alias);
  if (aliases.length) {
    const graph = projection(pipeline, bindings, {});
    // In a comparison the world board follows data from the selected world.
    // A Python ordering edge alone cannot make another telescope its participant.
    if(aliases.length<Object.keys(bindings).length){
      const linked=new Set(aliases);
      // Include both directions of data flow. A model may use a dataset built
      // from another input, and that dataset can also feed a benchmark.
      const adjacent=new Map(graph.nodes.map(node=>[node.id,[] as string[]]));
      for(const edge of graph.edges)if(edge.id.startsWith('data:')){
        adjacent.get(edge.source)!.push(edge.target);
        adjacent.get(edge.target)!.push(edge.source);
      }
      for(const id of linked)for(const related of adjacent.get(id) ?? [])linked.add(related);
      graph.nodes=graph.nodes.filter(n=>linked.has(n.id));
      graph.edges=graph.edges.filter(e=>linked.has(e.source) && linked.has(e.target));
    }
    const depths = dependencyDepths(graph.nodes, graph.edges), lanes = new Map<number, number>();
    // Follow whole-object inputs only. An ordering dependency or an unrelated script does not carry the profile.
    const stages=new Map<string,string>(aliases.map(alias=>[alias,'world']));
    const selectedDetector=new Map<string, typeof detectors[number]>();
    if(scienceProfile || detectors.length){
      let previous=Object.keys(bindings).at(-1);
      const objectInputs=new Map<string,string|undefined>();
      for(const [key,step] of Object.entries(pipeline.steps)){
        objectInputs.set(key,step.obj===undefined ? previous : typeof step.obj==='string' && step.obj.startsWith('@') ? step.obj.slice(1) : undefined);
        previous=key;
      }
      for(const n of [...graph.nodes].sort((a,b)=>(depths.get(a.id)??0)-(depths.get(b.id)??0))){
        const step=pipeline.steps[n.id];
        if(!step)continue;
        const object=objectInputs.get(n.id) ?? '';
        const parent=stages.get(object);
        const op=step.operation==='run_task' ? step.attributes?.task ?? step.task : step.operation;
        if(parent==='world' && op==='prepare')stages.set(n.id,'intent');
        if(parent==='world' && op==='bind_experiment_system')stages.set(n.id,'bound');
        if(parent==='bound' && op==='compile_experiment_system')stages.set(n.id,'intent');
        const trainedProposal=op==='propose' && (step.attributes?.training_run ?? step.training_run);
        if(parent==='intent' && op==='propose' && (step.attributes?.model_entry ?? step.model_entry))stages.set(n.id,'proposal');
        if(parent==='proposal' && (op==='check'||op==='repair'))stages.set(n.id,'plan');
        if((parent==='intent' && (op==='schedule'||trainedProposal)) || (parent==='plan' && (op==='check'||op==='repair')))stages.set(n.id,'plan');
        if(parent==='plan' && op==='simulate')stages.set(n.id,'execution');
        if(parent==='execution' && op==='synthesize' && scienceProfile)stages.set(n.id,'measurements');
        if(parent==='execution' && op==='synthesize_instrument'){
          const instrument=step.attributes?.instrument_id ?? step.instrument_id;
          const input=step.attributes?.input_ref ?? step.input_ref;
          const matches=detectors.filter(d=>d.instrument===instrument &&
            (input ? d.input===input : new Set(modelBindings.map(b=>b.input_ref)).size===1));
          if(matches.length===1){
            stages.set(n.id,'measurements');
            selectedDetector.set(n.id,matches[0]);
          }
        }
        if(parent==='measurements' && op==='infer'){
          stages.set(n.id,'estimate');
          const detector=selectedDetector.get(object);
          if(detector)selectedDetector.set(n.id,detector);
        }
      }
    }
    const visible = graph.nodes.filter(node => !aliases.includes(node.id));
    const firstDepth = visible.length ? Math.min(...visible.map(node => depths.get(node.id) ?? 0)) : 0;
    // Fold long calculation chains on the world board while preserving stored positions.
    const levels=new Map<number,number>();
    for(const node of visible){
      const level=(depths.get(node.id) ?? 0)-firstDepth;
      levels.set(level,(levels.get(level) ?? 0)+1);
    }
    const last=Math.max(0,...levels.keys()), height=last>=9?7:last+1;
    const columns=[0];
    for(let level=height;level<=last;level+=height){
      const width=Math.max(1,...Array.from({length:height},(_,i)=>levels.get(level-height+i) ?? 0));
      columns.push(columns.at(-1)!+width);
    }
    const remap = (id: string) => aliases.includes(id) ? 'world' : 'calculation:' + id;
    for (const node of graph.nodes) {
      if (aliases.includes(node.id)) continue;
      const depth = depths.get(node.id) ?? 0, lane = lanes.get(depth) ?? 0;
      lanes.set(depth, lane + 1);
      const levelIndex=depth-firstDepth, column=Math.floor(levelIndex/height);
      const reverse=column%2===1, row=reverse?height-1-levelIndex%height:levelIndex%height;
      const step = pipeline.steps[node.id];
      const task = step?.attributes?.task ?? step?.task;
      const trainingModule=step?.operation==='train' ? step.attributes?.module ?? step.module : null;
      const level = task==='optimize_experiment_system' ? 'L1' : step?.operation==='train' || (step?.operation==='propose' && (step.attributes?.model_entry ?? step.model_entry)) ? 'L5'
        : step?.operation === 'schedule' || (step?.operation==='propose' && (step.attributes?.training_run ?? step.training_run)) ? 'L2' : step?.operation === 'simulate' ? 'L3'
        : ['synthesize', 'infer'].includes(step?.operation) || task === 'synthesize_instrument' ? 'L4' : '';
      const stage=stages.get(node.id);
      const detector=selectedDetector.get(node.id);
      const provider=stage==='measurements'?(detector?.observation ?? scienceProfile?.observation)
        :stage==='estimate'?(detector?.science ?? scienceProfile?.science):undefined;
      if(stage==='measurements')edges.push({id:'profile-step:'+node.id,source:detector?.node ?? profileId,sourceHandle:detector?'measurement':'profile-out',
        target:remap(node.id),targetHandle:'profile-in',className:'world-edge-measurement',deletable:false});
      nodes.push({ ...node, id: remap(node.id), type: 'world', position: positions[remap(node.id)] ?? { x: 1320 + offsetX + (columns[column]+lane) * 280, y: 20 + row * 140 },
        data: { kind: step ? 'operation' : 'input', ref: node.id, reversePorts:reverse, profilePort:stage==='measurements', label: step ? workflowNames[String(task ?? step.operation)] ?? step.operation : node.id,
          subtitle: trainingModule ? 'Внешнее обучение, '+trainingModule : provider ? ((stage==='measurements'?'Модель измерений':(scienceProfile?.estimate?.title ?? 'Оценивание'))+', '+provider) : task === 'bind_experiment_system' ? 'Привязать приборы и цели' : task === 'compile_experiment_system' ? 'Подготовить программу целей' : task ?? (step ? 'Операция MSB' : labelFor(bindings[node.id])), description: step ? [level,step.operation,stepLabel(node.id)].filter(Boolean).join(' ') : node.id } });
    }
    edges.push(...graph.edges.map(edge => ({ ...edge, id: 'calculation:' + edge.id, source: remap(edge.source), target: remap(edge.target),
      sourceHandle: 'data-out', targetHandle: 'data-in', className: 'world-edge-data' })));
  }
  for (const edge of edges) {
    if (edge.markerEnd || edge.className === 'world-edge-member') continue;
    const color = edge.className === 'world-edge-mount' ? '#378c92' : edge.className === 'world-edge-data' ? '#91621e' : '#7867ac';
    edge.markerEnd = {type:MarkerType.ArrowClosed, color, width:9, height:9};
  }
  const visibleEdges = boardEdges(nodes, edges);
  if (visibleEdges.length !== edges.length) nodes.find(node => node.id === 'world')!.data.description += ', Не разрешены связи: ' + (edges.length - visibleEdges.length);
  return { nodes, edges: visibleEdges };
}

export function replaceWorldInputs(world: World, names: ReadonlyMap<string,string>): World {
  if (!names.size) return world;
  const updated = structuredClone(world);
  function replace(record: Record<string,unknown>) {
    for (const [key, value] of Object.entries(record)) {
      if (key === 'input_ref' && typeof value === 'string' && names.has(value)) record[key] = names.get(value);
      else if (value && typeof value === 'object') replace(value as Record<string,unknown>);
    }
  }
  replace(updated.data);
  const joint = updated.data.joint_science;
  if (joint?.observation === 'array_visibility') {
    const participants = joint.config?.participants ?? {};
    for (const [name, copy] of names) {
      const station = participants[name];
      if (copy !== name && station && typeof station === 'object' && !Array.isArray(station) &&
          !Object.hasOwn(station, 'station_id') && !Object.hasOwn(station, 'input_ref')) {
        station.input_ref = copy;
      }
    }
  }
  return updated;
}

export function attachModel(world: World, componentId: string, inputRef: string) {
  const result = structuredClone(world);
  result.data.model_bindings ??= [];
  const existing = result.data.model_bindings.findIndex(row => row.component_id === componentId);
  const binding = { component_id: componentId, input_ref: inputRef, object_id: '' };
  if (existing >= 0) result.data.model_bindings[existing] = binding;
  else result.data.model_bindings.push(binding);
  return result;
}

export function mountComponent(world: World, instrumentId: string, carrierId: string) {
  const instrument = world.data.components.find(item => item.id === instrumentId);
  const carrier = world.data.components.find(item => item.id === carrierId);
  if (!instrument?.roles.some(role => ['instrument', 'transmitter', 'receiver'].includes(role)) || !carrier?.roles.includes('carrier') || instrumentId === carrierId) {
    throw new Error('Размещение связывает прибор с отдельным носителем.');
  }
  const result = structuredClone(world);
  if (result.data.mounts.some(row => row.instrument_id === instrumentId)) throw new Error('Размещение этого прибора уже задано; измените существующую связь.');
  result.data.mounts.push({ instrument_id: instrumentId, carrier_id: carrierId, position_m: [null, null, null], quaternion_wxyz: [null, null, null, null] });
  return result;
}

export function addL2L3(pipeline: Pipeline, alias: string) {
  const result = structuredClone(pipeline);
  const ids: string[] = [];
  for (const base of ['program', 'plan_L2', 'execute_L3']) {
    let id = base, index = 2;
    while (result.steps[id] || ids.includes(id) || id === alias) id = base + '_' + index++;
    ids.push(id);
  }
  result.steps[ids[0]] = { operation: 'prepare', obj: '@' + alias, attributes: {}, after: [] };
  result.steps[ids[1]] = { operation: 'schedule', obj: '@' + ids[0], attributes: {}, after: [ids[0]] };
  result.steps[ids[2]] = { operation: 'simulate', obj: '@' + ids[1], attributes: {}, after: [ids[1]] };
  return result;
}

export function removeComponent(world: World, id: string) {
  const connectionIds = new Set(world.data.connections.filter(row => row.transmitter_id === id || row.receiver_id === id).map(row => row.id));
  if ((world.data.observations ?? []).some((row: any) => row.target_id === id || row.instrument_ids?.includes(id))
      || (world.data.transfers ?? []).some((row: any) => row.instrument_ids?.includes(id) || connectionIds.has(row.connection_id))
      || (world.data.state_conditions ?? []).some((row: any) => row.component_id === id)
      || (world.data.optimization?.variables ?? []).some((row: any) => row.component_id === id)) {
    throw new Error('Объект используется в программе или условиях. Сначала измените эти явные ссылки.');
  }
  const result = structuredClone(world);
  result.data.components = result.data.components.filter(row => row.id !== id);
  result.data.mounts = result.data.mounts.filter(row => row.instrument_id !== id && row.carrier_id !== id);
  result.data.connections = result.data.connections.filter(row => !connectionIds.has(row.id));
  result.data.model_bindings = (result.data.model_bindings ?? []).filter(row => row.component_id !== id);
  return result;
}
