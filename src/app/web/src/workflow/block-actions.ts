import {diagnosticText} from '../../../ide_extension/presentation.cjs';
import {appendOperation, references, type Pipeline} from './graph.ts';
import type {World} from '../world/world.ts';

type Bindings=Record<string,string>;

function objectOf(pipeline:Pipeline,bindings:Bindings,key:string){
  const step=pipeline.steps[key];
  if (step.obj!==undefined) return step.obj;
  const ids=Object.keys(pipeline.steps), index=ids.indexOf(key);
  const previous=index ? ids[index-1] : Object.keys(bindings).at(-1);
  return previous?'@'+previous:null;
}

export function duplicateBlock(pipeline:Pipeline,bindings:Bindings,key:string) {
  if (Object.hasOwn(bindings,key)) throw Error(diagnosticText('2070_UI_INPUT_COPY_FORBIDDEN: Один вход можно соединить с несколькими шагами. Чтобы объявить новый вход, измените программу в IDE.'));
  if (!Object.hasOwn(pipeline.steps,key)) throw Error(diagnosticText('2178_UI_STEP_REQUIRED: Выберите операцию на схеме.'));
  const copy=structuredClone(pipeline.steps[key]);
  // Use the sequence tail from appendOperation. The source of a copy's data
  // is independent of where the copy runs in the Python section.
  const next=appendOperation(pipeline,bindings,copy);
  const after=next.pipeline.steps[next.id].after;
  next.pipeline.steps[next.id]={...copy,after,obj:objectOf(pipeline,bindings,key)};
  return {...next,bindings};
}

export function duplicateComponent(world:World,key:string) {
  const result=structuredClone(world), {components,mounts}=result.data;
  const base=components.find(c=>c.id===key);
  if (!base) throw Error(diagnosticText('2191_UI_WORLD_OBJECT_REQUIRED: Выберите объект в составе мира.'));
  const ids=new Set(components.map(c=>c.id)), titles=new Set(components.map(c=>c.title));
  let i=1;
  while (ids.has(base.kind+'_'+i) || titles.has(base.title+' (копия '+i+')')) i++;
  const id=base.kind+'_'+i;
  // A model identity cannot belong to two physical components. Leave the
  // original assignments, observations, and transmissions untouched.
  const {input_ref:_,...copy}=structuredClone(base);
  components.push({...copy,id,title:base.title+' (копия '+i+')'});
  const mount=mounts.find(row=>row.instrument_id===key);
  if (mount) mounts.push({...structuredClone(mount),instrument_id:id});
  return {world:result,id};
}

export function disconnectBlock(pipeline:Pipeline,bindings:Bindings,edgeId:string):Pipeline {
  // The world projection prefixes computation edges. IDs may themselves
  // contain colons, so resolve the pair against the actual step and input IDs.
  const id=edgeId.replace(/^calculation:/,'');
  const known=new Set([...Object.keys(pipeline.steps),...Object.keys(bindings)]);
  if (!/^(data|order):/.test(id)) throw Error(diagnosticText('2172_UI_STEP_EDGE_REQUIRED: Выберите связь между отдельными шагами.'));
  const pair=id.slice(id.indexOf(':')+1);
  const targets=Object.keys(pipeline.steps).filter(key=>pair.endsWith(':'+key) && known.has(pair.slice(0,-key.length-1)));
  if (targets.length!==1) throw Error(diagnosticText('2173_UI_STEP_EDGE_STALE: Связь изменилась. Выберите её ещё раз.'));
  const target=targets[0],source=pair.slice(0,-target.length-1);
  const {after,obj,operation,...params}=pipeline.steps[target];
  if (references(params,known).includes(source))
    throw Error(diagnosticText('2177_UI_STEP_PARAMETER_DEPENDENCY: Результат используется в параметрах операции. Сначала измените ссылку в настройках.'));
  if (objectOf(pipeline,bindings,target)!=='@'+source)
    throw Error(diagnosticText('2176_UI_STEP_ORDER_FIXED: Эта связь сохраняет порядок выполнения или передаёт поле объекта. Измените её в IDE.'));
  return {...pipeline,steps:{...pipeline.steps,[target]:{...pipeline.steps[target],obj:null}}};
}

export function disconnectWorld(world:World,edgeId:string):World {
  const result=structuredClone(world);
  const {mounts,connections,transfers=[],model_bindings:bindings=[],observations=[],state_conditions=[],optimization}=result.data;
  const used=new Set(transfers.map((row:{connection_id:string})=>row.connection_id));
  if (edgeId.startsWith('connection:')){
    const index=connections.findIndex(row=>'connection:'+row.id===edgeId);
    if (index<0) throw Error(diagnosticText('2098_UI_LINK_STALE: Выберите линию передачи ещё раз.'));
    if (used.has(connections[index].id)) throw Error(diagnosticText('2097_UI_LINK_IN_USE: Линия нужна для передачи данных. Сначала измените задание передачи.'));
    connections.splice(index,1);
    return result;
  }
  const link=/^(mount|binding):(0|[1-9]\d*)$/.exec(edgeId);
  if (!link) throw Error(diagnosticText('2189_UI_WORLD_EDGE_FIXED: Эту связь задаёт состав мира. Выберите крепление, вход модели или линию передачи.'));
  const index=Number(link[2]), mount=link[1]==='mount';
  const rows=mount?mounts:bindings;
  if (!rows[index]) throw Error(diagnosticText('2190_UI_WORLD_EDGE_STALE: Связь изменилась. Выберите её ещё раз.'));
  const component=mount?rows[index].instrument_id:rows[index].component_id;
  const roles=result.data.components.find(c=>c.id===component)?.roles ?? [];
  if (mount && roles.includes('instrument') && !roles.includes('carrier'))
    throw Error(diagnosticText('1953_UI_CARRIER_REQUIRED: Прибору нужен носитель. Выберите другой носитель в настройках крепления.'));
  if (connections.some(row=>used.has(row.id) && [row.transmitter_id,row.receiver_id].includes(component))
      || transfers.some((row:{instrument_ids:string[]})=>row.instrument_ids?.includes(component)))
    throw Error(diagnosticText('2184_UI_TRANSFER_EDGE_IN_USE: Связь нужна для передачи данных. Сначала измените задание передачи.'));
  if (!mount && (observations.some((row:{target_id:string;instrument_ids:string[]})=>row.target_id===component || row.instrument_ids?.includes(component))
      || state_conditions.some((row:{component_id:string})=>row.component_id===component)
      || optimization?.variables?.some((row:{component_id:string})=>row.component_id===component)))
    throw Error(diagnosticText('2117_UI_MODEL_IN_USE: Модель нужна для наблюдения или условия. Выберите замену в настройках привязки.'));
  rows.splice(index,1);
  return result;
}
