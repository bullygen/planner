import {useBoard} from '../workflow/board-controls.tsx';
import {readableName} from '../presentation.ts';
import { useEffect, useMemo, useState, useRef } from 'react';
import { Background, Controls, Handle, Position, ReactFlow, useNodesInitialized, useReactFlow } from '@xyflow/react';
import type { Node, NodeProps, ReactFlowInstance } from '@xyflow/react';
import type { Entity } from '../api.ts';
import type { Pipeline, Positions } from '../workflow/graph.ts';
import { droppedNode } from '../workflow/typed-graph.ts';
import { compatibleTargets, worldWire } from './world-composition.ts';
import { worldProjection } from './world.ts';
import type { World, WorldSelection } from './world.ts';
import { componentKinds, type WorldActions } from './world-tools.tsx';

function WorldNode({ data, isConnectable }: NodeProps) {
  const roles = (data.roles ?? []) as string[];
  const incoming = (data.incomingLinks ?? []) as string[];
  return <div className={'world-node world-node-' + (data.kind==='ground_drive'?'model':data.kind==='science_profile'?'instrument_model':data.kind)}>
    <small>{readableName(data.subtitle,'')}</small><strong>{readableName(data.label,'Объект')}</strong>
    <small>{readableName(data.description,'')}</small>
    {(data.kind === 'model' || data.kind === 'ground_drive') && <Handle id="model" title="Протяните к объекту модели" type="source" position={Position.Right} isConnectable={isConnectable && data.kind==='model'} />}
    {data.kind==='science_profile' && <>
      <Handle id="participants" type="target" position={Position.Left} isConnectable={false}/>
      <Handle id="profile-out" type="source" position={Position.Right} isConnectable={false}/>
    </>}
    {data.kind === 'instrument_model' && <Handle id="measurement" type="source" position={Position.Right} isConnectable={false} />}
    {data.kind === 'component' && <>
      <Handle id="model" title="Вход модели" type="target" position={Position.Left} isConnectable={isConnectable} />
      <Handle id="member" type="source" position={Position.Right} isConnectable={false} />
      {roles.includes('carrier') && <Handle id="carrier" title="Носитель для прибора" type="target" position={Position.Bottom} isConnectable={isConnectable} />}
      {roles.some(role => ['instrument', 'transmitter', 'receiver'].includes(role)) && <Handle id="mount" title="Крепление на носителе" type="source" position={Position.Top} isConnectable={isConnectable} />}
      {roles.includes('transmitter') && <Handle id="link-out" title="Передача на приёмник" type="source" position={Position.Bottom} isConnectable={isConnectable} />}
      {roles.includes('receiver') && (incoming.length ? incoming : ['']).map((id,i)=>
        <Handle key={id} id={i===0?'link-in':'link-in:'+id} title="Вход линии передачи" type="target" position={Position.Top}
          style={{left:(100*(i+1)/(Math.max(1,incoming.length)+1))+'%'}} isConnectable={isConnectable} />)}
    </>}
    {data.kind === 'system' && <><Handle id="member" type="target" position={Position.Left} isConnectable={false} />
      <Handle id="goals" type="target" position={Position.Bottom} isConnectable={false} />
      <Handle id="data-out" title="Протяните к операции" type="source" position={Position.Right} isConnectable={isConnectable} /></>}
    {data.kind === 'goals' && <Handle id="goals" type="source" position={Position.Top} isConnectable={false} />}
    {['operation', 'input'].includes(String(data.kind)) && <>
      {data.profilePort===true && <Handle id="profile-in" type="target" position={Position.Left} isConnectable={false}/>}
      {data.kind === 'operation' && <Handle id="data-in" title="Вход операции" type="target" position={data.reversePorts?Position.Bottom:Position.Top} isConnectable={isConnectable} />}
      <Handle id="data-out" title="Протяните к следующей операции" type="source" position={data.reversePorts?Position.Top:Position.Bottom} isConnectable={isConnectable} />
    </>}
  </div>;
}
const types = { world: WorldNode };

function FitWorld({ identity }: { identity: string }) {
  const initialized = useNodesInitialized();
  const { fitView } = useReactFlow();
  useEffect(() => {
    if (!initialized) return;
    const frame = requestAnimationFrame(() => { void fitView({ padding: 40, maxZoom: 1 }); });
    return () => cancelAnimationFrame(frame);
  }, [initialized, identity, fitView]);
  return null;
}

export default function WorldBoard({ world, pipeline, bindings, positions, items, editable, select, connect, move, visibleModels, actions, draftOrigin, clear, canConnect, checkConnection }:
  { world: World | null; pipeline: Pipeline; bindings: Record<string, string>; positions: Positions; items: Record<string, Entity>;
    draftOrigin?:string; clear:()=>void; canConnect:(source:string,target:string)=>boolean;
    checkConnection:(source:string,target:string)=>Promise<void>; editable: boolean; select: (value: WorldSelection) => void; connect: (source: string, target: string, kind: string) => void;
    move: (value: Positions) => void; visibleModels: string[]; actions: WorldActions }) {
  const view = useRef<ReactFlowInstance<Node> | null>(null);
  const [port, setPort] = useState<{source:string; kind:string} | null>(null);
  const [targetFilter, setTargetFilter] = useState('');
  const targets = useMemo(()=>!world || !port ? [] : port.kind==='model' ? world.data.components :
    compatibleTargets(world,port.source.slice('component:'.length),port.kind),[world,port]);
  const graph = useMemo(() => world ? worldProjection(world, pipeline, bindings, positions, items, visibleModels, actions.context?.catalogue.engines, draftOrigin) : { nodes: [], edges: [] }, [world, pipeline, bindings, positions, items, visibleModels, actions.context?.catalogue.engines,draftOrigin]);
  const aliases=Object.keys(bindings).filter(key=>bindings[key]===world?.name || bindings[key]===draftOrigin);
  const calculation=(id:string)=>id==='world' && aliases.length===1 ? aliases[0]
    : id.startsWith('calculation:') ? id.slice('calculation:'.length) : '';
  function valid(source:string,target:string,kind:string,handle?:string|null){
    if (!world || !editable) return false;
    if (kind==='data-out') return (!handle || handle==='data-in') && !!calculation(source) &&
      target.startsWith('calculation:') && canConnect(calculation(source),calculation(target));
    return worldWire(world,source,target,kind,handle);
  }
  function wire(source:string,target:string,kind:string){
    setPort(null);
    if (kind==='data-out') void checkConnection(calculation(source),calculation(target));
    else connect(source,target,kind);
  }
  const board=useBoard({graph,positions,move,
    focus:graph.nodes.find(n=>n.data.kind===actions.selection?.section && n.data.ref===actions.selection?.id)?.id,
    compatible:(from,id)=>{
      if(!from.nodeId || !from.handleId)return false;
      if(from.handleType==='source')return valid(from.nodeId,id,from.handleId);
      const output=sourcePort(from.handleId);
      return !!output && valid(id,from.nodeId,output,from.handleId);
    },
    clear:()=>{setPort(null);clear();},
    inspect:node=>node.data.kind==='goals'?actions.openGoals():select({section:String(node.data.kind),id:String(node.data.ref??'world')}),
    inspectEdge:edge=>{
      const [section,...rest]=edge.id.split(':');
      if(['mount','connection','binding'].includes(section))select({section,id:rest.join(':')});
      if(section==='measurement')select({section:'instrument_model',id:rest.join(':')});
    }});
  // A library preview never changes the graph's actual selection or its saved position.
  const related=new Set(actions.highlighted);
  if(!related.size&&actions.selection){
    const selected=actions.selection;
    const focus=graph.nodes.find(n=>n.data.kind===selected.section&&n.data.ref===selected.id)?.id;
    const wireId=selected.section+':'+selected.id;
    for(const edge of graph.edges){
      if(edge.id===wireId || (focus&&focus!=='world'&&edge.source!=='world'&&edge.target!=='world'&&
        (edge.source===focus||edge.target===focus))){
        related.add(edge.source);related.add(edge.target);
      }
    }
  }
  const visible=(id:string)=>related.has(id);
  const nodes=board.props.nodes?.map(node=>visible(node.id)?{...node,className:((node.className??'')+' world-related').trim()}:node);
  const edges=board.props.edges?.map(edge=>visible(edge.source)&&visible(edge.target)?
    {...edge,className:((edge.className??'')+' world-related-edge').trim()}:edge);
  function sourcePort(id?:string|null){
    return ({carrier:'mount',model:'model','link-in':'link-out','data-in':'data-out'} as Record<string,string>)[id?.split(':')[0]??''];
  }
  return <div className="canvas world-canvas" aria-label="Мир, модели и вычисления">
    <ReactFlow {...board.props} nodes={nodes} edges={edges} nodeTypes={types} minZoom={0.1}
      fitView fitViewOptions={{ maxZoom: 1, padding: 40 }} deleteKeyCode={null} nodesConnectable={editable} nodesDraggable={editable}
      onInit={instance=>{view.current=instance;}}
      onDragOver={event=>{
        if (editable && world && event.dataTransfer.types.includes('application/x-aps-component')) event.preventDefault();
      }}
      onDrop={event=>{
        const kind=event.dataTransfer.getData('application/x-aps-component');
        const item=componentKinds.find(entry=>entry.kind===kind);
        if (!editable || !item || !world || !view.current) return;
        event.preventDefault();
        const point=view.current.screenToFlowPosition({x:event.clientX,y:event.clientY});
        actions.addComponent(item.kind,item.roles,item.title,{x:point.x-115,y:point.y-45});
      }}
      onConnectStart={(event,params)=>{board.props.onConnectStart?.(event,params);setTargetFilter(''); setPort(params.handleType==='source' && params.nodeId && params.handleId && params.handleId!=='data-out'
        ? {source:params.nodeId, kind:params.handleId} : null);}}
      isValidConnection={edge=>valid(edge.source,edge.target,edge.sourceHandle ?? '',edge.targetHandle)}
      onConnectEnd={(event,state)=>{
        board.end();
        if (state.isValid || !state.fromHandle) return;
        const id=droppedNode(event);
        if (!id) return;
        const from=state.fromHandle;
        const source=from.type==='source'?from.nodeId:id, target=from.type==='source'?id:from.nodeId;
        const kind=from.type==='source'?from.id:sourcePort(from.id);
        if (kind && valid(source,target,kind)) wire(source,target,kind);
        else setPort(null);
      }}
      onConnect={edge => wire(edge.source,edge.target,edge.sourceHandle ?? '')}>
      <FitWorld identity={(world?.name ?? '') + ':' + graph.nodes.map(node => node.id).join('|')} />
      {board.map}<Background /><Controls fitViewOptions={{ padding: 40, maxZoom: 1 }} />
    </ReactFlow>
    {board.overlay}
    {world && port && <div className="world-port-targets" aria-label="Совместимые объекты">
      <strong>{port.kind==='mount'?'Установить на носитель':port.kind==='link-out'?'Передать на приёмник':'Подключить модель к объекту'}</strong>
      {targets.length>24 && <label>Найти объект<input type="search" value={targetFilter} onChange={event=>setTargetFilter(event.target.value)}/></label>}
      {!targets.length && <span>В составе нет подходящего объекта.</span>}
      {targets.filter(c=>!targetFilter || (c.title+' '+c.id).toLocaleLowerCase().includes(targetFilter.toLocaleLowerCase())).slice(0,24).map(c=>
        <button key={c.id} onClick={()=>{connect(port.source,'component:'+c.id,port.kind); setPort(null);}}>{readableName(c.title,'Объект')}</button>)}
      <button onClick={()=>setPort(null)}>Закрыть</button></div>}
    <div className="world-legend"><span>Состав</span><span>Привязка модели</span><span>Размещение</span><span>Передача данных на приёмник</span><span>Данные L2/L3</span><span>Модель измерений</span></div>
    {!world && <p className="canvas-hint">Откройте состав проекта или создайте мир в панели «Объекты».</p>}
  </div>;
}
