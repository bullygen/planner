import {readableName} from '../presentation.ts';
import { useEffect, useMemo, useState } from 'react';
import { Background, Controls, Handle, Position, ReactFlow, useNodesState, useNodesInitialized, useReactFlow } from '@xyflow/react';
import type { Node, NodeProps } from '@xyflow/react';
import type { Entity } from '../api.ts';
import type { Pipeline, Positions } from '../workflow/graph.ts';
import { compatibleTargets } from './world-composition.ts';
import { worldProjection } from './world.ts';
import type { World, WorldSelection } from './world.ts';
import type { WorldActions } from './world-tools.tsx';
import GoalsTable from './goals-table.tsx';

function WorldNode({ data, isConnectable }: NodeProps) {
  const roles = (data.roles ?? []) as string[];
  const incoming = (data.incomingLinks ?? []) as string[];
  return <div className={'world-node world-node-' + (data.kind==='ground_drive'?'model':data.kind==='science_profile'?'instrument_model':data.kind)}>
    <small>{readableName(data.subtitle,'')}</small><strong>{readableName(data.label,'Объект')}</strong>
    <small>{readableName(data.description,'')}</small>
    {(data.kind === 'model' || data.kind === 'ground_drive') && <Handle id="model" type="source" position={Position.Right} isConnectable={isConnectable && data.kind==='model'} />}
    {data.kind==='science_profile' && <>
      <Handle id="participants" type="target" position={Position.Left} isConnectable={false}/>
      <Handle id="profile-out" type="source" position={Position.Right} isConnectable={false}/>
    </>}
    {data.kind === 'instrument_model' && <Handle id="measurement" type="source" position={Position.Right} isConnectable={false} />}
    {data.kind === 'component' && <>
      <Handle id="model" type="target" position={Position.Left} isConnectable={isConnectable} />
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
      <Handle id="data-out" type="source" position={Position.Right} isConnectable={false} /></>}
    {data.kind === 'goals' && <Handle id="goals" type="source" position={Position.Top} isConnectable={false} />}
    {['operation', 'input'].includes(String(data.kind)) && <>
      {data.profilePort===true && <Handle id="profile-in" type="target" position={Position.Left} isConnectable={false}/>}
      {data.kind === 'operation' && <Handle id="data-in" type="target" position={data.reversePorts?Position.Bottom:Position.Top} isConnectable={false} />}
      <Handle id="data-out" type="source" position={data.reversePorts?Position.Top:Position.Bottom} isConnectable={false} />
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

export default function WorldBoard({ world, pipeline, bindings, positions, items, editable, select, connect, move, visibleModels, actions }:
  { world: World | null; pipeline: Pipeline; bindings: Record<string, string>; positions: Positions; items: Record<string, Entity>;
    editable: boolean; select: (value: WorldSelection) => void; connect: (source: string, target: string, kind: string) => void;
    move: (value: Positions) => void; visibleModels: string[]; actions: WorldActions }) {
  const [port, setPort] = useState<{source:string; kind:string} | null>(null);
  const [targetFilter, setTargetFilter] = useState('');
  const targets = useMemo(()=>!world || !port ? [] : port.kind==='model' ? world.data.components :
    compatibleTargets(world,port.source.slice('component:'.length),port.kind),[world,port]);
  const [goalsOpen, setGoalsOpen] = useState(false);
  const graph = useMemo(() => world ? worldProjection(world, pipeline, bindings, positions, items, visibleModels, actions.context?.catalogue.engines) : { nodes: [], edges: [] }, [world, pipeline, bindings, positions, items, visibleModels, actions.context?.catalogue.engines]);
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>(graph.nodes);
  useEffect(() => setNodes(graph.nodes), [graph]);
  return <div className="canvas world-canvas" aria-label="Мир, модели и вычисления">
    <ReactFlow nodes={nodes} edges={graph.edges} nodeTypes={types} onNodesChange={onNodesChange} minZoom={0.1}
      fitView fitViewOptions={{ maxZoom: 1, padding: 40 }} deleteKeyCode={null} nodesConnectable={editable} nodesDraggable={!actions.privatePreview}
      onConnectStart={(_,params)=>{setTargetFilter(''); setPort(params.handleType==='source' && params.nodeId && params.handleId
        ? {source:params.nodeId, kind:params.handleId} : null);}}
      isValidConnection={edge=>{
        if (!world || !edge.source || !edge.target) return false;
        if (edge.sourceHandle==='model') return edge.source.startsWith('model:') && edge.target.startsWith('component:') && edge.targetHandle==='model';
        const expected = edge.sourceHandle==='mount' ? 'carrier' : 'link-in';
        return edge.target.startsWith('component:') && edge.targetHandle?.split(':')[0]===expected
          && compatibleTargets(world,edge.source.slice('component:'.length),edge.sourceHandle ?? '').some(c=>'component:'+c.id===edge.target);
      }}
      onPaneClick={()=>setPort(null)}
      onNodeDragStop={(_, node) => move({ ...positions, [node.id]: node.position })}
      onNodeClick={(_, node) => node.data.kind === 'goals' ? setGoalsOpen(true)
        : select({ section: String(node.data.kind), id: String(node.data.ref ?? 'world') })}
      onEdgeClick={(_, edge) => {
        const [section, ...rest] = edge.id.split(':');
        if (['mount', 'connection', 'binding'].includes(section)) select({ section, id: rest.join(':') });
        if (section === 'measurement') select({ section: 'instrument_model', id: rest.join(':') });
      }}
      onConnect={edge => { setPort(null); if (edge.source && edge.target) connect(edge.source, edge.target, edge.sourceHandle ?? ''); }}>
      <FitWorld identity={(world?.name ?? '') + ':' + graph.nodes.map(node => node.id).join('|')} />
      <Background /><Controls fitViewOptions={{ padding: 40, maxZoom: 1 }} />
    </ReactFlow>
    {world && port && <div className="world-port-targets" aria-label="Совместимые объекты">
      <strong>{port.kind==='mount'?'Установить на носитель':port.kind==='link-out'?'Передать на приёмник':'Подключить модель к объекту'}</strong>
      {targets.length>24 && <label>Найти объект<input type="search" value={targetFilter} onChange={event=>setTargetFilter(event.target.value)}/></label>}
      {!targets.length && <span>В составе нет подходящего объекта.</span>}
      {targets.filter(c=>!targetFilter || (c.title+' '+c.id).toLocaleLowerCase().includes(targetFilter.toLocaleLowerCase())).slice(0,24).map(c=>
        <button key={c.id} onClick={()=>{connect(port.source,'component:'+c.id,port.kind); setPort(null);}}>{readableName(c.title,'Объект')}</button>)}
      <button onClick={()=>setPort(null)}>Закрыть</button></div>}
    <div className="world-legend"><span>Состав</span><span>Привязка модели</span><span>Размещение</span><span>Передача данных на приёмник</span><span>Данные L2/L3</span><span>Модель измерений</span></div>
    {world && <button className="goals-open" onClick={() => setGoalsOpen(true)}>Программа действий</button>}
    {world && goalsOpen && <GoalsTable entity={world} close={() => setGoalsOpen(false)} actions={actions} />}
    {!world && <p className="canvas-hint">Откройте состав проекта или создайте мир в панели «Объекты».</p>}
  </div>;
}
