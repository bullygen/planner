import {methodInput,trainingMethod} from './forms/blocks/methods.ts';
import {SearchFields,BuiltinFields,IntentOptimizer,searchId} from './forms/l1-fields.tsx';
import {searchOf} from './forms/population.ts';
import {StepFields} from './forms/blocks/step-fields.tsx';
import {canCopyModel,ModelFields} from './forms/blocks/model-fields.tsx';
import {workflowNames,blockTitle} from './forms/blocks/fields.ts';
import {BoardCommands,useBoard} from './workflow/board-controls.tsx';
import {disconnectBlock,disconnectWorld,duplicateBlock,duplicateComponent} from './workflow/block-actions.ts';
import {MenuButton} from './menu-button.tsx';
import CalendarDays from 'lucide-react/icons/calendar-days';
import Earth from 'lucide-react/icons/earth';
import FileCode from 'lucide-react/icons/file-code';
import ListChecks from 'lucide-react/icons/list-checks';
import Network from 'lucide-react/icons/network';
import Orbit from 'lucide-react/icons/orbit';
import PanelsTopLeft from 'lucide-react/icons/panels-top-left';
import Play from 'lucide-react/icons/play';
import Save from 'lucide-react/icons/save';
import {HistoryPanel} from './projects/project-history.tsx';
import {GitHistory} from './projects/git-history.ts';
import {FolderOpen, BookOpen, Workflow, CodeXml, GitBranch, Ellipsis} from './workspace/editor/icons.ts';
import { requestId } from './request-id.ts';
import GraphSource from './workflow/graph-source.tsx';
import SketchControls,{type ReturnedSketch} from './workflow/sketch-controls.tsx';
import AuthoringLibrary, {type ProfileRef} from './world/authoring-library.tsx';
import WorldSource, {type PhysicalChanges} from './world/world-source.tsx';
import {useWorkspacePreview,type BoardDraft} from './workspace/workspace-preview.ts';
import './workbench-vendors.css';
import { diagnosticText, boardEdges, downloadText, projectLabels, stepLabel, readableName, shownJson, technicalField } from './presentation.ts';
import { Activity, createContext, lazy, Suspense, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { Background, Controls, Handle, MarkerType, Panel, Position, ReactFlow } from '@xyflow/react';
import type { Node, NodeProps, ReactFlowInstance } from '@xyflow/react';
import { useQuery } from '@tanstack/react-query';
import type { RJSFSchema } from '@rjsf/utils';
import { ApiError, branchUrl, projectUrl, request, useBranchRuns } from './api.ts';
import type { ArticleTarget, Branch, Catalogue, Entity, Job } from './api.ts';
import { appendOperation, removeBlock, missingBindings, editParameters, graphPageSize, graphWindow, newPipeline, projection, workflowOverview } from './workflow/graph.ts';
import type { Pipeline, Positions, Saved, Step } from './workflow/graph.ts';
import { useProjectEvents } from './projects/project-events.ts';
import ContractForm from './forms/contract-forms.tsx';
import { canWire, droppedNode, outputPort, connectObject, formatLabel, operationFor, portLabel, trainingStepTitle } from './workflow/typed-graph.ts';
import type { TypeCatalogue, ConnectionCheck, PortOperation } from './workflow/typed-graph.ts';
import TrainingInputs from './forms/training-inputs.tsx';
import RunSettings from './workflow/run-settings.tsx';
import SavedResult from './workflow/saved-result.tsx';
import Comparison from './workflow/comparison.tsx';
import JobLog from './workflow/job-log.tsx';
import { budgetErrors, environmentError, pendingSubmissions, persistSubmission, snapshotSubmission, submissionPrefix } from './workflow/submission.ts';
import type { Budget, EnvironmentChoice, RunOptions, Submission } from './workflow/submission.ts';
import type { DomainContext } from './forms/domain-fields.tsx';
import type { FormCatalogue, FormDescriptor } from './forms/input-contracts.ts';
import { canReadItem, formInput, parseFieldJson } from './forms/input-contracts.ts';
import EdgePanels from './workflow/edge-panels.tsx';
import type { EdgePanel } from './workflow/edge-panels.tsx';
import WorldBoard from './world/world-board.tsx';
import ExamplePicker, { type CreatedExample } from './projects/example-picker.tsx';
import { WorldPalette, WorldInspector } from './world/world-tools.tsx';
import type { WorldActions } from './world/world-tools.tsx';
import { missingWorldFields, modelFormFor } from './world/world-composition.ts';
import type { WorldIssue } from './world/world-composition.ts';
import { addL2L3, attachModel, mountComponent, removeComponent, linkedWorld, replaceWorldInputs } from './world/world.ts';
import type { World, WorldSelection } from './world/world.ts';
import GoalsTable from './world/goals-table.tsx';
import { goalRows, hasGoalCollection, syncSourceRules } from './world/goals.ts';

import AgentAccess from './knowledge/agent-access.tsx';
import {Display} from './knowledge/display.ts';
const Knowledge = lazy(() => import('./knowledge/knowledge.tsx'));
const Calendar = lazy(() => import('./calendar/calendar.tsx'));
const SourceView = lazy(() => import('./workspace/source-view.tsx'));
const boardTitles = {world: 'Мир и модели', pipeline: 'Вычисления', calendar: 'Расписание', goals:'Цели', spatial: 'Карта и орбита'};
type BoardMode = keyof typeof boardTitles;
const boardIcons = {world:Earth,pipeline:Network,calendar:CalendarDays,goals:ListChecks,spatial:Orbit};
type RuntimeCatalogue = { catalogue: { types:TypeCatalogue; operations: Record<string, PortOperation>; engines: Record<string, any>[] };
  input_forms: Record<string, any>; system_inputs: Record<string, any>; form_schemas: Record<string, FormDescriptor> };
type ProposedConnection = { source: string; target: string; pipeline: Pipeline; bindings: Record<string, string>; result: ConnectionCheck };
type GraphDraft = { key: string; pipeline: Pipeline; bindings: Record<string, string>; positions: Positions; baseRevision: string | null;
  saved: { revision: string; name: string; pinned?: boolean } | null; sourceOrigin?: string | null; budget: Budget | null; environment: EnvironmentChoice };

type Operation = { id: string; operation: string; task: string | null; description: string;
  side_effect_class: string; interfaces: string[]; permissions?:string[]; input_types: string[]; result_types: string[];
  parameters_schema: RJSFSchema; parameter_variants?:Record<string,RJSFSchema>; execution_kind: string; provider_id: string; contract_version: string;
  capabilities?: Record<string, unknown> };
type Work = { branch: Branch; fixedInputs: boolean; savedGraph: boolean; pipeline: Pipeline; setPipeline: (value: Pipeline) => void;
  bindings: Record<string, string>; setBindings: (value: Record<string, string>) => void;
  positions: Positions; setPositions: (value: Positions) => void; selected: string | null;
  select: (value: string | null, onBoard?: boolean) => void; operations: Operation[]; editable: boolean; busy: boolean;
  saveEntity: (entity: Entity, jsonOrigin?: string, revision?: string|null, profile?: ProfileRef) => Promise<{ revision: string }>; job: Job | undefined; result: unknown; jobId: string | null;
  runOptions?: RunOptions; environment: EnvironmentChoice; runtime: RuntimeCatalogue | undefined; formDraft: { id: string; data: Record<string, unknown> } | null;
  setFormDraft: (value: { id: string; data: Record<string, unknown> }) => void;
  canConnect:(source:string,target:string)=>boolean; clearWorld:()=>void; draftOrigin?:string;
  checkConnection: (source: string, target: string) => Promise<void>; proposed: ProposedConnection | null;
  acceptConnection: () => void; pending: Submission[]; retry: (submission: Submission) => Promise<void>;
  reconcile: (submission: Submission) => Promise<void>; canRun: boolean;
  formContext?: DomainContext; selectFormDraft: (value: ConfigurationDraft | null) => void;
  copyConfiguration: (value: Entity) => boolean; configDrafts: { key: string; value: ConfigurationDraft }[];
  restoreConfiguration: (key: string) => void; boardMode: BoardMode; calendar: React.ReactNode; goals: React.ReactNode; showGoals: (entity?:Entity)=>void; worldActions: WorldActions;
  worldPositions: Positions; setWorldPositions: (value: Positions) => void; visibleModels: string[];
  worldConnect: (source: string, target: string, kind: string) => void };
type ConfigurationDraft = { id: string; data: Record<string, unknown> };
const Context = createContext<Work | null>(null);
function useWork() { const work = useContext(Context); if (!work) throw new Error(diagnosticText('2186_UI_WORKBENCH_CONTEXT_MISSING: Откройте конструктор в проекте.')); return work; }

function ContractNode({ data, isConnectable }: NodeProps) {
  if (data.overview) return <div className="training-stage">
    {!!data.input && <Handle id="obj" type="target" position={Position.Left} isConnectable={false}/>}
    <button type="button" className="nodrag" aria-label={String(data.label)}>
      <strong>{String(data.label)}</strong>
      <small>{String(data.overview)}</small>
      {data.unavailable === true && <small>Операция недоступна</small>}
    </button>
    <Handle id="result" type="source" position={Position.Right} isConnectable={false}/>
  </div>;
  return <div className="contract-node">
    {!!data.input && <><Handle id="obj" title="Вход операции" type="target" position={data.reversePorts?Position.Right:Position.Left} isConnectable={isConnectable} />
      <small>Вход · {String(data.input)}</small></>}
    <strong>{String(data.label)}</strong><small>Выход · {String(data.output ?? 'Тип не описан')}</small>
    {data.unavailable === true && <small>Операция отсутствует в локальном каталоге</small>}
    {typeof data.openGoals === 'function' && <button className="nodrag" onClick={event => { event.stopPropagation(); (data.openGoals as () => void)(); }}>
      Цели, {String(data.goalCount)}</button>}
    <Handle id="result" title="Протяните к следующей операции" type="source" position={data.reversePorts?Position.Left:Position.Right} isConnectable={isConnectable} />
  </div>;
}
const nodeTypes = { contract: ContractNode };

function placeOperation(work:Work, operation:Operation, position?:{x:number;y:number}) {
  if (!work.editable || work.busy) return;
  const next=appendOperation(work.pipeline, work.bindings, operation, {...work.runtime?.catalogue,
    items:work.branch.project.items, selected:work.selected});
  work.setPipeline(next.pipeline);
  if (position) work.setPositions({...work.positions,[next.id]:position});
  work.select(next.id);
}

function Canvas() {
  const work = useWork();
  const [group, setGroup] = useState(0);
  const fullGraph = useMemo(() => projection(work.pipeline, work.bindings, work.positions),
    [work.pipeline, work.bindings, work.positions]);
  const stages = useMemo(() => workflowOverview(work.pipeline, work.bindings, fullGraph),
    [work.pipeline, work.bindings, fullGraph]);
  const [details, setDetails] = useState<boolean>();
  const stage = stages?.nodes.find(n => Array.isArray(n.data.members) && n.data.members.includes(work.selected));
  const editing = details ?? (!work.savedGraph && !work.worldActions.privatePreview);
  const overview = stage || editing ? null : stages;
  const grouped = fullGraph.nodes.length > 400;
  const pages = Math.ceil(fullGraph.nodes.length / graphPageSize);
  const page = Math.min(group, Math.max(0, pages - 1));
  useEffect(() => {
    if (!grouped || !work.selected) return;
    const index = fullGraph.nodes.findIndex(n => n.id === work.selected);
    if (index >= 0) setGroup(Math.floor(index / graphPageSize));
  }, [work.selected, grouped, fullGraph.nodes]);
  const graph = useMemo(() => {
    const view = overview ?? graphWindow(fullGraph, page);
    const verbs = new Set(Object.values(work.runtime?.catalogue.operations ?? {}).map(row => row.contract.operation));
    const nodes = view.nodes.map(node => {
      const step = work.pipeline.steps[node.id];
      const op = step && operationFor(step, work.runtime?.catalogue.operations ?? {});
      const input = work.branch.project.items?.[work.bindings[node.id]];
      const name=step ? stepLabel(node.id) : work.worldActions.labelFor(work.bindings[node.id] || node.id,'Вход');
      if (overview) {
        const members = node.data.members as string[] | undefined;
        const key = String(step?.attributes?.task ?? step?.task ?? step?.operation ?? input?.type);
        const title = typeof input?.format_id === 'string' ? formatLabel(input.format_id) : workflowNames[key];
        return { ...node, type:'contract', data:{ ...node.data, input: !!(members || step),
          label: members ? node.data.label : title ?? name,
          overview: members ? `Открыть шаги (${members.length})` : title ? name : 'Параметры',
          unavailable: !!work.runtime && (members ?? [node.id]).some(id =>
            work.pipeline.steps[id] && !verbs.has(work.pipeline.steps[id].operation)) } };
      }
      const title=step && (workflowNames[String(step.attributes?.task ?? step.task ?? step.operation)] ?? readableName(step.operation,'Операция'));
      return { ...node, type:'contract', data:{ ...node.data, label: title && title!==name ? title+'\n'+name : name,
        ...(!step && hasGoalCollection(input) ? { goalCount: goalRows(input!).length, openGoals: () => work.showGoals(input!) } : {}),
        unavailable: !!work.runtime && !!step && !verbs.has(step.operation),
        input: step ? portLabel(op?.input_port) : null,
        output: step ? portLabel(op?.output_port) : input && portLabel({types:[input.type],formats:typeof input.format_id==='string'?[input.format_id]:[]}) } };
    });
    const edgeIds = new Set(view.edges.map(edge => edge.id));
    const edges = view.edges.map(edge => {
      const pair = edge.source + ':' + edge.target;
      const combined = edgeIds.has('data:' + pair) && edgeIds.has('order:' + pair);
      return { ...edge, sourceHandle: 'result', targetHandle: 'obj',
        className: combined ? 'combined-dependency' : edge.className,
        markerEnd: {type:MarkerType.ArrowClosed, color:'#486a80', width:10, height:10}, labelStyle:overview ? {fontSize:14} : {fontSize:11}, label: combined
        ? (edge.id === 'order:' + pair ? 'данные и порядок' : undefined) : edge.label };
    });
    return { nodes, edges: boardEdges(nodes, edges) };
  }, [overview, fullGraph, page, work.pipeline, work.bindings, work.runtime, work.branch, work.worldActions.labelFor]);
  const outside = useMemo(() => {
    if (!grouped || !work.selected) return [];
    const inside = new Set(graph.nodes.map(n => n.id));
    if (!inside.has(work.selected)) return [];
    const others = fullGraph.edges.flatMap(e => e.source === work.selected ? [e.target] : e.target === work.selected ? [e.source] : []);
    return [...new Set(others.filter(id => !inside.has(id)))];
  }, [grouped, work.selected, fullGraph.edges, graph.nodes]);
  const board=useBoard({graph,focus:work.selected,positions:work.positions,move:work.setPositions,
    overview:!!overview,clear:()=>work.select(null),
    compatible:(from,id)=>!!from.nodeId && (from.handleType==='source'?work.canConnect(from.nodeId,id):work.canConnect(id,from.nodeId)),
    inspect:node=>{
      if(Array.isArray(node.data.members)){
        setDetails(true);
        work.select(node.data.members[0]);
      }else work.select(node.id);
    }});
  const [view,setView]=useState<ReactFlowInstance<Node>|null>(null);
  useEffect(() => {
    const timer = setTimeout(() => { void view?.fitView({ padding: 40, maxZoom: 1 }); }, 50);
    return () => clearTimeout(timer);
  }, [view, graph.nodes.length, page]);
  return <div className="canvas" aria-label="Схема вычислений">
    <ReactFlow {...board.props} nodeTypes={nodeTypes} elevateEdgesOnSelect={false} minZoom={0.1} fitView fitViewOptions={{ maxZoom: 1, padding: 40 }} onInit={setView}
      nodesConnectable={!overview && work.editable} nodesDraggable={!overview && work.editable && !work.busy} deleteKeyCode={null}
      onDragOver={event=>{
        if (work.editable && !work.busy && event.dataTransfer.types.includes('application/x-aps-operation')) event.preventDefault();
      }}
      onDrop={event=>{
        const id=event.dataTransfer.getData('application/x-aps-operation');
        const operation=work.operations.find(item=>item.id===id);
        if (!view || !operation || !work.editable || work.busy) return;
        event.preventDefault();
        const point=view.screenToFlowPosition({x:event.clientX,y:event.clientY});
        setDetails(true);
        placeOperation(work,operation,{x:point.x-90,y:point.y-50});
      }}
      isValidConnection={({source,target})=>work.canConnect(source,target)}
      onConnectEnd={(event,state)=>{
        board.end();
        if (!state.fromHandle || state.isValid || overview || !work.editable) return;
        const id=droppedNode(event);
        if (!id) return;
        const from=state.fromHandle;
        const source=from.type==='source'?from.nodeId:id, target=from.type==='source'?id:from.nodeId;
        if (work.canConnect(source,target)) void work.checkConnection(source,target);
      }}
      onConnect={connection => {
        if (!work.editable || !connection.source || !connection.target || connection.source === connection.target) return;
        void work.checkConnection(connection.source, connection.target);
      }}>
      {searchOf(work.pipeline) && <Panel position="top-right" className="training-navigation">
        <button aria-pressed={work.selected===searchId} onClick={()=>work.select(searchId)}>
          L1 · Популяции
        </button>
      </Panel>}
      {stages && <Panel position="top-left" className="training-navigation">
        <button onClick={() => { if (!overview) work.select(null); setDetails(!!overview); }}>
          {overview ? 'Все шаги' : 'К этапам'}
        </button>
        {stage && <select aria-label="Шаг этапа" value={work.selected ?? ''} onChange={e=>work.select(e.target.value)}>
          {(stage.data.members as string[]).map(id => {
            const step = work.pipeline.steps[id];
            const title = step.operation === 'train' ? trainingStepTitle(work.pipeline.steps,id) : workflowNames[step.operation];
            return <option key={id} value={id}>{title}, {stepLabel(id)}</option>;
          })}
        </select>}
      </Panel>}
      {grouped && <Panel position="top-center" className="graph-navigation">
        <label>Блоки <select value={page} onChange={e => setGroup(Number(e.target.value))}>
          {Array.from({length:pages}, (_,i) => <option key={i} value={i}>{i*graphPageSize+1}–{Math.min((i+1)*graphPageSize,fullGraph.nodes.length)} из {fullGraph.nodes.length}</option>)}
        </select></label>
        {!!outside.length && <label>Связи с другими группами <select value="" onChange={e => { if(e.target.value) work.select(e.target.value); }}>
          <option value="">Перейти к узлу</option>{outside.map(id => <option key={id} value={id}>{stepLabel(id,'Узел')}</option>)}
        </select></label>}
      </Panel>}
      {board.map}<Background /><Controls fitViewOptions={{ padding: 40, maxZoom: 1 }} />
    </ReactFlow>
    {board.overlay}
    {!graph.nodes.length && <p className="canvas-hint">Добавьте вход из проекта и операцию из палитры.</p>}

  </div>;
}

function MainBoard() {
  const work = useWork();
  return <>
    <Activity mode={work.boardMode === 'calendar' || work.boardMode === 'spatial' ? 'visible' : 'hidden'}>{work.calendar}</Activity>
    <Activity mode={work.boardMode==='goals' ? 'visible' : 'hidden'}>{work.goals}</Activity>
    {work.boardMode === 'pipeline' && <Canvas />}
    {work.boardMode === 'world' && <WorldBoard world={work.worldActions.world} pipeline={work.pipeline}
    bindings={work.bindings} positions={work.worldPositions} move={work.setWorldPositions} visibleModels={work.visibleModels}
    canConnect={work.canConnect} checkConnection={work.checkConnection} draftOrigin={work.draftOrigin} clear={work.clearWorld}
    items={work.branch.project.items ?? {}} editable={work.editable && !work.busy} select={work.worldActions.select} connect={work.worldConnect} actions={work.worldActions} />}
  </>;
}

function boardWorkflow(item: Entity) {
  return item.type === 'PipelineDefinition' && (item.provenance as {input_form?:string} | undefined)?.input_form !== 'analysis_workflow';
}

function ProgramResult(){
  const {pipeline,bindings,busy,editable,setPipeline,fixedInputs}=useWork();
  const steps=Object.keys(pipeline.steps);
  const selected=pipeline.provenance?.python_return;
  if(!steps.length || (selected===undefined && fixedInputs))return null;
  const tuple=Array.isArray(selected);
  const rows=tuple ? selected : selected ? [selected] : [];
  const first=rows[0] ?? steps.at(-1)!;
  const save=(value:string|string[]|null)=>setPipeline({...pipeline,provenance:{...pipeline.provenance,python_return:value}});
  return <details>
    <summary>Результат функции</summary>
    <fieldset disabled={busy || !editable}>
      <legend>Что возвращает run_experiment</legend>
      <label>Форма результата<select aria-label="Форма результата"
        value={selected===undefined?'auto':tuple?'tuple':selected?'one':'none'}
        onChange={event=>save(event.target.value==='none'?null:event.target.value==='tuple'?[first]:first)}>
        {selected===undefined&&<option value="auto" disabled>По шагам при сохранении</option>}
        <option value="one">Одно значение</option>
        <option value="tuple">Кортеж в заданном порядке</option>
        <option value="none">Без значения</option>
      </select></label>
      {rows.map((id,i)=><div key={i}>
        <label>Результат {i+1}<select aria-label={'Результат '+(i+1)} value={id}
          onChange={event=>save(tuple?rows.map((key,j)=>i===j?event.target.value:key):event.target.value)}>
          {steps.map(key=>{
            const step=pipeline.steps[key];
            const op=String(step.attributes?.task ?? step.operation);
            return <option key={key} value={key}>{workflowNames[op] ?? 'Шаг'} · {key}</option>;
          })}
          {Object.keys(bindings).map(key=><option key={key} value={key}>Вход · {key}</option>)}
        </select></label>
        {tuple&&<>
          {i>0&&<button onClick={()=>save(rows.map((key,j)=>j===i-1?id:j===i?rows[i-1]:key))}>Поднять результат {i+1}</button>}
          <button onClick={()=>save(rows.filter((_,j)=>i!==j))}>Убрать результат {i+1}</button>
        </>}
      </div>)}
      {tuple&&<button onClick={()=>save([...rows,steps.find(key=>!rows.includes(key))??first])}>Добавить результат</button>}
    </fieldset>
  </details>;
}

function Palette() {
  const work = useWork();
  const {labelFor}=work.worldActions;
  const inputs = Object.values(work.branch.project.items ?? {}).filter(item => !boardWorkflow(item));
  const [search, setSearch] = useState('');
  const [allOperations, setAllOperations] = useState(false);
  const query = search.trim().toLowerCase();
  const common = ['prepare', 'schedule', 'check', 'simulate', 'synthesize', 'infer'];
  const used = new Set(Object.values(work.pipeline.steps).map(step =>
    operationFor(step, work.runtime?.catalogue.operations ?? {})?.contract.id));
  const matches = work.operations.filter(op => query
    ? [op.id, readableName(op.id), workflowNames[op.id], op.description].join(' ').toLowerCase().includes(query)
    : allOperations || used.has(op.id) || common.includes(op.id));
  const [object, setObject] = useState('');
  const [inputName,setAlias]=useState('input');
  const alias=work.fixedInputs && !Object.hasOwn(work.bindings,inputName) ? Object.keys(work.bindings)[0] : inputName;
  const manualInput=useRef<HTMLDetailsElement>(null);
  function addInput(item:Entity){
    const existing=Object.keys(work.bindings).find(id=>work.bindings[id]===item.name);
    if(existing){work.select(existing);return;}
    if(work.fixedInputs){
      const possible=Object.keys(work.bindings).filter(key=>{
        const current=work.branch.project.items?.[work.bindings[key]];
        return current?.type===item.type && current.format_id===item.format_id;
      });
      if(!possible.length){
        setError(diagnosticText('2141_UI_PYTHON_INPUT_TYPE_MISSING: В Python этой схемы нет входа такого типа. Добавьте вход в IDE.'));return;
      }
      setAlias(possible[0]);setObject(item.name);setError('');
      if(manualInput.current){
        manualInput.current.open=true;
        manualInput.current.scrollIntoView({block:'nearest'});
      }
      return;
    }
    const stem=item.format_id==='experiment-system-1.0'?'world':'input';
    let id=stem, index=2;
    while(Object.hasOwn(work.pipeline.steps,id) || Object.hasOwn(work.bindings,id))id=stem+'_'+index++;
    work.setBindings({...work.bindings,[id]:item.name});
    setObject(item.name);setAlias(id);setError('');
    work.select(id);
  }
  const [entityText, setEntityText] = useState('{\n  "type": "DataProduct",\n  "name": "input",\n  "format_id": "user-data",\n  "data": {}\n}');
  const [error, setError] = useState('');
  const [configurationOpen, setConfigurationOpen] = useState(false);
  useEffect(() => { if (work.formDraft) setConfigurationOpen(true); }, [work.formDraft?.id, work.formDraft?.data.name]);
  const draftJson=useMemo(()=>{
    if(!configurationOpen || !work.formDraft)return null;
    const data=work.formDraft.data;
    const text=JSON.stringify(data,null,2);
    return {text, shown:shownJson(data)===text};
  },[configurationOpen,work.formDraft]);
  const modelDraft=work.formDraft && ['input:spacecraft_model','input:antenna_model'].includes(work.formDraft.id) ? work.formDraft : null;
  const presets=modelDraft ? Object.values(work.branch.project.items ?? {}).filter(item=>
    item.type==='ExperimentIntent' && (item.snapshot as any)?.domain===(modelDraft.data.snapshot as any)?.domain
    && !Object.keys(item.payload_refs ?? {}).length && canReadItem(work.branch.access.read_paths,item.name)) : [];
  async function save(data?:Record<string,unknown>) {
    try {
      await work.saveEntity(formInput(data ?? parseFieldJson(entityText), work.formDraft?.id) as Entity);
      setError('');
    } catch (reason) { setError(String(reason)); }
  }
  return <section className="panel-content">
    {work.boardMode === 'world' && <><WorldPalette actions={work.worldActions} /><AuthoringLibrary world={work.worldActions} save={(entity,profile)=>work.saveEntity(entity,undefined,undefined,profile)}/></>}
    {work.boardMode === 'pipeline' && <>
      <ProgramResult/>
      <h2>Добавить операцию</h2>
      {!searchOf(work.pipeline) && !!Object.keys(work.pipeline.steps).length &&
        <button disabled={!work.editable||work.busy} onClick={()=>work.select(searchId)}>+ Поиск L1</button>}
      <div className="operation-filter">
        <label>Поиск операции<input type="search" value={search} placeholder="По всем операциям" onChange={event => setSearch(event.target.value)} /></label>
        <button aria-pressed={allOperations} onClick={() => {setAllOperations(!allOperations); setSearch('');}}>
          {allOperations ? 'Основные' : 'Все операции (' + work.operations.length + ')'}
        </button>
      </div>
      {work.runtime && !matches.length && <p>Операции не найдены.</p>}
      <ul className="operation-list">{matches.map(op => {
        const name = workflowNames[op.id] ?? readableName(op.id,'Операция');
        return <li key={op.id}><button data-operation={op.id} title={op.description} disabled={!work.editable || work.busy}
          draggable={work.editable && !work.busy} onDragStart={event=>event.dataTransfer.setData('application/x-aps-operation',op.id)}
          onClick={()=>placeOperation(work,op)}>{name}{workflowNames[op.id] && <small>{op.id}</small>}
          <small>{op.input_types.length ? portLabel({types:op.input_types}) : 'Проект'} · Выход — {op.result_types.length ? portLabel({types:op.result_types}) : 'Результат'}</small>
        </button></li>;
      })}</ul>
    </>}
    {!!inputs.length && <h2>{work.boardMode==='pipeline'?'Подключить данные проекта':'Объекты проекта'}</h2>}
    <ul className="object-list">{inputs.map(item => <li key={item.name}>
      <button disabled={work.boardMode === 'pipeline' ? !work.editable || work.busy : item.format_id !== 'experiment-system-1.0' &&
        (!work.editable || work.busy || !work.runtime?.form_schemas['type:' + item.type])} onClick={() => {
        if (work.boardMode === 'pipeline') addInput(item);
        else if (item.format_id === 'experiment-system-1.0') work.worldActions.open(item);
        else if (work.copyConfiguration(item)) setConfigurationOpen(true);
      }}>{labelFor(item.name)}<small>{item.format_id==='experiment-system-1.0' ? 'Мир' :
        ({PipelineDefinition:'Обработка результата',ExperimentIntent:'Физическая модель',ProjectMetadata:'Описание проекта',DataProduct:'Данные'} as Record<string,string>)[item.type] ?? item.type}</small></button>
      {(work.boardMode === 'pipeline' || item.format_id === 'experiment-system-1.0') && work.runtime?.form_schemas['type:' + item.type] && <button className="text-button"
        disabled={!work.editable || work.busy} onClick={() => { if (work.copyConfiguration(item)) setConfigurationOpen(true); }}>
        Изменить {labelFor(item.name)}</button>}
      </li>)}</ul>
    {work.boardMode === 'pipeline' && <details ref={manualInput}><summary>Настроить вход вручную</summary>
      <fieldset disabled={!work.editable || work.busy}>
      <legend>Данные для расчёта</legend>
      <label htmlFor="input-object">Объект</label><select id="input-object" value={object} onChange={event => setObject(event.target.value)}>
        <option value="">Выберите объект</option>{inputs.map(item =>
          <option key={item.name} value={item.name}>{labelFor(item.name)}</option>)}</select>
      <label>Имя входа{work.fixedInputs ?
        <select aria-label="Имя входа" value={alias} onChange={event=>setAlias(event.target.value)}>
          {Object.keys(work.bindings).map(key=><option key={key} value={key}>{key} · {labelFor(work.bindings[key])}</option>)}
        </select> : <input value={alias} onChange={event => setAlias(event.target.value)} />}</label>
      <button onClick={() => {
        if (!/^[A-Za-z][A-Za-z0-9_]*$/.test(alias) || work.pipeline.steps[alias] || ['__proto__','constructor','prototype'].includes(alias)) {
          setError(diagnosticText('2069_UI_INPUT_ALIAS_INVALID: Укажите имя входа из латинских букв, цифр и _.')); return;
        }
        setError(''); work.setBindings({ ...work.bindings, [alias]: object });
      }}>{Object.hasOwn(work.bindings,alias) ? 'Изменить вход' : 'Добавить вход'}</button>
    </fieldset></details>}
    <details open={configurationOpen} onToggle={event => setConfigurationOpen(event.currentTarget.open)}><summary>Добавить конфигурацию</summary>
      <label>Тип объекта<select value={work.formDraft?.id ?? ''} onChange={event => {
        if (!event.target.value) { work.selectFormDraft(null); return; }
        const form = work.runtime?.form_schemas[event.target.value];
        if (form) work.selectFormDraft({ id: event.target.value, data: structuredClone(form.draft) });
      }}><option value="">JSON объекта</option>
        {Object.entries(work.runtime?.form_schemas ?? {}).filter(([id, form]) => id !== 'type:PipelineDefinition' && form.kind === 'configuration').map(([id, form]) =>
          <option key={id} value={id}>{form.title}</option>)}</select></label>
      {modelDraft && presets.length>0 && <label>Скопировать параметры модели<select disabled={!work.editable || work.busy} value="" onChange={event=>{
        const item=presets.find(row=>row.name===event.target.value);
        if (!item) return;
        const origin={project_id:work.branch.project_id,object_name:item.name,revision:work.branch.revision};
        const metadata=item.provenance as Record<string,unknown> | undefined;
        const id=typeof metadata?.input_form==='string' && work.runtime?.form_schemas['input:'+metadata.input_form]
          ? 'input:'+metadata.input_form : 'type:'+item.type;
        const data={...structuredClone(item),name:modelDraft.data.name,provenance:{...metadata,derived_from:origin,physical_input_source:origin}};
        work.setFormDraft({id,data});
      }}><option value="">Выберите сохранённую модель</option>{presets.map(item=><option key={item.name} value={item.name}>{labelFor(item.name)}</option>)}</select></label>}
      {work.formDraft && work.runtime?.form_schemas[work.formDraft.id] && <ContractForm id={work.formDraft.id}
        descriptor={work.runtime.form_schemas[work.formDraft.id]} data={work.formDraft.data} disabled={!work.editable || work.busy}
        context={work.formContext}
        onChange={data => work.setFormDraft({ id: work.formDraft!.id, data })}
        onSubmit={save} />}
      {draftJson && (draftJson.shown
        ? <button onClick={()=>setEntityText(draftJson.text)}>Перенести черновик в JSON</button>
        : <button onClick={()=>downloadText('model.json',draftJson.text,'application/json')}>Скачать описание модели для IDE</button>)}
      <label htmlFor="configuration-json">Описание объекта (JSON)</label><textarea id="configuration-json" rows={10} value={entityText} onChange={event => setEntityText(event.target.value)} />
      {work.formDraft && <button onClick={() => {
        try { work.setFormDraft({ id: work.formDraft!.id, data: formInput(parseFieldJson(entityText), work.formDraft!.id) }); setError(''); }
        catch (reason) { setError(String(reason)); }
      }}>Открыть JSON в форме</button>}
      <button disabled={!work.editable || work.busy} onClick={() => void save()}>Сохранить объект</button>
    </details>
    {!!work.configDrafts.length && <details><summary>Черновики конфигураций ({work.configDrafts.length})</summary>
      {work.configDrafts.map(item => <button key={item.key} onClick={() => { work.restoreConfiguration(item.key); setConfigurationOpen(true); }}>
        Вернуть форму {labelFor(item.value.data.name || work.runtime?.form_schemas[item.value.id]?.title || item.value.id)}</button>)}
    </details>}
    {error && <p role="alert">{error}</p>}
  </section>;
}

function Inspector() {
  const work = useWork();
  return work.boardMode === 'world' && !['operation','input'].includes(work.worldActions.selection?.section??'')
    ? <WorldInspector actions={work.worldActions} /> : <PipelineInspector />;
}

function InputInspector({alias}:{alias:string}) {
  const work=useWork();
  const model=work.branch.project.items?.[work.bindings[alias]];
  const label=work.worldActions.labelFor(model?.name,'Вход');
  if(!model)return <p>Выберите существующий вход схемы.</p>;
  if(model.format_id==='experiment-system-1.0')return <section className="panel-content">
    <h2>{label}</h2><button onClick={()=>work.worldActions.open(model)}>Открыть мир и модели</button></section>;
  const editable=canCopyModel(work.worldActions,model.name) && !Object.keys(model.payload_refs??{}).length;
  return <section className="panel-content">
    <h2>{typeof model.format_id==='string'?formatLabel(model.format_id):workflowNames[model.type]??'Вход схемы'}</h2>
    <ModelFields key={JSON.stringify([alias,model.name,work.branch.revision])} model={model} label={label} context={work.formContext} preview={work.worldActions.previewModel}
      editable={editable} commit={async next=>{
        let name=model.name+'_copy', index=2;
        while(work.branch.project.items?.[name])name=model.name+'_copy_'+index++;
        await work.saveEntity({...next,name},model.name,work.branch.revision);
        work.setBindings({...work.bindings,[alias]:name});
      }}/>
  </section>;
}

function PipelineInspector() {
  const work = useWork();
  const step = work.selected ? work.pipeline.steps[work.selected] : undefined;
  const editorKey = JSON.stringify([work.branch.project_id, work.branch.branch_id, work.pipeline.name, work.selected]);
  const [jsonDraft, setJsonDraft] = useState<{key:string; text:string} | null>(null);
  const raw = jsonDraft?.key === editorKey ? jsonDraft.text : JSON.stringify(step ?? {}, null, 2);
  const [error, setError] = useState('');
  const [source, setSource] = useState('');
  const [parameterPort,setParameterPort]=useState(''), [parameterSource,setParameterSource]=useState('');
  useEffect(() => { setSource(step?.obj?.replace(/^@/, '') ?? ''); setError(''); setParameterPort(''); setParameterSource(''); }, [editorKey, step?.obj]);
  if(work.selected===searchId)return <SearchFields key={editorKey} graph={work.pipeline} disabled={!work.editable||work.busy}
    save={work.setPipeline}/>;
  if (!step && work.selected && Object.hasOwn(work.bindings,work.selected))return <InputInspector alias={work.selected}/>;
  if (!step || !work.selected) return <section className="panel-content"><h2>Параметры</h2><p>Выберите операцию на схеме.</p>
    {work.selected && <p>Вход: {work.worldActions.labelFor(work.bindings[work.selected],'Вход')}</p>}</section>;
  const descriptor = work.operations.find(item => item.operation === step.operation && item.task === (step.attributes?.task ?? step.task ?? null));
  const update = (value: Step) => work.setPipeline({ ...work.pipeline, steps: { ...work.pipeline.steps, [work.selected!]: value } });
  const parameters = { ...step.attributes, ...Object.fromEntries(Object.entries(step).filter(([key]) => !['operation', 'obj', 'after', 'attributes'].includes(key))) };
  const formId = 'operation:' + descriptor?.id;
  const form = work.runtime?.form_schemas[formId];
  const training = step.operation === 'train';
  const origin=step.obj?.slice(1);
  const types=origin?outputPort(origin,work.pipeline,work.bindings,{operations:work.runtime?.catalogue.operations,items:work.branch.project.items})?.types ?? []:[];
  const options=[...Object.keys(work.bindings),...Object.keys(work.pipeline.steps)].filter(id=>id!==work.selected);
  const subject=String(step.task??step.attributes?.task??step.operation);
  const custom=Object.hasOwn(workflowNames,subject) && subject!=='optimize_experiment_system';
  const model=methodInput(origin,work.bindings,work.pipeline.steps,work.branch.project.items);
  const trainers=(work.runtime?.catalogue.engines??[]).filter(engine=>engine.kind==='training' &&
    (!model || engine.domains.includes(model.snapshot?.domain)));
  const trainer=training?trainingMethod(parameters,model):'';
  const moduleId='engine:training:'+trainer;
  const moduleForm=trainer && work.runtime?.form_schemas[moduleId];
  const optimizer=step.operation==='optimize' && work.runtime?.catalogue.engines.find(engine=>
    engine.kind==='outer' && engine.plugin_id===model?.snapshot?.profile?.outer && engine.domains.includes(model?.snapshot?.domain));
  return <section className="panel-content">
    <h2>{stepLabel(work.selected)} · {step.operation}</h2><p>{descriptor?.description}</p>
    {!!step.after?.length && <p>Выполняется после {([step.after].flat()).map(id=>stepLabel(id)).join(', ')}.</p>}
    {(['train','propose','generate_training_instances','simulate_training','benchmark'].includes(step.operation) || descriptor?.execution_kind==='trainer') &&
      <TrainingInputs resolvedModule={trainer} saved={work.savedGraph} id={work.selected} branch={work.branch} pipeline={work.pipeline} bindings={work.bindings} options={work.runOptions}
        environment={work.environment} engines={work.runtime?.catalogue.engines} select={work.select} editable={work.editable && !work.busy}
        choose={(name,field)=>{
          let alias=Object.keys(work.bindings).find(key=>work.bindings[key]===name);
          if (!alias) {
            alias='weights'; let index=2;
            while (work.pipeline.steps[alias] || work.bindings[alias]) alias='weights_'+index++;
            work.setBindings({...work.bindings,[alias]:name});
          }
          update(editParameters(step,{[field]:'@'+alias},[field]));
        }}/>}
    <fieldset disabled={!work.editable || work.busy}>
      {parameters.task==='optimize_experiment_system' && <BuiltinFields values={parameters}
        world={work.branch.project.items?.[work.bindings[step.obj?.slice(1)??'']]}
        engines={work.runtime?.catalogue.engines??[]} save={patch=>update(editParameters(step,patch))}/>}
      {optimizer && model && work.formContext && <IntentOptimizer key={editorKey} model={model} engine={optimizer}
        values={parameters} context={work.formContext} disabled={!work.editable||work.busy} save={patch=>update(editParameters(step,patch))}/>}
      {custom && !work.runtime && <p role="status">Загрузка настроек действия…</p>}
      {custom && descriptor && work.runtime && <StepFields key={'fields:'+editorKey} id={formId} contract={descriptor} step={step} update={update}
        types={types} options={options} hasModule={!!moduleForm} model={model} trainers={trainers}/>}
      {moduleForm && (parameters.parameters == null || typeof parameters.parameters==='object') && <details key={'training:'+editorKey} className="physical-values"><summary>Настройки обучения</summary>
        {model?.snapshot?.config?.module_parameters?.[trainer] && <p>Пустые поля наследуют значения модуля «{trainer}» из входа.</p>}
        <ContractForm key={editorKey+moduleId} id={moduleId} descriptor={moduleForm} context={work.formContext}
          data={(parameters.parameters ?? {}) as Record<string,unknown>} disabled={!work.editable || work.busy}
          onChange={parameters=>update(editParameters(step,{parameters}))}/>
      </details>}
      <label htmlFor="step-source">Данные для операции</label><select id="step-source" value={source} onChange={event => setSource(event.target.value)}>
        <option value="">Проект</option>{options.map(id =>
          <option key={id} value={id}>{stepLabel(id,'Узел')}</option>)}</select>
      <button onClick={() => source ? void work.checkConnection(source, work.selected!) : update({ ...step, obj: null })}>
        {source ? 'Подключить данные' : 'Использовать контекст проекта'}</button>
      {work.proposed?.target === work.selected && <div role="status" className="connection-check">
        <strong>{work.proposed.result.status}</strong>
        {work.proposed.result.diagnostics.map((item, index) => <p key={index}>{item.field}: {item.message}</p>)}
        {!!work.proposed.result.unreported_context?.length && <p>Не описано: {work.proposed.result.unreported_context.join(', ')}.</p>}
        {work.proposed.result.status === 'UNKNOWN' && <button onClick={work.acceptConnection}>Оставить непроверенную связь в черновике</button>}
        <small>Совместимость определена по типам и метаданным портов.</small>
      </div>}
      {descriptor && <details><summary>Связать параметр с результатом</summary>
        <label>Параметр операции<input list="operation-parameter-names" value={parameterPort}
          onChange={event=>setParameterPort(event.target.value)} /></label>
        <datalist id="operation-parameter-names">
          {Object.keys(descriptor.parameters_schema?.properties ?? {}).filter(key=>!['task','obj'].includes(key) && !technicalField(key)).map(key=>
            <option key={key} value={key}>{String((descriptor.parameters_schema.properties?.[key] as RJSFSchema)?.title ?? blockTitle(key))}</option>)}
        </datalist>
        <label>Вход или результат<select value={parameterSource} onChange={event=>setParameterSource(event.target.value)}>
          <option value="">Выберите блок</option>{options.map(key=><option key={key} value={key}>{stepLabel(key,'Блок')}</option>)}
        </select></label>
        <button disabled={!/^[A-Za-z][A-Za-z0-9_]*$/.test(parameterPort) || ['obj','attributes','after','operation','task'].includes(parameterPort) || technicalField(parameterPort) || !parameterSource} onClick={()=>update(editParameters(step,{[parameterPort]:'@'+parameterSource}))}>Связать параметр</button>
      </details>}
      {descriptor && <AuthoringLibrary key={'library:'+editorKey} operation={{name:step.operation,task:step.task??step.attributes?.task,
        apply:values=>update(editParameters(step,values))}}/>}
      {!custom && !optimizer && subject!=='optimize_experiment_system' && form && <ContractForm id={formId} descriptor={form} data={parameters} disabled={!work.editable || work.busy}
        context={work.formContext}
        onChange={values => update(editParameters(step, values, Object.keys(form.schema.properties ?? {})))} />}
      <details><summary>Все поля шага (JSON)</summary>
        <label htmlFor="step-json">Шаг</label><textarea id="step-json" rows={14} value={raw} onChange={event => setJsonDraft({ key: editorKey, text: event.target.value })} />
        <button onClick={() => { try { const value = parseFieldJson(raw) as Step; if (!value.operation) throw new Error(diagnosticText('2175_UI_STEP_OPERATION_REQUIRED: Нужна операция'));
          update(value); setJsonDraft(null); setError(''); } catch (reason) { setError(String(reason)); } }}>Применить поля</button>
      </details>
    </fieldset>
    {error && <p role="alert">{error}</p>}
    <p>Связи и параметры окончательно проверяются контрактом planner при подаче задания.</p>
  </section>;
}

function BranchQueue({open}:{open:(id:string)=>void}) {
  const {branch,jobId}=useWork();
  const entries=useBranchRuns(branch);
  const runs=entries.data?.pages.flatMap(page=>page.runs)??[];
  return <>
    <label>Задания ветви<select value={jobId??''} onChange={event=>open(event.target.value)}>
      <option value="" disabled>{entries.isPending?'Проверяем очередь…':runs.length?'Выберите задание':'Нет заданий'}</option>
      {runs.map(job=><option key={job.id} value={job.id}>{readableName(job.object_name)} · {job.created_at} · {job.id}</option>)}
    </select></label>
    {entries.hasNextPage&&<button disabled={entries.isFetching} onClick={()=>void entries.fetchNextPage()}>Ещё задания</button>}
    {entries.error&&<p role="alert">{String(entries.error)}</p>}
  </>;
}

function Execution({jobKey,onPublished,choose}:{jobKey:string;onPublished:(revision:string)=>void;choose?:(id:string)=>void}) {
  const work = useWork();
  const saved = work.result as Saved | undefined;
  return <section className="panel-content">
    {choose&&<BranchQueue open={choose}/>}
    {!!work.pending.length && <section className="pending-submissions"><h2>Нет подтверждения отправки</h2>
      <p>Эти заявки сохраняют выбранные данные, окружение и бюджет. Сначала проверьте приём или повторите ту же заявку.</p>
      {work.pending.map(item => <div key={item.key} className="pending-submission">
        <strong>{readableName(item.body.object_name)}</strong>
        <button disabled={work.busy} onClick={() => void work.reconcile(item)}>Проверить приём</button>
        <button disabled={work.busy || !work.canRun} onClick={() => void work.retry(item)}>Повторить исходную заявку</button>
      </div>)}
    </section>}
    {!work.jobId ? !choose&&<p>Сохраните вычисления и запустите задание.</p> : work.job?.status === 'DELETED' ? <p role="status">Результат удалён</p> : <>
      <p role="status"><strong>{work.job?.phase ?? 'Получение состояния…'}</strong></p>
      {work.job?.error != null && <pre role="alert">{typeof work.job.error === 'string' ? readableName(work.job.error) : shownJson(work.job.error)}</pre>}
      {work.job?.status === 'FAILED' && <JobLog project={work.branch.project_id} job={work.jobId}/>}
      {work.job?.resource_wait != null && <p>Ожидание ресурсов: {shownJson(work.job.resource_wait)}</p>}
      {work.job?.compute_budget && <details><summary>Закреплённый бюджет задания</summary><pre data-testid="job-budget">{JSON.stringify(work.job.compute_budget, null, 2)}</pre></details>}
      {saved !== undefined && <>
        {saved.result?.data?.steps && saved.manifest?.pipeline?.bindings &&
          <Comparison key={work.jobId} branch={work.branch} job={work.jobId} saved={saved} options={work.runOptions}
            choice={work.environment} canRun={work.canRun && work.editable && !work.busy && work.job?.branch_id===work.branch.branch_id}
            storageKey={jobKey+':comparison:'+work.jobId} onPublished={onPublished}/>}
        <div data-testid="job-result"><SavedResult result={saved.result} /></div>
        <details><summary>Происхождение и окружение запуска</summary><pre>{shownJson(saved.manifest)}</pre></details></>}
    </>}
  </section>;
}


type WorkbenchProps = {project:string; projectTitle?:string; branchName:string; user:string; onBack:()=>void; onOpenModel:(value:CreatedExample)=>void;
  onCopy:(id:string, branch:string)=>void; onBranch:(branch:string)=>void};

export function Workbench(props: WorkbenchProps) {
  const {project,branchName,onBack} = props;
  const link=useContext(Display);
  const linkedJob=useQuery({queryKey:['linked-run',project,link?.run_id],enabled:!!link?.run_id,staleTime:Infinity,
    queryFn:()=>request<Job>(projectUrl(project)+'/jobs/'+link!.run_id)});
  const checked=useRef(false);
  const connected = useProjectEvents(project);
  const query = useQuery({ queryKey: ['branch', project, branchName], queryFn: () => request<Branch>(branchUrl(project, branchName)),
    gcTime: 0, refetchInterval: 5000 });
  if (query.error) return <section><p role="alert">{String(query.error)}</p><button onClick={onBack}>К проектам</button></section>;
  if (!query.data) return <p role="status">Загрузка проекта…</p>;
  if(link&&!checked.current){
    if(link.run_id&&linkedJob.isPending)return <p role="status">Проверяем задание…</p>;
    const ref=link.run_id?linkedJob.data:query.data;
    if(linkedJob.error||ref?.branch_id!==branchName||ref.revision!==link.revision||
        (link.view!=='document'&&!query.data.access.read_paths.includes('')))
      return <section><p role="alert">{linkedJob.error?String(linkedJob.error):diagnosticText('2685_UI_MCP_LINK_INVALID: Нет доступа к указанному состоянию ветви. Проверьте проект и запросите новую ссылку.')}</p>
        <button onClick={onBack}>К проектам</button></section>;
    checked.current=true;
  }
  const paths = query.data.access.read_paths;
  const scope = paths.includes('') ? '' : JSON.stringify([...new Set(paths)].sort());
  return <BranchWorkbench key={JSON.stringify([props.user,project,branchName,scope])} {...props}
    branch={query.data} scope={scope} connected={connected} refreshBranch={query.refetch}/>;
}

function BranchWorkbench({project, projectTitle, branchName, user, onBack, onOpenModel, onCopy, onBranch, branch, scope, connected, refreshBranch}:
    WorkbenchProps & {branch:Branch; scope:string; connected:boolean; refreshBranch:()=>Promise<{data?:Branch}>}) {
  const gitHistory = useState(false);
  const link=useContext(Display);
  const initialPanel=link?.view==='queue'||link?.view==='table'?'execution':link?.node?'inspector':null;
  const base = branchUrl(project, branchName);
  const catalogue = useQuery({ queryKey: ['catalogue'], staleTime:60000, queryFn: () => request<Catalogue>('/api/catalogue') });
  const runtime = useQuery({ queryKey: ['runtime-catalogue', project], staleTime:60000, queryFn: () => request<RuntimeCatalogue>(projectUrl(project) + '/runtime-catalogue') });
  const options = useQuery({ queryKey: ['run-options', project], queryFn: () => request<RunOptions>(projectUrl(project) + '/run-options'), refetchInterval: 10000 });
  const draftKey = scope ? 'aps-scoped-draft:' + JSON.stringify([user,project,branchName,scope]) : `aps-draft:${user}:${project}:${branchName}`;
  const receiptPrefix = scope ? 'aps-scoped-submission:' + JSON.stringify([user,project,branchName,scope]) + ':'
    : submissionPrefix(user, project, branchName);
  const jobKey = draftKey + ':job';
  const graphDraftPrefix = draftKey + ':graph:';
  const [graphDrafts, setGraphDrafts] = useState<GraphDraft[]>(() => Object.keys(sessionStorage)
    .filter(key => key.startsWith(graphDraftPrefix)).flatMap(key => {
      try { const value = JSON.parse(sessionStorage.getItem(key)!) as GraphDraft;
        return value.key === key && value.pipeline?.type === 'PipelineDefinition' ? [value] : []; }
      catch { return []; }
    }));
  const initial = useMemo(() => {
    try {
      const raw = sessionStorage.getItem(draftKey);
      if (!raw) return null;
      const value = JSON.parse(raw) as { pipeline: Pipeline; bindings: Record<string, string>; positions: Positions; baseRevision: string | null;
        formDraft?: ConfigurationDraft; sourceOrigin?: string | null; configDrafts?: { key: string; value: ConfigurationDraft }[];
        budget?: Budget | null; environment?: EnvironmentChoice; dirty?: boolean; boardMode?: BoardMode;
        world?: World; worldPositions?: Positions; visibleModels?: string[]; worldDirty?: boolean; worldOrigin?: { name: string; revision: string } };
      return value.pipeline?.type === 'PipelineDefinition' && value.pipeline.steps && value.bindings ? value : null;
    } catch { return null; }
  }, [draftKey]);
  const [pipeline, changePipeline] = useState<Pipeline>(() => initial?.pipeline ?? newPipeline('workflow'));
  const [bindings, changeBindings] = useState<Record<string, string>>(() => initial?.bindings ?? {});
  const [positions, setPositions] = useState<Positions>(() => initial?.positions ?? {});
  const [selected, select] = useState<string | null>(link?.node??null);
  const [goalsName,setGoalsName]=useState<string>();
  const [boardMode, setBoardMode] = useState<BoardMode>(link?.view==='gantt'?'calendar':link?.view==='graph'?'pipeline':
    (initial?.boardMode === 'calendar' || initial?.boardMode === 'spatial') && !branch.access.read_paths.includes('') ? 'world' : initial?.boardMode ?? 'world');
  const [world, changeWorld] = useState<World | null>(initial?.world ?? null);
  const [inlineModel,previewModel]=useState<Entity>();
  const [worldDirty, setWorldDirty] = useState(initial?.worldDirty ?? false);
  const [worldOrigin, setWorldOrigin] = useState<{ name: string; revision: string } | null>(initial?.worldOrigin ?? null);
  const [worldSelection, setWorldSelection] = useState<WorldSelection | null>(null);
  const [worldPositions, setWorldPositions] = useState<Positions>(initial?.worldPositions ?? {});
  const [visibleModels, setVisibleModels] = useState<string[]>(initial?.visibleModels ?? []);
  const [activePanel, setActivePanel] = useState<EdgePanel | null>(initialPanel);
  const [showCode, setShowCode] = useState(false);
  const [visitedPanels, setVisitedPanels] = useState<EdgePanel[]>(initialPanel?[initialPanel]:[]);
  const showPanel = useCallback((panel: EdgePanel | null) => {
    if (panel) setVisitedPanels(previous => previous.includes(panel) ? previous : [...previous, panel]);
    setActivePanel(panel);
  }, []);
  const selectNode = (id: string | null) => { select(id); if (id) { setBoardMode('pipeline'); showPanel('inspector'); } };
  const [space, setSpace] = useState<'constructor' | 'knowledge' | 'code'>(link?.view==='document'?'knowledge':
    link?.view==='ide'||link?.view==='analysis'?'code':'constructor');
  const [articleTarget, setArticleTarget] = useState<ArticleTarget | null>(link?.view==='document'&&link.path&&link.commit?
    {path:link.path,commit:link.commit}:null);
  const [knowledgeContext, setKnowledgeContext] = useState<Record<string, unknown>>({});
  const [codeContext, setCodeContext] = useState<Record<string, unknown>>({});
  const [baseRevision, setBaseRevision] = useState<string | null>(() => initial?.baseRevision ?? null);
  const [fixedInputs,setFixedInputs]=useState(false);
  const [saved, setSaved] = useState<{ revision: string; name: string; pinned?: boolean } | null>(null);
  const [sourceOrigin, setSourceOrigin] = useState<string | null>(initial?.sourceOrigin ?? null);
  const [dirty, setDirty] = useState(initial?.dirty ?? !!initial);
  const [saveError,setSaveError]=useState<{pipeline:Pipeline;bindings:Record<string,string>;reason:string}|null>(null);
  const [activity, setActivity] = useState<'saving' | 'submitting' | null>(null);
  const busy = !!activity;
  const [message, setMessage] = useState(initial ? 'Восстановлен черновик этой вкладки.' : '');
  const [jobId, setJobId] = useState<string | null>(() => link?link.run_id??null:sessionStorage.getItem(jobKey));
  const [pending, setPending] = useState<Submission[]>(() => pendingSubmissions(localStorage, receiptPrefix));
  const [budget, setBudget] = useState<Budget | null>(initial?.budget ?? null);
  const [environment, setEnvironment] = useState<EnvironmentChoice>(initial?.environment ?? null);
  const [formDraft, changeFormDraft] = useState<ConfigurationDraft | null>(initial?.formDraft ?? null);
  const [configDrafts, setConfigDrafts] = useState<{ key: string; value: ConfigurationDraft }[]>(initial?.configDrafts ?? []);
  const [storageError, setStorageError] = useState('');
  const [proposed, setProposed] = useState<ProposedConnection | null>(null);
  const [localPython,setLocalPython]=useState(false);
  const [highlighted,highlight]=useState<string[]>([]);
  const sending = useRef(false);
  const latest = useRef({ pipeline, bindings, world });
  const openingGraph = useRef(0);
  latest.current = { pipeline, bindings, world };
  useEffect(() => {
    // Keep the draft based on the revision the user started from until saved.
    if (dirty || worldDirty || formDraft || localPython || busy || saved?.revision === branch.revision) return;
    const graph = branch.project.items?.[branch.active_workflow ?? ''];
    if (graph?.type === 'PipelineDefinition') void openPipeline(graph as Pipeline);
  }, [branch.active_workflow, branch.revision]);
  useEffect(() => { if (jobId) sessionStorage.setItem(jobKey, jobId); }, [jobKey, jobId]);
  useEffect(() => {
    const refresh = (event: StorageEvent) => { if (event.key?.startsWith(receiptPrefix)) setPending(pendingSubmissions(localStorage, receiptPrefix)); };
    window.addEventListener('storage', refresh);
    return () => window.removeEventListener('storage', refresh);
  }, [receiptPrefix]);
  useEffect(() => {
    // Only query receipts on reopen. A GET never silently creates another job.
    let active = true;
    void (async () => {
      for (const item of pendingSubmissions(localStorage, receiptPrefix)) {
        try {
          const answer = await request<{ job_id: string }>(projectUrl(project) + '/submissions?request_key=' + encodeURIComponent(item.key));
          if (!active) return;
          localStorage.removeItem(receiptPrefix + item.key);
          setPending(pendingSubmissions(localStorage, receiptPrefix));
          setJobId(current => current ?? answer.job_id);
          showPanel('execution');
          setMessage('Восстановлено подтверждение ранее отправленной заявки.');
        } catch { /* Uncertain/rejected access retains the original request. */ }
      }
    })();
    return () => { active = false; };
  }, [receiptPrefix, project, showPanel]);
  useEffect(() => {
    try {
      if (dirty || formDraft || budget || world) sessionStorage.setItem(draftKey, JSON.stringify({ pipeline, bindings, positions, baseRevision, formDraft, configDrafts, budget, environment, dirty,
        boardMode, world, worldDirty, worldOrigin, worldPositions, visibleModels, sourceOrigin }));
      setStorageError('');
    } catch { setStorageError(diagnosticText('1975_UI_DRAFT_STORAGE_UNAVAILABLE: Хранилище вкладки недоступно или заполнено. Черновики остаются в памяти; сохраните их на сервере или скопируйте JSON до закрытия.')); }
  }, [draftKey, pipeline, bindings, positions, baseRevision, dirty, formDraft, configDrafts, budget, environment, boardMode, world, worldDirty, worldOrigin, worldPositions, visibleModels, sourceOrigin]);
  useEffect(() => { if (branch && baseRevision === null) setBaseRevision(branch.revision); }, [branch, baseRevision]);
  const operations = useMemo(() => Object.values(catalogue.data?.public_operations ?? {}).map(value => value as Operation)
    .filter(op => !['external', 'edit'].includes(op.side_effect_class) && !['run_pipeline', 'run_training_pipeline'].includes(op.operation)
      && op.capabilities?.standalone_job !== true && !op.permissions?.includes('admin')
      && (op.interfaces.includes('http') || op.operation === 'inspect')), [catalogue.data]);
  const queue=Object.values(pipeline.steps).some(step=>operations.some(op=>op.execution_kind==='trainer'
    && op.operation===step.operation && op.task===(step.attributes?.task ?? step.task ?? null)))?'trainer':'worker';
  useEffect(() => {
    if (budget===null && options.data && catalogue.data) setBudget(structuredClone(options.data.budget.limits[queue]));
  },[budget,options.data,catalogue.data,queue]);
  const jobQuery = useQuery({ queryKey: ['job', project, jobId], enabled: !!jobId,
    queryFn: () => request<Job>(projectUrl(project) + '/jobs/' + jobId),
    refetchInterval: query => ['COMPLETE', 'FAILED', 'CANCELLED', 'DELETED'].includes(query.state.data?.status ?? '') ? false : 800 });
  const result = useQuery({ queryKey: ['result', project, jobId], enabled: jobQuery.data?.status === 'COMPLETE',
    queryFn: () => request(projectUrl(project) + '/jobs/' + jobId + '/result') });
  function versionName(original: string) {
    let name = original + '_copy', index = 2;
    while (branch?.project.items?.[name]) name = original + '_copy_' + index++;
    return name;
  }
  // The graph and world are immutable drafts. One user action can update
  // several of them together, so remember a single snapshot per render.
  const snapshot={baseRevision,pipeline,bindings,positions,world,worldPositions,worldDirty,worldSelection,selected,dirty,saved};
  const history=useRef<(typeof snapshot)[]>([]);
  const future=useRef<(typeof snapshot)[]>([]);
  const committingGraph=useRef(false);
  const ownGraphRevision=useRef<string|null>(null);
  useEffect(()=>{history.current=[];future.current=[];},[draftKey,worldOrigin]);
  useEffect(()=>{
    if (!committingGraph.current && branch.revision!==ownGraphRevision.current) {history.current=[];future.current=[];}
  },[branch.revision]);
  function remember(){
    if (history.current.at(-1)===snapshot) return;
    future.current=[];
    history.current.push(snapshot);
    if (history.current.length>30) history.current.shift();
  }
  function restoreBoard(redo:boolean){
    const prior=(redo?future:history).current.pop();
    if (!prior) return;
    (redo?history:future).current.push(snapshot);
    changePipeline(prior.pipeline); changeBindings(prior.bindings); setPositions(prior.positions);
    changeWorld(prior.world); setWorldPositions(prior.worldPositions); setWorldDirty(prior.worldDirty);
    if (formDraft?.id==='input:experiment_system' && prior.world) changeFormDraft({...formDraft,data:prior.world});
    setWorldSelection(prior.worldSelection); select(prior.selected);
    // An undo after autosave is a fresh edit against the new head.
    const committed=prior.baseRevision!==baseRevision;
    setDirty(committed || prior.dirty); setSaved(committed ? null : prior.saved); setProposed(null); setMessage(redo?'Изменение повторено.':'Изменение отменено.');
  }
  const setPipeline = (value: Pipeline) => {
    remember();
    changePipeline(value);
    setDirty(true); setSaved(null); setProposed(null);
  };
  const setBindings = (value: Record<string, string>) => {
    remember(); changeBindings(value); setDirty(true); setProposed(null);
    if (saved && (saved.pinned || missingBindings(value).length)) {
      setSaved(null);
    } else if (saved && branch) setSaved({ ...saved, revision: branch.revision });
  };
  function setFormDraft(value: ConfigurationDraft | null) {
    if (modelTarget.current && value && value.data.type==='ExperimentIntent') modelTarget.current.form=value.id;
    changeFormDraft(value);
    if (value?.id === 'input:experiment_system') { changeWorld(value.data as World); setWorldDirty(true); setWorldOrigin(null); }
  }
  function updateWorld(value: World) {
    value=syncSourceRules(value);
    remember();
    let next = value;
    if (worldOrigin && value.name === worldOrigin.name) {
      next = { ...value, name: versionName(value.name), provenance: { ...(value.provenance as object ?? {}), derived_from: { project_id: project,
        revision: worldOrigin.revision, object_name: worldOrigin.name } } };
    }
    changeWorld(next); setWorldDirty(true);
    if (formDraft?.id === 'input:experiment_system') changeFormDraft({ id: formDraft.id, data: next });
    return next;
  }
  async function savePhysicalInputs(change:PhysicalChanges, revision:string) {
    const renamed=new Map<string,string>();
    for(const [original,model] of Object.entries(change.models)) {
      const copy=versionName(original);
      revision=(await saveEntity({...model,name:copy},original,revision)).revision;
      renamed.set(original,copy);
    }
    return {world:replaceWorldInputs(change.world,renamed),revision};
  }
  async function applyPhysical(change:PhysicalChanges, revision:string) {
    const saved=await savePhysicalInputs(change,revision);
    return updateWorld(saved.world);
  }
  const [showWorldIssues, setShowWorldIssues] = useState(false);
  const [focusIssue, setFocusIssue] = useState<WorldIssue | null>(null);
  const modelTarget = useRef<({component:string}|{input:string}) & {form:string; system:string} | null>(null);
  useEffect(() => {
    if (!focusIssue) return;
    const focus = () => {
      const field = document.getElementById(focusIssue.field);
      if (!field || field.closest('[hidden]')) return false;
      field.focus(); setFocusIssue(null); return true;
    };
    if (focus()) return;
    const observer = new MutationObserver(() => { if (focus()) observer.disconnect(); });
    observer.observe(document.querySelector('#edge-inspector') ?? document.body, { childList:true, subtree:true, attributes:true });
    return () => observer.disconnect();
  }, [focusIssue]);
  function selectWorld(selection: WorldSelection) {
    setWorldSelection(selection);
    if (['operation','input'].includes(selection.section)) select(selection.id);
    showPanel('inspector');
  }
  function startWorld() {
    const descriptor = runtime.data?.form_schemas['input:experiment_system'];
    if (!descriptor) return;
    if (world && worldDirty) setConfigDrafts(previous => [...previous, { key: requestId(), value: { id: 'input:experiment_system', data: structuredClone(world) } }]);
    const value = structuredClone(descriptor.draft) as World;
    let name = 'world', index = 2; while (branch?.project.items?.[name]) name = 'world_' + index++;
    value.name = name; value.data.system_id = name;
    setShowWorldIssues(false); modelTarget.current = null;
    history.current=[];future.current=[];
    changeWorld(value); setWorldOrigin(null); setWorldDirty(true); setWorldPositions({}); setVisibleModels([]);
    setBoardMode('world'); setWorldSelection({ section: 'system', id: 'world' }); showPanel('palette');
  }
  function openWorld(entity: Entity) {
    if (!branch || !Array.isArray((entity.data as any)?.components)) { setMessage(diagnosticText('2192_UI_WORLD_PARTIAL: Состав не загружен целиком; откройте разрешённые данные через Python API.')); return; }
    if (world && worldDirty) setConfigDrafts(previous => [...previous, { key: requestId(), value: { id: 'input:experiment_system', data: structuredClone(world) } }]);
    setShowWorldIssues(false); modelTarget.current = null;
    changeWorld(structuredClone(entity) as World); setWorldOrigin({ name: entity.name, revision: branch.revision });
    setWorldDirty(false); setWorldPositions({}); setVisibleModels([]); setWorldSelection(null); setBoardMode('world');
  }
  async function restoreSketch(value:ReturnedSketch){
    const {world:changed,revision}=await savePhysicalInputs(value,value.revision);
    updateWorld(changed);setPipeline(value.graph);changeBindings(value.bindings);
    setWorldPositions(value.world_positions);setPositions(value.positions);setBaseRevision(revision);
    setSpace('constructor');setBoardMode('world');setMessage('Эскиз из IDE возвращён на доску.');
  }
  async function saveWorld() {
    if (!world) return;
    setShowWorldIssues(true);
    if (missingWorldFields(world).length) return;
    try {
      const collections=(world.provenance as {library_collections?:string[]}|undefined)?.library_collections;
      const answer = await saveEntity(formInput(world, 'input:experiment_system') as Entity,worldOrigin?.name,undefined,
        collections?.length?{world_collections:collections}:undefined);
      const rebound = worldOrigin && worldOrigin.name !== world.name && Object.values(bindings).includes(worldOrigin.name);
      if (rebound) setBindings(Object.fromEntries(Object.entries(bindings).map(([alias, name]) =>
        [alias, name === worldOrigin.name ? world.name : name])));
      if(answer.entity)changeWorld(structuredClone(answer.entity) as World);
      setWorldOrigin({ name: world.name, revision: answer.revision }); setWorldDirty(false);
      setMessage(rebound ? 'Мир сохранён. Обновляю схему вычислений.' : 'Мир сохранён.');
    } catch (error) { setMessage(String(error)); }
  }
  function addComponent(kind: string, roles: string[], title: string, position?: {x:number;y:number}) {
    if (!world) return;
    const value = structuredClone(world);
    let n=1;
    while (value.data.components.some(c=>c.id===kind+'_'+n)) n++;
    const id=kind+'_'+n;
    if (position) setWorldPositions({...worldPositions,['component:'+id]:position});
    value.data.components.push({ id, kind, roles, title: n===1 ? title : title+' '+n }); updateWorld(value); setWorldSelection({ section: 'component', id });
  }
  function worldConnect(source: string, target: string, kind: string) {
    if (!world) return;
    try {
      if (kind === 'model' && source.startsWith('model:') && target.startsWith('component:')) {
        const component = target.slice(10), next = attachModel(world, component, source.slice(6));
        updateWorld(next); selectWorld({ section: 'binding', id: String(next.data.model_bindings!.findIndex(row => row.component_id === component)) });
      } else if (kind === 'mount' && source.startsWith('component:') && target.startsWith('component:')) {
        const next = mountComponent(world, source.slice(10), target.slice(10)); updateWorld(next);
        setWorldSelection({ section: 'mount', id: String(next.data.mounts.length - 1) });
      } else if (kind === 'link-out' && source.startsWith('component:') && target.startsWith('component:')) {
        const sender = world.data.components.find(row => row.id === source.slice(10)), receiver = world.data.components.find(row => row.id === target.slice(10));
        if (!sender?.roles.includes('transmitter') || !receiver?.roles.includes('receiver')) throw new Error(diagnosticText('2096_UI_LINK_ENDPOINTS_INVALID: Линия связывает передатчик с приёмником.'));
        const next=structuredClone(world);
        let number=1;
        while(next.data.connections.some(connection=>connection.id==='link_'+number)) number++;
        const id='link_'+number;
        next.data.connections.push({ id, transmitter_id: sender.id, receiver_id: receiver.id }); updateWorld(next); setWorldSelection({ section: 'connection', id });
      } else setMessage(diagnosticText('2127_UI_PORTS_INCOMPATIBLE: Выберите совместимые порты: вход модели и объект, прибор и носитель или передатчик и приёмник.'));
    } catch (error) { setMessage(String(error)); }
  }
  function addWorldWorkflow() {
    if (!world) return;
    let alias = 'world', index = 2;
    while (pipeline.steps[alias] || (bindings[alias] && bindings[alias] !== world.name)) alias = 'world_' + index++;
    setBindings({ ...bindings, [alias]: world.name });
    setPipeline(addL2L3(pipeline, alias)); setMessage('Добавлены подготовка программы, расчёт расписания и исполнение.');
  }
  function selectFormDraft(value: ConfigurationDraft | null) {
    modelTarget.current = null;
    if (formDraft) setConfigDrafts(previous => [...previous, { key: requestId(), value: structuredClone(formDraft) }]);
    setFormDraft(value);
  }
  function restoreConfiguration(key: string) {
    const selected = configDrafts.find(item => item.key === key);
    if (!selected) return;
    selectFormDraft(selected.value); setConfigDrafts(previous => previous.filter(item => item.key !== key));
  }
  function copyConfiguration(entity: Entity, fromWorld=false) {
    if (!branch || !runtime.data || typeof entity.name !== 'string') return false;
    if (!canReadItem(branch.access.read_paths,entity.name)) {
      setMessage(diagnosticText('1966_UI_COPY_READ_DENIED: Для копии конфигурации нужно чтение объекта целиком.')); return false;
    }
    if (entity.payload_refs && Object.keys(entity.payload_refs).length) {
      setMessage(diagnosticText('1965_UI_COPY_EXTERNAL_DATA: Объект содержит внешние данные. Для такой копии используйте явные ArtifactRef через Python API.')); return false;
    }
    const copy = structuredClone(entity);
    let name = entity.name + '_copy', index = 2;
    while (branch.project.items?.[name]) name = entity.name + '_copy_' + index++;
    copy.name = name;
    const provenance = entity.provenance as Record<string, any> | undefined;
    copy.provenance = { ...provenance, derived_from: { project_id: project, revision: branch.revision, object_name: entity.name } };
    const preferred = 'input:' + provenance?.input_form;
    const id = runtime.data.form_schemas[preferred] ? preferred : 'type:' + entity.type;
    selectFormDraft({ id, data: copy });
    if (fromWorld && world?.data.model_bindings?.some(row=>row.input_ref===entity.name)) {
      modelTarget.current={input:entity.name,form:id,system:world.data.system_id};
    }
    setMessage('Открыта копия конфигурации. Исходный объект сохранён.');
    return true;
  }
  function stashGraph() {
    if (!dirty) return;
    const value: GraphDraft = structuredClone({ key: graphDraftPrefix + requestId(), pipeline, bindings, positions, baseRevision, saved, sourceOrigin, budget, environment });
    sessionStorage.setItem(value.key, JSON.stringify(value));
    setGraphDrafts(previous => [...previous, value]);
  }
  async function openPipeline(value: Pipeline) {
    if (!branch) return;
    const version = ++openingGraph.current, previous = latest.current;
    let pinned;
    try {
      pinned = await request<{ bindings: Record<string, string>; pinned_inputs: boolean }>(base + '/workflow-bindings?' + new URLSearchParams({
        revision: branch.revision, object_name: value.name }));
      if (version !== openingGraph.current) return;
      if (latest.current.pipeline !== previous.pipeline || latest.current.bindings !== previous.bindings) {
        return;
      }
    } catch (error) { if (version === openingGraph.current) setMessage(String(error)); return; }
    setFixedInputs(pinned.pinned_inputs);
    changePipeline(structuredClone(value)); changeBindings(pinned.bindings); setProposed(null);
    setBaseRevision(branch.revision); setSaved({ revision: branch.revision, name: value.name, pinned: pinned.pinned_inputs }); setDirty(false);
    setSourceOrigin(value.name);
    setMessage(Object.keys(pinned.bindings).length ? '' : 'Укажите входы запуска.');
    select(current => current && Object.hasOwn(value.steps, current) ? current : null);
    if (!worldDirty && latest.current.world === previous.world &&
        (!world || Object.keys(previous.bindings).length === 0 || Object.values(previous.bindings).includes(world.name))) {
      const linked=linkedWorld(branch.project.items??{}, previous.bindings, pinned.bindings, world?.name);
      if(linked){
        changeWorld(structuredClone(linked));setWorldOrigin({name:linked.name,revision:branch.revision});
      }
    }
  }
  function restoreGraph(value: GraphDraft) {
    try { stashGraph(); } catch (error) { setMessage(diagnosticText('1990_UI_GRAPH_STASH_FAILED: Не удалось сохранить черновик: ') + String(error)); return; }
    history.current=[];future.current=[];
    changePipeline({ ...value.pipeline, name: branch.active_workflow ?? value.pipeline.name });
    changeBindings(value.bindings); setPositions(value.positions); setBaseRevision(value.baseRevision);
    setSaved(null); setBudget(value.budget); setEnvironment(value.environment); setProposed(null); setDirty(true);
    setSourceOrigin(branch.active_workflow);
    sessionStorage.removeItem(value.key); setGraphDrafts(previous => previous.filter(item => item.key !== value.key));
    setMessage('Открыт черновик вычислений с исходными данными.');
  }
  const graphEdges=useMemo(()=>{
    let edges:ReturnType<typeof projection>['edges']|undefined;
    return ()=>edges ??= projection(pipeline,bindings,{}).edges;
  },[pipeline,bindings]);
  function canConnect(source:string,target:string) {
    if (!runtime.data || !canEdit || busy || !pipeline.steps[target] || !(pipeline.steps[source] || Object.hasOwn(bindings,source))) return false;
    const catalogue=runtime.data.catalogue;
    const input=operationFor(pipeline.steps[target],catalogue.operations)?.input_port;
    const output=outputPort(source,pipeline,bindings,{operations:catalogue.operations,items:branch.project.items});
    return canWire(graphEdges(),source,target,output,input,catalogue.types);
  }
  async function checkConnection(source: string, target: string) {
    if (!canConnect(source,target)) {setMessage(diagnosticText('1977_UI_EDGE_UNAVAILABLE: Связь недоступна. Проверьте тип данных и порядок выполнения.'));return;}
    if (!runtime.data || !branch || busy || branch.protected || !branch.access.capabilities.includes('edit')) return;
    const destination = pipeline.steps[target] && operationFor(pipeline.steps[target], runtime.data.catalogue.operations);
    const origin = pipeline.steps[source] && operationFor(pipeline.steps[source], runtime.data.catalogue.operations);
    if (!destination || source === target) { setMessage(diagnosticText('2183_UI_TARGET_CONTRACT_MISSING: Контракт операции назначения недоступен.')); return; }
    if (Object.hasOwn(bindings,source) && !bindings[source]) {
      setPipeline(connectObject(pipeline,source,target));
      setMessage('Связь добавлена в черновик. Назначьте объект входу перед сохранением.'); return;
    }
    const boundWorld = !!world && worldDirty && bindings[source] === world.name;
    if (boundWorld && destination.input_port.types.includes(world.type) && !destination.input_port.formats?.length) {
      setPipeline(connectObject(pipeline, source, target)); return;
    }
    const body = { target_operation: destination.contract.id, ...(bindings[source]
      ? { source_entity: { branch_id: branchName, revision: branch.revision, object_name: bindings[source] } }
      : { source_operation: origin?.contract.id ?? source }) };
    try {
      const result = await request<ConnectionCheck>(projectUrl(project) + '/connections/check', body);
      if (latest.current.pipeline !== pipeline || latest.current.bindings !== bindings) {
        setMessage(diagnosticText('1976_UI_EDGE_CHECK_STALE: Схема изменилась во время проверки. Проверьте связь ещё раз.')); return;
      }
      if (boardMode==='world') selectWorld({section:'operation',id:target});
      else selectNode(target);
      if (result.status === 'COMPATIBLE') setPipeline(connectObject(pipeline, source, target));
      setProposed({ source, target, pipeline, bindings, result });
    } catch (error) { setMessage(String(error)); }
  }
  function acceptConnection() {
    if (!proposed || proposed.result.status !== 'UNKNOWN' || proposed.pipeline !== pipeline || proposed.bindings !== bindings) {
      setMessage(diagnosticText('1976_UI_EDGE_CHECK_STALE: Схема изменилась. Проверьте связь ещё раз.')); return;
    }
    setPipeline(connectObject(pipeline, proposed.source, proposed.target)); setProposed(null);
  }
  async function saveEntity(entity: Entity,jsonOrigin?: string, revision=baseRevision, profile?:ProfileRef) {
    if (boardWorkflow(entity)) throw new Error(diagnosticText('2187_UI_WORKFLOW_EDITOR_REQUIRED: Вычисления сохраняются на доске «Вычисления» или в IDE.'));
    const parent = (entity.provenance as {derived_from?:{project_id?:string;object_name?:string}} | undefined)?.derived_from;
    if (!jsonOrigin && parent?.project_id===project && entity.type!=='PipelineDefinition') jsonOrigin=parent.object_name;
    setActivity('saving');
    try {
      await privateView.beforeSave();
      const answer = await request<{ revision: string }>(base + '/configure', { base_revision: revision, entity, ...(profile?{library_profile:profile}:{}), ...(jsonOrigin?{json_origin:jsonOrigin}:{}) });
      setBaseRevision(answer.revision); const refreshed=await refreshBranch();
      const target = modelTarget.current;
      if (target && world?.data.system_id===target.system && formDraft?.id===target.form && entity.name===formDraft.data.name) {
        if ('input' in target && target.input === parent?.object_name && world.data.model_bindings?.some(row=>row.input_ref===target.input)) {
          updateWorld(replaceWorldInputs(world,new Map([[target.input,entity.name]])));
          modelTarget.current=null; changeFormDraft(null);
          selectWorld({section:'model',id:entity.name});
          setMessage('Модель подключена. Сохраните мир.');
        } else if ('component' in target && entity.type==='ExperimentIntent' && world.data.components.some(c=>c.id===target.component)) {
          const next = attachModel(world, target.component, entity.name);
          updateWorld(next); modelTarget.current = null;
          selectWorld({section:'binding', id:String(next.data.model_bindings!.findIndex(row => row.component_id === target.component))});
          setMessage('Вход модели сохранён. Выберите объект модели для привязки.');
        }
      }
      return {...answer,entity:refreshed.data?.project.items?.[entity.name]};
    } finally { setActivity(null); }
  }
  const graphKey=useMemo(()=>requestId(),[pipeline,bindings,baseRevision]);
  async function saveGraph() {
    if (committingGraph.current || latest.current.pipeline!==pipeline || latest.current.bindings!==bindings) return;
    committingGraph.current=true;
    setActivity('saving');
    try {
      await privateView.beforeSave();
      let name = branch.active_workflow ?? pipeline.name;
      if (!branch.active_workflow) {
        let index = 2;
        while (branch.project.items?.[name]) name = 'workflow_' + index++;
      }
      const answer = await request<{revision:string}>(base + '/configure', {base_revision:baseRevision,entity:{...pipeline,name},bindings,
        ...(branch.active_workflow ? {source_origin:branch.active_workflow} : {})},graphKey);
      ownGraphRevision.current=answer.revision;
      setBaseRevision(answer.revision);
      setSourceOrigin(name);
      const refreshed=await refreshBranch();
      if (refreshed.data?.revision!==answer.revision) {
        throw Error(diagnosticText('1948_UI_BRANCH_CHANGED: Ветвь изменилась. Сверьте изменения в разделе «Git и ветви».'));
      }
      if (latest.current.pipeline!==pipeline || latest.current.bindings!==bindings) return;
      const published=await request<{pinned_inputs:boolean}>(base+'/workflow-bindings?'+new URLSearchParams({
        revision:answer.revision,object_name:name}));
      if(latest.current.pipeline!==pipeline || latest.current.bindings!==bindings)return;
      const publishedGraph=refreshed.data.project.items?.[name];
      if(publishedGraph && boardWorkflow(publishedGraph))changePipeline(structuredClone(publishedGraph) as Pipeline);
      setFixedInputs(published.pinned_inputs);
      setSaved({revision:answer.revision,name,pinned:published.pinned_inputs});
      setDirty(false);
      setSaveError(null);
      setMessage('Схема вычислений сохранена.');
    } catch (error) {
      setSaveError({pipeline,bindings,reason:String(error)});
    } finally { committingGraph.current=false;setActivity(null); }
  }
  async function send(submission: Submission) {
    if (sending.current) return;
    sending.current = true;
    showPanel('execution');
    setActivity('submitting'); setMessage('');
    try {
      persistSubmission(localStorage, receiptPrefix, submission);
      setPending(pendingSubmissions(localStorage, receiptPrefix));
      const answer = await request<{ job_id: string }>(base + '/jobs', submission.body, submission.key);
      setJobId(answer.job_id); localStorage.removeItem(receiptPrefix + submission.key);
      setPending(pendingSubmissions(localStorage, receiptPrefix)); setMessage('Задание принято в общую очередь.');
    } catch (error) {
      if (error instanceof ApiError && ([400, 422].includes(error.status) || (error.status === 409 && String(error.body.code).replace(/^[0-9]{4}_/, '') !== 'IDEMPOTENCY_CONFLICT'))) {
        // Admission validation rejected the transaction. Auth/network failures
        // do not prove that a preceding request was never accepted.
        localStorage.removeItem(receiptPrefix + submission.key);
        setPending(pendingSubmissions(localStorage, receiptPrefix));
      }
      setMessage(String(error));
    } finally { sending.current = false; setActivity(null); }
  }
  async function reconcile(submission: Submission) {
    setActivity('submitting');
    try {
      const answer = await request<{ job_id: string }>(projectUrl(project) + '/submissions?request_key=' + encodeURIComponent(submission.key));
      setJobId(answer.job_id); localStorage.removeItem(receiptPrefix + submission.key);
      showPanel('execution');
      setPending(pendingSubmissions(localStorage, receiptPrefix)); setMessage('Найдена принятая заявка.');
    } catch (error) { setMessage(String(error)); } finally { setActivity(null); }
  }
  async function submit() {
    if (!saved || usesDraftWorld || missingBindings(bindings).length || !budget || !options.data || pending.length) return;
    const invalid = [...budgetErrors(budget, options.data.budget.limits[queue]), environmentError(environment, options.data)].filter(Boolean);
    if (invalid.length) { setMessage(invalid.join(' ')); return; }
    try { await send(snapshotSubmission(requestId(), saved, bindings, budget, environment, queue)); }
    catch (error) { setMessage('Не удалось отправить расчёт. ' + String(error)); }
  }
  const editable = !branch.protected && branch.is_branch_owner !== false && branch.access.capabilities.includes('edit');
  const canRun = branch.access.capabilities.includes('run') && branch.access.read_paths.includes('');
  const [previewMode,setPreviewMode]=useState<'auto'|'mine'|'editor'>('auto');
  const [peerSelection,setPeerSelection]=useState<{node?:string|null;world?:WorldSelection} | null>(null);
  const [peerAlias,setPeerAlias]=useState<string|null>(null);
  const worldAlias=Object.entries(bindings).find(([,name])=>name===world?.name || name===worldOrigin?.name)?.[0];
  const editDraft=useMemo<BoardDraft|null>(()=>{
    const draft:BoardDraft={};
    if(dirty){draft.graph=pipeline;draft.bindings=bindings;}
    if(inlineModel?.type==='ExperimentIntent'){
      const aliases=Object.entries(bindings).filter(([,name])=>name===inlineModel.name);
      if(aliases.length)draft.inputs=Object.fromEntries(aliases.map(([alias])=>[alias,inlineModel]));
    }
    if(world && worldAlias){
      const models:Record<string,Entity>={};
      const model=formDraft?.data as Entity|undefined;
      const origin=(model?.provenance as {derived_from?:{object_name:string}}|undefined)?.derived_from?.object_name;
      if(model?.type==='ExperimentIntent' && origin && world.data.model_bindings?.some(row=>row.input_ref===origin)){
        models[origin]={...model,name:origin};
      }
      if(inlineModel && world.data.model_bindings?.some(row=>row.input_ref===inlineModel.name))
        models[inlineModel.name]=inlineModel;
      if(worldDirty || Object.keys(models).length)draft.worlds={[worldAlias]:{world,models}};
    }
    return Object.keys(draft).length?draft:null;
  },[dirty,pipeline,bindings,world,worldAlias,worldDirty,formDraft,inlineModel]);
  const privateView=useWorkspacePreview(project,branchName,editable && !scope && activity!=='saving' ? sourceOrigin : null,baseRevision,editDraft);
  const localChanges=dirty || worldDirty || !!inlineModel || !!formDraft || localPython || Object.keys(positions).length>0 || Object.keys(worldPositions).length>0;
  const peer=space==='constructor' && privateView.view && (previewMode==='editor' || previewMode==='auto' && !localChanges)
    ? privateView.view : null;
  useEffect(()=>{setPreviewMode('auto');setPeerSelection(null);setPeerAlias(null);},[sourceOrigin,!!privateView.view]);
  const shownGraph=peer?.graph ?? pipeline,shownBindings=peer?.bindings ?? bindings;
  const alias=peerAlias??worldAlias;
  const peerWorld=alias ? peer?.worlds[alias] : undefined;
  const peerFiles=useMemo(()=>{
    if(!peer?.files || !peerWorld?.path)return {};
    const worldPaths=new Set(Object.values(peer.worlds).map(entry=>entry.path));
    return Object.fromEntries(Object.entries(peer.files).filter(([path])=>path!==peer.graph_path && !worldPaths.has(path))
      .concat(peer.files[peerWorld.path]===undefined ? [] : [[peerWorld.path,peer.files[peerWorld.path]]]));
  },[peer,peerWorld]);
  const shownWorld=peerWorld?.world ?? world;
  const shownBranch=useMemo(()=>{
    if(!peer)return branch;
    const items={...branch.project.items};
    for(const [alias,input] of Object.entries(peer.inputs??{})){
      const name=peer.bindings[alias];
      if(name)items[name]=input;
    }
    for(const entry of Object.values(peer.worlds)){Object.assign(items,entry.models);items[entry.world.name]=entry.world;}
    return {...branch,project:{...branch.project,items}};
  },[branch,peer]);
  const canEdit=editable && !peer && (!branch.active_workflow || !!sourceOrigin || dirty);
  const missingVerb = useMemo(() => {
    if (environment || !runtime.data) return false;
    const verbs = new Set(Object.values(runtime.data.catalogue.operations).map(row => row.contract.operation));
    return Object.values(pipeline.steps).some(step => !verbs.has(step.operation));
  }, [environment, runtime.data, pipeline.steps]);
  const invalidRun = missingVerb || !options.data || budgetErrors(budget, options.data.budget.limits[queue]).length > 0 || !!environmentError(environment, options.data);
  const worldRunBlocked = !!inlineModel || boardMode === 'world' && (!world || worldDirty || !Object.values(bindings).includes(world.name));
  const unassigned=missingBindings(bindings);
  const usesDraftWorld = worldDirty && !!worldAlias;
  const conflict = baseRevision !== null && baseRevision !== branch.revision;
  const graphFailure=dirty && saveError?.pipeline===pipeline && saveError.bindings===bindings ? saveError.reason : null;
  const hasSteps=Object.keys(pipeline.steps).length>0;
  const disconnected=useMemo(()=>{
    if(!dirty || !runtime.data)return;
    const catalogue=runtime.data.catalogue;
    const original=branch.project.items?.[branch.active_workflow ?? ''] as Pipeline|undefined;
    return Object.entries(pipeline.steps).find(([key,step])=>{
      if(step.obj!==null || original?.steps[key]?.obj===null)return false;
      const types=operationFor(step,catalogue.operations)?.input_port?.types;
      return types?.length && !types.includes('object') && !types.includes('MissionProject');
    })?.[1];
  },[dirty,pipeline,runtime.data,branch]);
  const autosave=!!runtime.data && !disconnected && canEdit && dirty && !busy && !graphFailure && !conflict && !!baseRevision && hasSteps &&
    !localPython && !usesDraftWorld && !unassigned.length;
  useEffect(()=>{
    if(!autosave)return;
    const timer=setTimeout(()=>void saveGraph(),1100);
    return ()=>clearTimeout(timer);
  },[autosave,pipeline,bindings,baseRevision]);
  const graphStatus=!dirty ? '' : usesDraftWorld ? 'Сначала сохраните мир.' : !hasSteps ? 'Добавьте операцию.' :
    disconnected ? 'Подключите данные к операции «'+(workflowNames[disconnected.operation] ?? readableName(disconnected.operation))+'».' :
    unassigned.length ? 'Выберите данные для входов: '+unassigned.join(', ') : localPython ? 'Закончите правку кода мира.' :
    activity==='saving' ? 'Сохраняю схему…' : autosave ? 'Схема изменена. Сохраню автоматически.' : 'Схема в черновике.';
  const formContext: DomainContext | undefined = runtime.data ? { projectId: project, branchId: branchName, revision: branch.revision, project: shownBranch.project, readPaths: branch.access.read_paths,
    capabilities: branch.access.capabilities, protected: branch.protected,
    catalogue: { ...runtime.data.catalogue, input_forms: runtime.data.input_forms, system_inputs: runtime.data.system_inputs } as FormCatalogue, forms: runtime.data.form_schemas } : undefined;
  const worldIssues = showWorldIssues && world ? missingWorldFields(world) : [];
  const shownSelection=peer && peerSelection?.node!==undefined ? peerSelection.node : selected;
  const inspectNode=(node:string|null,onBoard=false)=>{
    if (onBoard && !peer) {select(node);showPanel(null);return;}
    if(!node)showPanel(null);
    if(!peer){selectNode(node);return;}
    setPeerSelection(previous=>({...previous,node}));if(node){setBoardMode('pipeline');showPanel('inspector');}
  };
  const inspectWorld=(selection:WorldSelection)=>{
    if(!peer){selectWorld(selection);return;}
    setPeerSelection(previous=>({...previous,world:selection,...(['operation','input'].includes(selection.section)?{node:selection.id}:{})}));
    showPanel('inspector');
  };
  const chooseWorld=(entity:Entity)=>{
    if(peer){
      const entry=Object.entries(peer.worlds).find(([,row])=>row.world.name===entity.name);
      if(entry){setPeerAlias(entry[0]);setPeerSelection(null);setBoardMode('world');return;}
      setPreviewMode('mine');
    }
    const accepted=branch.project.items?.[entity.name];
    if(accepted)void openWorld(accepted);
  };
  const labelFor=useMemo(()=>projectLabels(shownBranch.project.items,shownWorld?.name),[shownBranch.project.items,shownWorld?.name]);
  const commands:React.ContextType<typeof BoardCommands>={
    enabled:space==='constructor' && canEdit && !busy && (boardMode==='world'||boardMode==='pipeline'),
    execute(action,node,edge){
      if(!commands.enabled)return;
      if(action==='undo' || action==='redo')return restoreBoard(action==='redo');
      if(action==='palette')return showPanel('palette');
      const physical=boardMode==='world';
      try {
        if(action==='disconnect' && edge){
          if(physical && world && !edge.id.startsWith('calculation:'))updateWorld(disconnectWorld(world,edge.id));
          else setPipeline(disconnectBlock(pipeline,bindings,edge.id));
          setWorldSelection(null);select(null);showPanel(null);setMessage('Связь удалена.');
          return;
        }
        if(!node)return;
        const id=physical?String(node.data.ref):node.id;
        const component=physical && node.data.kind==='component';
        if(physical && !component && node.data.kind!=='operation'){
          setMessage(diagnosticText('1967_UI_COPY_SELECTION_INVALID: Выберите отдельный объект мира или операцию вычислений.'));return;
        }
        if(action==='duplicate'){
          let copy;
          if(component && world){
            const result=duplicateComponent(world,id);
            updateWorld(result.world);copy=result.id;
          }else{
            const result=duplicateBlock(pipeline,bindings,id);
            setPipeline(result.pipeline);copy=result.id;
          }
          const location={x:node.position.x+45,y:node.position.y+(node.measured?.height??100)+24};
          if(physical){
            const key=(component?'component:':'calculation:')+copy;
            setWorldPositions({...worldPositions,[key]:location});
            setWorldSelection({section:component?'component':'operation',id:copy});
          }else setPositions({...positions,[copy]:location});
          if(!component)select(copy);
          showPanel(null);setMessage('Копия добавлена.');
          return;
        }
        if(component && world)updateWorld(removeComponent(world,id));
        else{
          if(fixedInputs && Object.hasOwn(bindings,id))throw Error(diagnosticText('2140_UI_PYTHON_INPUT_FIXED: Этот вход объявлен в Python. Измените его в IDE.'));
          const updated=removeBlock(pipeline,bindings,id);
          setPipeline(updated.pipeline);changeBindings(updated.bindings);
        }
        select(null);setWorldSelection(null);showPanel(null);setMessage('Блок удалён. Для отмены нажмите Ctrl+Z.');
      }catch(error){setMessage(String(error));}
    }
  };
  const previousBoard=useRef<{mode:BoardMode;panel:EdgePanel|null} | null>(null);
  function showGoals(entity?:Entity){
    if (boardMode==='goals' && !entity) return;
    previousBoard.current=boardMode==='pipeline' || boardMode==='world' ? {mode:boardMode,panel:activePanel} : null;
    // Related drafts can have a new name before their first save.
    setGoalsName(!entity || entity.name===shownWorld?.name || entity.name===worldOrigin?.name ? undefined : entity.name);
    setBoardMode('goals');showPanel(null);
  }
  const goalsEntity=goalsName ? shownBranch.project.items?.[goalsName] : shownWorld;
  const worldActions: WorldActions = { highlighted,highlight,previewModel,world:shownWorld, labelFor, selection: peer && peerSelection?.world || worldSelection, context: formContext, editable: canEdit && !busy,privatePreview:!!peer,
    openGoals: () => showGoals(),
    dirty: worldDirty, start: startWorld, open: chooseWorld, update: updateWorld, applyPhysical, select: inspectWorld, addComponent,
    showModel: name => setVisibleModels(previous => previous.includes(name) ? previous : [...previous, name]), save: saveWorld,
    prepareModel: component => {
      const form = modelFormFor(component);
      const descriptor = form && runtime.data?.form_schemas[form];
      if (!form || !descriptor || !world) return;
      const data = structuredClone(descriptor.draft);
      const prefix = component.id + '_model';
      let name = prefix, n = 2;
      while (branch.project.items?.[name]) name = prefix + '_' + n++;
      data.name = name;
      selectFormDraft({id:form, data});
      modelTarget.current = { component: component.id, form, system:world.data.system_id };
      showPanel('palette');
      requestAnimationFrame(() => document.getElementById(form.replace(':','_') + '_name')?.scrollIntoView({block:'center'}));
    },
    addWorkflow: addWorldWorkflow, connect: worldConnect, copyModel: entity => { if (copyConfiguration(entity,true)) showPanel('palette'); },
    removeComponent: id => { if (world) { try { updateWorld(removeComponent(world, id)); setWorldSelection(null); } catch (error) { setMessage(String(error)); } } } };
  const renderCalendar=(progress:boolean)=>branch.access.read_paths.includes('') && <Suspense fallback={<span>Загрузка расписания…</span>}><Calendar progress={progress} project={project} branch={branch} user={user}
          spatial={!progress && boardMode==='spatial'} editable={editable} budget={budget} options={options.data} environment={environment}
          openResult={id=>{setJobId(id);showPanel('execution');}}
          solverField={runtime.data?.form_schemas['operation:repair']?.schema.properties?.solver_method}
          schedulers={Object.fromEntries((runtime.data?.catalogue.engines ?? []).filter(e=>e.kind==='scheduler').map(e=>[e.plugin_id, e.capabilities ?? {}]))}
          onRevision={() => { void refreshBranch(); }} /></Suspense>;
  return <BoardCommands.Provider value={commands}><Context.Provider value={{ branch:shownBranch, fixedInputs, savedGraph: !dirty && saved?.revision===branch.revision && saved.name===pipeline.name, pipeline:shownGraph, setPipeline, bindings:shownBindings, setBindings, positions,
    setPositions:value=>{if(!peer){remember();setPositions(value);}},
    canConnect, clearWorld:()=>{setWorldSelection(null);showPanel(null);}, draftOrigin:!peer && worldDirty ? worldOrigin?.name : undefined,
    selected:shownSelection, select:inspectNode, operations, editable:canEdit, busy, saveEntity, job: jobQuery.data, result: result.data, jobId,
    runtime: runtime.data, runOptions:options.data, environment, formDraft:peer?null:formDraft, setFormDraft, checkConnection, proposed, acceptConnection,
    pending, retry: send, reconcile, canRun, selectFormDraft, copyConfiguration, configDrafts, restoreConfiguration,
    formContext, boardMode, showGoals, goals: goalsEntity
      ? <GoalsTable key={goalsName ?? shownWorld?.data.system_id} entity={goalsEntity} progress={renderCalendar(true)}
          actions={goalsName ? undefined : worldActions} labelFor={labelFor} close={()=>setBoardMode('world')}/>
      : <section className="empty-goals"><h2>Список целей</h2><p>Чтобы добавить источники и наблюдения, откройте или создайте мир.</p>
          <button onClick={()=>{setBoardMode('world');showPanel('palette');}}>Открыть объекты мира</button></section>,
    calendar: renderCalendar(false), worldActions, worldPositions, setWorldPositions:value=>{if(!peer){remember();setWorldPositions(value);}}, visibleModels, worldConnect }}><main className={'workbench-shell'+(space==='code'?' ide-workbench':'')}>
    <header className="work-header"><div className="project-switch"><strong>{projectTitle || readableName(branch.project.items?.metadata?.title, 'Проект')}</strong><button onClick={onBack} title="Сменить проект" aria-label="Сменить проект"><FolderOpen size={17} aria-hidden="true"/></button></div>
      <nav aria-label="Пространства проекта"><button aria-pressed={space === 'knowledge'} onClick={() => setSpace('knowledge')} title="Документация"><BookOpen size={16} aria-hidden="true"/>Документация</button>
        <button aria-pressed={space === 'constructor'} onClick={() => setSpace('constructor')} title="Конструктор"><Workflow size={16} aria-hidden="true"/>Конструктор</button>
        <button aria-pressed={space === 'code'} onClick={() => setSpace('code')} title="IDE"><CodeXml size={16} aria-hidden="true"/>IDE</button></nav><span className="branch-title" title={'Текущая ветвь ' + branchName}>
          <GitBranch size={15}/><b>{branchName}</b>
        </span>
      {space === 'code' && <MenuButton icon={Ellipsis} compact label="Инструменты IDE" popoverTarget="ide-tools"/>}
    {space==='code' && editable && branch.access.read_paths.includes('') &&
      <SketchControls project={project} branch={branch} graph={sourceOrigin??saved?.name??''} apply={restoreSketch}
        sketch={world && (dirty || worldDirty)?{world,graph:pipeline,bindings,positions,world_positions:worldPositions}:null}/>}

      {space === 'constructor' && <>
      <ExamplePicker onOpen={onOpenModel} />
      <MenuButton icon={Play} label="Запустить" className="run-project" disabled={!!peer || !canRun || busy || dirty || !saved || !!unassigned.length || invalidRun || !!pending.length || worldRunBlocked || usesDraftWorld} onClick={() => void submit()}/>
      </>}
    </header>
    <div className="status-strip" aria-live="polite">{graphFailure ? <span role="alert">Схема осталась в черновике. {graphFailure} {!conflict && canEdit &&
      <button onClick={()=>setSaveError(null)}>Повторить сохранение</button>}</span>
      : graphStatus ? <span>{graphStatus} {message && message!=='Схема вычислений сохранена.' && message}</span> : message || (space==='knowledge' ? 'Документация проекта' : space==='code' ? privateView.editorWarning || 'IDE проекта' : 'Конструктор проекта')}
      <span className="connection-status" data-testid="project-stream">{connected ? 'Изменения подключены' : 'Соединение с потоком изменений восстанавливается'}</span>
      {conflict && (dirty || worldDirty || formDraft
        ? <strong> {diagnosticText('1973_UI_DRAFT_BRANCH_CONFLICT: Ветка изменилась. Черновик сохранён; запись требует разрешения конфликта.')}</strong>
        : <span> В ветви появились изменения. Открыто выбранное состояние.</span>)}
      {branch.protected && <strong> Ветвь защищена.{branch.access.capabilities.includes('fork') && ' Выберите или создайте рабочую ветвь в «Git и ветви».'}</strong>}
    </div>
    {space==='constructor' && (privateView.view || privateView.message) && <div className="live-preview-controls">
      {privateView.view && <><MenuButton icon={CodeXml} label="Предпросмотр из IDE" aria-pressed={!!peer} onClick={()=>setPreviewMode('editor')}/>
        <MenuButton icon={PanelsTopLeft} label="Моя доска" aria-pressed={!peer} onClick={()=>setPreviewMode('mine')}/></>}
      {privateView.message && <span role="status">{privateView.message}</span>}
    </div>}
    {space==='constructor' && boardMode==='world' && worldIssues.length > 0 &&
      <section role="alert" className="world-issues"><strong>Заполните параметры мира</strong>
        {worldIssues.map(issue=><button key={issue.field} onClick={()=>{ selectWorld(issue.selection); setFocusIssue(issue); }}>{issue.label}</button>)}
      </section>}
    {storageError && <p role="alert">{storageError}</p>}
    {!!graphDrafts.length && <details className="graph-drafts"><summary>Черновики этой вкладки ({graphDrafts.length})</summary>
      {graphDrafts.map((value, index) => <button key={value.key} disabled={busy} onClick={() => restoreGraph(value)}>Вернуть черновик {index + 1}</button>)}
    </details>}
    {space === 'constructor' && <>
      <nav className="board-modes" aria-label="Режим доски">
        {(Object.keys(boardTitles) as BoardMode[]).map(mode=>{
          if ((mode==='calendar' || mode==='spatial') && !branch.access.read_paths.includes('')) return null;
          return <MenuButton key={mode} icon={boardIcons[mode]} label={boardTitles[mode]} aria-pressed={boardMode===mode}
            onClick={()=>{
              if(mode==='goals'){showGoals();return;}
              setBoardMode(mode);
              if(mode==='calendar' || mode==='spatial')showPanel(null);
              else if(boardMode==='goals')showPanel(previousBoard.current?.mode===mode ? previousBoard.current.panel : null);
            }}/>;
        })}
      </nav>
      {(boardMode==='pipeline' || boardMode==='world') &&
        <div className="board-tools" role="group" aria-label="Действия на доске">
          {(boardMode==='pipeline' || world) && branch.access.read_paths.includes('') &&
            <MenuButton icon={FileCode} label={boardMode==='world'?'Python мира':'Python вычислений'} aria-pressed={showCode} onClick={()=>setShowCode(!showCode)}/>}
          {boardMode==='world' && shownWorld && <>
            <span>{labelFor(shownWorld.name,'Мир')}, {peer ? 'предпросмотр' : worldDirty ? 'черновик мира' : 'сохранённый мир'}</span>
            <MenuButton icon={Save} label="Сохранить мир" disabled={!canEdit || busy || !!inlineModel || !worldDirty} onClick={()=>void saveWorld()}/>
          </>}
          {boardMode==='pipeline' && <span>Перетащите блок из «Объектов» или протяните линию от выхода к следующему блоку.</span>}
        </div>}
        {showCode && boardMode === 'world' && world && branch.access.read_paths.includes('') && <>
          <div hidden={!!peer}><WorldSource base={base} revision={branch.revision} world={world} onDraft={setLocalPython}
            applyPhysical={canEdit && !busy ? applyPhysical : undefined}/></div>
          {peerWorld && <WorldSource base={base} revision={branch.revision} world={peerWorld.world} peer sources={peerFiles}/>}
          </>}
        {showCode && boardMode === 'pipeline' && branch.access.read_paths.includes('') &&
          <GraphSource base={base} revision={baseRevision ?? branch.revision} pipeline={shownGraph} bindings={shownBindings}
            origin={sourceOrigin} selected={shownSelection}/>}
      {options.error && <p role="alert">{String(options.error)}</p>}
    </>}
    <div className={'docking space-' + space}>
      <EdgePanels active={space === 'constructor' || activePanel === 'agent' || activePanel === 'git' ? activePanel : null} visited={visitedPanels}
        onChange={showPanel} storageKey={draftKey + ':windows'} status={pending.length ? `${pending.length} без подтверждения` : jobQuery.data?.status==='DELETED' ? 'Удалено' : jobQuery.data?.phase}
        panels={{ ...(space==='constructor' && ['world','pipeline'].includes(boardMode) ? {palette:<Palette/>,inspector:<Inspector/>} : {}),
          ...(space === 'constructor' ? {
          run: <RunSettings queue={queue} options={options.data} budget={budget} environment={environment} disabled={busy || !canRun} onBudget={setBudget} onEnvironment={setEnvironment} />,
          execution: <Execution jobKey={jobKey} choose={link?.view==='queue'&&!link.run_id?setJobId:undefined} onPublished={revision=>{
            // Publishing a script adds one result definition. It leaves the board and its drafts intact.
            setBaseRevision(base=>base===branch.revision?revision:base);
            setSaved(step=>step?.revision===branch.revision?{...step,revision}:step);
            void refreshBranch();
          }} /> } : {}),
          git: activePanel === 'git' && <HistoryPanel project={project} title={projectTitle || 'Проект'} user={user} active={branch}
            canPublish={branch.access.capabilities.includes('members')} onCopy={onCopy}
            openGit={branch.access.capabilities.includes('edit') && branch.access.read_paths.includes('') ? () => {
              showPanel(null); gitHistory[1](true); setSpace('code');
            } : undefined}
            onOpen={name => {showPanel(null); if (name !== branchName) onBranch(name);}}
            onBack={() => showPanel(null)}/>,
          agent: activePanel === 'agent' && <AgentAccess user={user} branch={branch} space={space} selection={!branch.access.read_paths.includes('') ? undefined : space === 'constructor'
              ? boardMode === 'world' ? { world: world?.name, selected: worldSelection } : { graph: pipeline.name, node: selected, draft: dirty }
              : space === 'knowledge' ? knowledgeContext : codeContext} /> }}
        canvas={space === 'constructor' ? <MainBoard />
          : space === 'code' ? <Suspense fallback={<p role="status">Загрузка исходника…</p>}><GitHistory.Provider value={gitHistory}><SourceView project={project} branch={branch} user={user} onContext={setCodeContext}
          saving={busy} selected={selected} onSelect={id => { selectNode(id); setSpace('constructor'); }} /></GitHistory.Provider></Suspense>
      : !catalogue.data ? <p role={catalogue.error ? 'alert' : 'status'}>{catalogue.error ? String(catalogue.error) : 'Загрузка справки…'}</p>
      : <Suspense fallback={<p role="status">Загрузка пространства «Документация»…</p>}><Knowledge onOpenModel={onOpenModel} key={JSON.stringify(branch.access)} project={project} branch={branch}
          graph={{ definition: pipeline, bindings, dirty, revision: baseRevision }}
          catalogue={catalogue.data} user={user} onContext={setKnowledgeContext} target={articleTarget} onCloseTarget={() => setArticleTarget(null)} initialSubject={selected ? pipeline.steps[selected]?.operation : undefined}
          onAdd={identifier => {
            const op = operations.find(value => value.id === identifier);
            if (!op || !editable) { setMessage(diagnosticText('2124_UI_OPERATION_UNAVAILABLE: Операция недоступна в этой ветви или схеме вычислений.')); return; }
            const next=appendOperation(pipeline,bindings,op,{...runtime.data?.catalogue,items:branch.project.items,selected});
            setPipeline(next.pipeline); selectNode(next.id); setSpace('constructor');
          }} /></Suspense> } />
    </div>
  </main></Context.Provider></BoardCommands.Provider>;
}
