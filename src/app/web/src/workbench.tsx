import GraphSource from './graph-source.tsx';
import SketchControls,{type ReturnedSketch} from './sketch-controls.tsx';
import AuthoringLibrary, {type ProfileRef} from './authoring-library.tsx';
import WorldSource from './world-source.tsx';
import './workbench-vendors.css';
import { readableName, shownJson, technicalField } from './presentation.ts';
import { Activity, createContext, lazy, Suspense, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { DockviewReact, themeLight } from 'dockview-react';
import type { DockviewReadyEvent, IDockviewPanelProps } from 'dockview-react';
import { Background, Controls, Handle, Panel, Position, ReactFlow, useNodesState } from '@xyflow/react';
import type { Node, NodeProps, ReactFlowInstance } from '@xyflow/react';
import { useQuery } from '@tanstack/react-query';
import type { RJSFSchema } from '@rjsf/utils';
import { ApiError, branchUrl, projectUrl, request } from './api.ts';
import type { ArticleTarget, Branch, Catalogue, Entity, Job } from './api.ts';
import { appendOperation, missingBindings, editParameters, graphPageSize, graphWindow, newPipeline, projection } from './graph.ts';
import type { Pipeline, Positions, Step } from './graph.ts';
import { useProjectEvents, type GraphChange } from './project-events.ts';
import ContractForm from './contract-forms.tsx';
import type { FormDescriptor } from './contract-forms.tsx';
import { connectObject, operationFor, portLabel } from './typed-graph.ts';
import type { ConnectionCheck, PortOperation } from './typed-graph.ts';
import TrainingInputs from './training-inputs.tsx';
import RunSettings from './run-settings.tsx';
import SavedResult from './saved-result.tsx';
import JobLog from './job-log.tsx';
import { budgetErrors, environmentError, pendingSubmissions, persistSubmission, snapshotSubmission, submissionPrefix } from './submission.ts';
import type { Budget, EnvironmentChoice, RunOptions, Submission } from './submission.ts';
import type { DomainContext } from './domain-fields.tsx';
import type { FormCatalogue } from './input-contracts.ts';
import { formInput } from './input-contracts.ts';
import EdgePanels from './edge-panels.tsx';
import type { EdgePanel } from './edge-panels.tsx';
import WorldBoard from './world-board.tsx';
import ScenarioPicker, { type CreatedScenario } from './scenario-picker.tsx';
import { WorldPalette, WorldInspector } from './world-tools.tsx';
import type { WorldActions } from './world-tools.tsx';
import { missingWorldFields, modelFormFor } from './world-composition.ts';
import type { WorldIssue } from './world-composition.ts';
import { addL2L3, attachModel, mountComponent, removeComponent, linkedWorld } from './world.ts';
import type { World, WorldSelection } from './world.ts';
import GoalsTable from './goals-table.tsx';
import { goalRows, hasGoalCollection } from './goals.ts';

const AgentAccess = lazy(() => import('./agent-access.tsx'));
const Knowledge = lazy(() => import('./knowledge.tsx'));
const Calendar = lazy(() => import('./calendar.tsx'));
const SourceView = lazy(() => import('./source-view.tsx'));
const boardTitles = {world: 'Мир и модели', pipeline: 'Схема вычислений', calendar: 'Календарь расписания'};
type BoardMode = keyof typeof boardTitles;
type RuntimeCatalogue = { catalogue: { operations: Record<string, PortOperation>; engines: Record<string, any>[] };
  input_forms: Record<string, any>; system_inputs: Record<string, any>; form_schemas: Record<string, FormDescriptor> };
type ProposedConnection = { source: string; target: string; pipeline: Pipeline; bindings: Record<string, string>; result: ConnectionCheck };
type GraphDraft = { key: string; pipeline: Pipeline; bindings: Record<string, string>; positions: Positions; baseRevision: string | null;
  saved: { revision: string; name: string; pinned?: boolean } | null; sourceOrigin?: string | null; budget: Budget | null; environment: EnvironmentChoice };

type Operation = { id: string; operation: string; task: string | null; description: string;
  side_effect_class: string; interfaces: string[]; permissions?:string[]; input_types: string[]; result_types: string[];
  parameters_schema: RJSFSchema; execution_kind: string; provider_id: string; contract_version: string;
  capabilities?: Record<string, unknown> };
type Work = { branch: Branch; savedGraph: boolean; pipeline: Pipeline; setPipeline: (value: Pipeline) => void;
  bindings: Record<string, string>; setBindings: (value: Record<string, string>) => void;
  positions: Positions; setPositions: (value: Positions) => void; selected: string | null;
  select: (value: string | null) => void; operations: Operation[]; editable: boolean; busy: boolean;
  saveEntity: (entity: Entity, jsonOrigin?: string, revision?: string|null, profile?: ProfileRef) => Promise<{ revision: string }>; job: Job | undefined; result: unknown; jobId: string | null;
  runOptions?: RunOptions; environment: EnvironmentChoice; runtime: RuntimeCatalogue | undefined; formDraft: { id: string; data: Record<string, unknown> } | null;
  setFormDraft: (value: { id: string; data: Record<string, unknown> }) => void;
  checkConnection: (source: string, target: string) => Promise<void>; proposed: ProposedConnection | null;
  acceptConnection: () => void; pending: Submission[]; retry: (submission: Submission) => Promise<void>;
  reconcile: (submission: Submission) => Promise<void>; canRun: boolean; openPipeline: (pipeline: Pipeline) => void;
  formContext?: DomainContext; selectFormDraft: (value: ConfigurationDraft | null) => void;
  copyConfiguration: (value: Entity) => boolean; configDrafts: { key: string; value: ConfigurationDraft }[];
  restoreConfiguration: (key: string) => void; boardMode: BoardMode; calendar: React.ReactNode; worldActions: WorldActions;
  worldPositions: Positions; setWorldPositions: (value: Positions) => void; visibleModels: string[];
  worldConnect: (source: string, target: string, kind: string) => void };
type ConfigurationDraft = { id: string; data: Record<string, unknown> };
const Context = createContext<Work | null>(null);
function useWork() { const work = useContext(Context); if (!work) throw new Error('Missing workbench'); return work; }

function ContractNode({ data, isConnectable }: NodeProps) {
  return <div className="contract-node">
    {!!data.input && <><Handle id="obj" type="target" position={data.reversePorts?Position.Right:Position.Left} isConnectable={isConnectable} />
      <small>{String(data.input)}</small></>}
    <strong>{String(data.label)}</strong><small>{String(data.output ?? 'Тип не описан')}</small>
    {data.unavailable === true && <small>Операция отсутствует в локальном каталоге</small>}
    {typeof data.openGoals === 'function' && <button className="nodrag" onClick={event => { event.stopPropagation(); (data.openGoals as () => void)(); }}>
      Цели, {String(data.goalCount)}</button>}
    <Handle id="result" type="source" position={data.reversePorts?Position.Left:Position.Right} isConnectable={isConnectable} />
  </div>;
}
const nodeTypes = { contract: ContractNode };

function Canvas() {
  const work = useWork();
  const [goalsEntity, setGoalsEntity] = useState<Entity | null>(null);
  const [group, setGroup] = useState(0);
  const fullGraph = useMemo(() => projection(work.pipeline, work.bindings, work.positions),
    [work.pipeline, work.bindings, work.positions]);
  const grouped = fullGraph.nodes.length > 400;
  const pages = Math.ceil(fullGraph.nodes.length / graphPageSize);
  const page = Math.min(group, Math.max(0, pages - 1));
  useEffect(() => {
    if (!grouped || !work.selected) return;
    const index = fullGraph.nodes.findIndex(n => n.id === work.selected);
    if (index >= 0) setGroup(Math.floor(index / graphPageSize));
  }, [work.selected, grouped, fullGraph.nodes]);
  const graph = useMemo(() => {
    const view = graphWindow(fullGraph, page);
    const verbs = new Set(Object.values(work.runtime?.catalogue.operations ?? {}).map(row => row.contract.operation));
    const result = { nodes: view.nodes, edges: view.edges };
    result.nodes = result.nodes.map(node => {
      const step = work.pipeline.steps[node.id];
      const op = step && operationFor(step, work.runtime?.catalogue.operations ?? {});
      const input = work.branch.project.items?.[work.bindings[node.id]];
      return { ...node, type: 'contract', data: { ...node.data, label: String(node.data.label ?? node.id).split('\n').map(line=>readableName(line,'Объект')).join('\n'),
        ...(!step && hasGoalCollection(input) ? { goalCount: goalRows(input!).length, openGoals: () => setGoalsEntity(input!) } : {}),
        unavailable: !!work.runtime && !!step && !verbs.has(step.operation),
        input: step ? portLabel(op?.input_port) : null,
        output: step ? portLabel(op?.output_port) : input && portLabel({types:[input.type],formats:typeof input.format_id==='string'?[input.format_id]:[]}) } };
    });
    const edgeIds = new Set(result.edges.map(edge => edge.id));
    result.edges = result.edges.map(edge => {
      const pair = edge.source + ':' + edge.target;
      const combined = edgeIds.has('data:' + pair) && edgeIds.has('order:' + pair);
      return { ...edge, sourceHandle: 'result', targetHandle: 'obj', label: combined
        ? (edge.id === 'order:' + pair ? 'данные и порядок' : undefined) : edge.label };
    });
    return result;
  }, [fullGraph, page, work.pipeline, work.bindings, work.runtime, work.branch]);
  const outside = useMemo(() => {
    if (!grouped || !work.selected) return [];
    const inside = new Set(graph.nodes.map(n => n.id));
    if (!inside.has(work.selected)) return [];
    const others = fullGraph.edges.flatMap(e => e.source === work.selected ? [e.target] : e.target === work.selected ? [e.source] : []);
    return [...new Set(others.filter(id => !inside.has(id)))];
  }, [grouped, work.selected, fullGraph.edges, graph.nodes]);
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>(graph.nodes);
  const [view, setView] = useState<ReactFlowInstance<Node> | null>(null);
  useEffect(() => setNodes(graph.nodes), [graph]);
  useEffect(() => {
    const timer = setTimeout(() => { void view?.fitView({ padding: 40, maxZoom: 1 }); }, 50);
    return () => clearTimeout(timer);
  }, [view, graph.nodes.length, page]);
  return <div className="canvas" aria-label="Схема вычислений">
    <ReactFlow nodes={nodes} nodeTypes={nodeTypes} edges={graph.edges} elevateEdgesOnSelect={false} minZoom={0.1} fitView fitViewOptions={{ maxZoom: 1, padding: 40 }} onInit={setView}
      nodesConnectable={work.editable} deleteKeyCode={null}
      onNodesChange={onNodesChange}
      onNodeClick={(_, node) => work.select(node.id)}
      onNodeDragStop={(_, node) => work.setPositions({ ...work.positions, [node.id]: node.position })}
      onConnect={connection => {
        if (!work.editable || !connection.source || !connection.target || connection.source === connection.target) return;
        void work.checkConnection(connection.source, connection.target);
      }}>
      {grouped && <Panel position="top-center" className="graph-navigation">
        <label>Узлы графа <select value={page} onChange={e => setGroup(Number(e.target.value))}>
          {Array.from({length:pages}, (_,i) => <option key={i} value={i}>{i*graphPageSize+1}–{Math.min((i+1)*graphPageSize,fullGraph.nodes.length)} из {fullGraph.nodes.length}</option>)}
        </select></label>
        {!!outside.length && <label>Связи с другими группами <select value="" onChange={e => { if(e.target.value) work.select(e.target.value); }}>
          <option value="">Перейти к узлу</option>{outside.map(id => <option key={id} value={id}>{readableName(id,'Узел')}</option>)}
        </select></label>}
      </Panel>}
      <Background /><Controls fitViewOptions={{ padding: 40, maxZoom: 1 }} />
    </ReactFlow>
    {!graph.nodes.length && <p className="canvas-hint">Добавьте вход из проекта и операцию из палитры.</p>}
    {goalsEntity && <GoalsTable entity={goalsEntity} close={() => setGoalsEntity(null)} />}
  </div>;
}

function MainBoard({api}: IDockviewPanelProps) {
  const work = useWork();
  useEffect(() => { api.setTitle(boardTitles[work.boardMode]); }, [api, work.boardMode]);
  return <>
    <Activity mode={work.boardMode === 'calendar' ? 'visible' : 'hidden'}>{work.calendar}</Activity>
    {work.boardMode === 'pipeline' && <Canvas />}
    {work.boardMode === 'world' && <WorldBoard world={work.worldActions.world} pipeline={work.pipeline}
    bindings={work.bindings} positions={work.worldPositions} move={work.setWorldPositions} visibleModels={work.visibleModels}
    items={work.branch.project.items ?? {}} editable={work.editable} select={work.worldActions.select} connect={work.worldConnect} actions={work.worldActions} />}
  </>;
}

function Palette() {
  const work = useWork();
  const [search, setSearch] = useState('');
  const [object, setObject] = useState('');
  const [alias, setAlias] = useState('input');
  const [entityText, setEntityText] = useState('{\n  "type": "DataProduct",\n  "name": "input",\n  "format_id": "user-data",\n  "data": {}\n}');
  const [error, setError] = useState('');
  const [configurationOpen, setConfigurationOpen] = useState(false);
  useEffect(() => { if (work.formDraft) setConfigurationOpen(true); }, [work.formDraft?.id, work.formDraft?.data.name]);
  const modelDraft=work.formDraft && ['input:spacecraft_model','input:antenna_model'].includes(work.formDraft.id) ? work.formDraft : null;
  const presets=modelDraft ? Object.values(work.branch.project.items ?? {}).filter(item=>{
    const path='/items/'+item.name.replace(/~/g,'~0').replace(/\//g,'~1');
    return item.type==='ExperimentIntent' && (item.scenario as any)?.scenario===(modelDraft.data.scenario as any)?.scenario
      && !Object.keys(item.payload_refs ?? {}).length && work.branch.access.read_paths.some(scope=>!scope || scope===path || path.startsWith(scope+'/'));
  }) : [];
  return <section className="panel-content">
    {work.boardMode === 'world' && <><WorldPalette actions={work.worldActions} /><AuthoringLibrary world={work.worldActions} save={(entity,profile)=>work.saveEntity(entity,undefined,undefined,profile)}/></>}
    <h2>Объекты проекта</h2>
    <ul className="object-list">{Object.values(work.branch.project.items ?? {}).map(item => <li key={item.name}>
      <button onClick={() => {
        if (item.type === 'PipelineDefinition') {
          work.openPipeline(item as Pipeline);
          work.select(null);
        } else if (item.format_id === 'experiment-system-1.0') work.worldActions.open(item);
        else setObject(item.name);
      }}>{readableName(item.name,'Объект')}<small>{item.type}</small></button>
      {item.type !== 'PipelineDefinition' && work.runtime?.form_schemas['type:' + item.type] && <button className="text-button"
        disabled={!work.editable || work.busy} onClick={() => { if (work.copyConfiguration(item)) setConfigurationOpen(true); }}>
        Изменить {readableName(item.name,'объект')}</button>}
      </li>)}</ul>
    <fieldset disabled={!(work.editable || work.canRun) || work.busy}>
      <legend>Вход графа</legend>
      <label htmlFor="input-object">Объект</label><select id="input-object" value={object} onChange={event => setObject(event.target.value)}>
        <option value="">Выберите объект</option>{Object.values(work.branch.project.items ?? {}).map(item =>
          <option key={item.name} value={item.name}>{readableName(item.name,'Объект')}</option>)}</select>
      <label>Имя входа<input value={alias} onChange={event => setAlias(event.target.value)} /></label>
      <button onClick={() => {
        if (!/^[A-Za-z][A-Za-z0-9_]*$/.test(alias) || work.pipeline.steps[alias] || ['__proto__','constructor','prototype'].includes(alias)) {
          setError('Укажите имя входа из латинских букв, цифр и _.'); return;
        }
        setError(''); work.setBindings({ ...work.bindings, [alias]: object });
      }}>{Object.hasOwn(work.bindings,alias) ? 'Изменить вход' : 'Добавить вход'}</button>
    </fieldset>
    <details open={configurationOpen} onToggle={event => setConfigurationOpen(event.currentTarget.open)}><summary>Добавить конфигурацию</summary>
      <label>Форма конфигурации<select value={work.formDraft?.id ?? ''} onChange={event => {
        if (!event.target.value) { work.selectFormDraft(null); return; }
        const form = work.runtime?.form_schemas[event.target.value];
        if (form) work.selectFormDraft({ id: event.target.value, data: structuredClone(form.draft) });
      }}><option value="">JSON объекта</option>
        {Object.entries(work.runtime?.form_schemas ?? {}).filter(([, form]) => form.kind === 'configuration').map(([id, form]) =>
          <option key={id} value={id}>{form.title}</option>)}</select></label>
      {modelDraft && presets.length>0 && <label>Заполнить из физического входа<select disabled={!work.editable || work.busy} value="" onChange={event=>{
        const item=presets.find(row=>row.name===event.target.value);
        if (!item) return;
        const origin={project_id:work.branch.project_id,object_name:item.name,revision:work.branch.revision};
        const metadata=item.provenance as Record<string,unknown> | undefined;
        const id=typeof metadata?.input_form==='string' && work.runtime?.form_schemas['input:'+metadata.input_form]
          ? 'input:'+metadata.input_form : 'type:'+item.type;
        const data={...structuredClone(item),name:modelDraft.data.name,provenance:{...metadata,derived_from:origin,physical_input_source:origin}};
        work.setFormDraft({id,data});
      }}><option value="">Выберите сохранённую модель</option>{presets.map(item=><option key={item.name} value={item.name}>{readableName(item.name,'Объект')}</option>)}</select></label>}
      {work.formDraft && work.runtime?.form_schemas[work.formDraft.id] && <ContractForm id={work.formDraft.id}
        descriptor={work.runtime.form_schemas[work.formDraft.id]} data={work.formDraft.data} disabled={!work.editable || work.busy}
        context={work.formContext}
        onChange={data => work.setFormDraft({ id: work.formDraft!.id, data })}
        onSubmit={data => { try { void work.saveEntity(formInput(data, work.formDraft!.id) as Entity).then(() => setError('')).catch(reason => setError(String(reason))); }
          catch (reason) { setError(String(reason)); } }} />}
      {work.formDraft && <button onClick={() => setEntityText(JSON.stringify(work.formDraft!.data, null, 2))}>Перенести черновик в JSON</button>}
      <label htmlFor="configuration-json">Описание объекта (JSON)</label><textarea id="configuration-json" rows={10} value={entityText} onChange={event => setEntityText(event.target.value)} />
      {work.formDraft && <button onClick={() => {
        try { work.setFormDraft({ id: work.formDraft!.id, data: formInput(JSON.parse(entityText), work.formDraft!.id) }); setError(''); }
        catch (reason) { setError(String(reason)); }
      }}>Открыть JSON в форме</button>}
      <button disabled={!work.editable || work.busy} onClick={() => {
        try { const entity = formInput(JSON.parse(entityText), work.formDraft?.id) as Entity; void work.saveEntity(entity).catch(reason => setError(String(reason))); }
        catch (reason) { setError(String(reason)); }
      }}>Сохранить объект</button>
    </details>
    {!!work.configDrafts.length && <details><summary>Черновики конфигураций ({work.configDrafts.length})</summary>
      {work.configDrafts.map(item => <button key={item.key} onClick={() => { work.restoreConfiguration(item.key); setConfigurationOpen(true); }}>
        Вернуть форму {readableName(item.value.data.name || work.runtime?.form_schemas[item.value.id]?.title || item.value.id,'Объект')}</button>)}
    </details>}
    {error && <p role="alert">{error}</p>}
    <h2>Операции</h2>
    <label>Поиск операции<input value={search} onChange={event => setSearch(event.target.value)} /></label>
    <ul className="operation-list">{work.operations.filter(op => (op.id + readableName(op.id) + op.description).toLowerCase().includes(search.toLowerCase())).map(op =>
      <li key={op.id}><button data-operation={op.id} disabled={!work.editable} onClick={() => {
        const next=appendOperation(work.pipeline,work.bindings,op);
        work.setPipeline(next.pipeline); work.select(next.id);
      }}>{readableName(op.id,'Операция')}<small>Вход: {op.input_types.join(', ')}. Результат: {op.result_types.join(', ')}</small></button></li>)}</ul>
  </section>;
}

function Inspector() {
  const work = useWork();
  return work.boardMode === 'world' && work.worldActions.selection?.section !== 'operation'
    ? <WorldInspector actions={work.worldActions} /> : <PipelineInspector />;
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
  if (!step || !work.selected) return <section className="panel-content"><h2>Параметры</h2><p>Выберите операцию на схеме.</p>
    {work.selected && <p>Вход: {readableName(work.bindings[work.selected],'Вход')}</p>}</section>;
  const descriptor = work.operations.find(item => item.operation === step.operation && item.task === (step.attributes?.task ?? step.task ?? null));
  const update = (value: Step) => work.setPipeline({ ...work.pipeline, steps: { ...work.pipeline.steps, [work.selected!]: value } });
  const parameters = { ...step.attributes, ...Object.fromEntries(Object.entries(step).filter(([key]) => !['operation', 'obj', 'after', 'attributes'].includes(key))) };
  const formId = 'operation:' + descriptor?.id;
  const form = work.runtime?.form_schemas[formId];
  return <section className="panel-content">
    <h2>{readableName(work.selected,'Шаг')}: {step.operation}</h2><p>{descriptor?.description}</p>
    {(['train','propose','generate_training_instances','simulate_training','benchmark'].includes(step.operation) || descriptor?.execution_kind==='trainer') &&
      <TrainingInputs saved={work.savedGraph} id={work.selected} branch={work.branch} pipeline={work.pipeline} bindings={work.bindings} options={work.runOptions}
        environment={work.environment} engines={work.runtime?.catalogue.engines ?? []} select={work.select} editable={work.editable && !work.busy}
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
      <label htmlFor="step-source">Источник объекта</label><select id="step-source" value={source} onChange={event => setSource(event.target.value)}>
        <option value="">Проект</option>{[...Object.keys(work.bindings), ...Object.keys(work.pipeline.steps)].filter(id => id !== work.selected).map(id =>
          <option key={id} value={id}>{readableName(id,'Узел')}</option>)}</select>
      <button onClick={() => source ? void work.checkConnection(source, work.selected!) : update({ ...step, obj: null })}>
        {source ? 'Проверить и связать' : 'Использовать контекст проекта'}</button>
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
            <option key={key} value={key}>{String((descriptor.parameters_schema.properties?.[key] as RJSFSchema)?.title ?? key)}</option>)}
        </datalist>
        <label>Вход или результат<select value={parameterSource} onChange={event=>setParameterSource(event.target.value)}>
          <option value="">Выберите блок</option>{[...Object.keys(work.bindings),...Object.keys(work.pipeline.steps)]
            .filter(key=>key!==work.selected).map(key=><option key={key} value={key}>{readableName(key,'Блок')}</option>)}
        </select></label>
        <button disabled={!/^[A-Za-z][A-Za-z0-9_]*$/.test(parameterPort) || ['obj','attributes','after','operation','task'].includes(parameterPort) || technicalField(parameterPort) || !parameterSource} onClick={()=>update(editParameters(step,{[parameterPort]:'@'+parameterSource}))}>Связать параметр</button>
      </details>}
      {descriptor && <AuthoringLibrary key={editorKey} operation={{name:step.operation,task:step.task??step.attributes?.task,
        apply:values=>update(editParameters(step,values))}}/>}
      {form && <ContractForm id={formId} descriptor={form} data={parameters} disabled={!work.editable || work.busy}
        context={work.formContext}
        onChange={values => update(editParameters(step, values, Object.keys(form.schema.properties ?? {})))} />}
      <details><summary>Все поля шага (JSON)</summary>
        <label htmlFor="step-json">Шаг</label><textarea id="step-json" rows={14} value={raw} onChange={event => setJsonDraft({ key: editorKey, text: event.target.value })} />
        <button onClick={() => { try { const value = JSON.parse(raw) as Step; if (!value.operation) throw new Error('Нужна операция');
          update(value); setJsonDraft(null); setError(''); } catch (reason) { setError(String(reason)); } }}>Применить поля</button>
      </details>
    </fieldset>
    {error && <p role="alert">{error}</p>}
    <p>Связи и параметры окончательно проверяются контрактом planner при подаче задания.</p>
  </section>;
}

function Execution() {
  const work = useWork();
  const saved = work.result as { revision?: string; result?: unknown; manifest?: unknown } | undefined;
  return <section className="panel-content">
    {!!work.pending.length && <section className="pending-submissions"><h2>Нет подтверждения отправки</h2>
      <p>Эти заявки сохраняют выбранные данные, окружение и бюджет. Сначала проверьте приём или повторите ту же заявку.</p>
      {work.pending.map(item => <div key={item.key} className="pending-submission">
        <strong>{readableName(item.body.object_name)}</strong>
        <button disabled={work.busy} onClick={() => void work.reconcile(item)}>Проверить приём</button>
        <button disabled={work.busy || !work.canRun} onClick={() => void work.retry(item)}>Повторить исходную заявку</button>
      </div>)}
    </section>}
    {!work.jobId ? <p>Сохраните граф и отправьте его в очередь.</p> : <>
      <p role="status"><strong>{work.job?.phase ?? 'Получение состояния…'}</strong></p>
      {work.job?.error != null && <pre role="alert">{typeof work.job.error === 'string' ? readableName(work.job.error) : shownJson(work.job.error)}</pre>}
      {work.job?.status === 'FAILED' && <JobLog project={work.branch.project_id} job={work.jobId}/>}
      {work.job?.resource_wait != null && <p>Ожидание ресурсов: {shownJson(work.job.resource_wait)}</p>}
      {work.job?.compute_budget && <details><summary>Закреплённый бюджет задания</summary><pre data-testid="job-budget">{JSON.stringify(work.job.compute_budget, null, 2)}</pre></details>}
      {saved !== undefined && <>
        <div data-testid="job-result"><SavedResult result={saved.result} /></div>
        <details><summary>Происхождение и окружение запуска</summary><pre>{shownJson(saved.manifest)}</pre></details></>}
    </>}
  </section>;
}

const components = { canvas: MainBoard, palette: Palette, inspector: Inspector, execution: Execution };

type WorkbenchProps = {project:string; projectTitle?:string; branchName:string; user:string; onBack:()=>void; onOpenScenario:(value:CreatedScenario)=>void};

export function Workbench(props: WorkbenchProps) {
  const {project,branchName,onBack} = props;
  const [graphChange,setGraphChange]=useState<GraphChange|null>(null);
  const connected = useProjectEvents(project,event=>{if(event.branch_id===branchName)setGraphChange(event);});
  const query = useQuery({ queryKey: ['branch', project, branchName], queryFn: () => request<Branch>(branchUrl(project, branchName)),
    gcTime: 0, refetchInterval: 5000 });
  if (query.error) return <section><p role="alert">{String(query.error)}</p><button onClick={onBack}>К проектам</button></section>;
  if (!query.data) return <p role="status">Загрузка проекта…</p>;
  const paths = query.data.access.read_paths;
  const scope = paths.includes('') ? '' : JSON.stringify([...new Set(paths)].sort());
  return <BranchWorkbench key={JSON.stringify([props.user,project,branchName,scope])} {...props}
    branch={query.data} graphChange={graphChange} scope={scope} connected={connected} refreshBranch={query.refetch}/>;
}

function BranchWorkbench({project, projectTitle, branchName, user, onBack, onOpenScenario, branch, scope, connected, refreshBranch, graphChange}:
    WorkbenchProps & {branch:Branch; graphChange:GraphChange|null; scope:string; connected:boolean; refreshBranch:()=>Promise<{data?:Branch}>}) {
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
  const [selected, select] = useState<string | null>(null);
  const [boardMode, setBoardMode] = useState<BoardMode>(initial?.boardMode === 'calendar' && !branch.access.read_paths.includes('') ? 'world' : initial?.boardMode ?? 'world');
  const [world, changeWorld] = useState<World | null>(initial?.world ?? null);
  const [worldDirty, setWorldDirty] = useState(initial?.worldDirty ?? false);
  const [worldOrigin, setWorldOrigin] = useState<{ name: string; revision: string } | null>(initial?.worldOrigin ?? null);
  const [worldSelection, setWorldSelection] = useState<WorldSelection | null>(null);
  const [worldPositions, setWorldPositions] = useState<Positions>(initial?.worldPositions ?? {});
  const [visibleModels, setVisibleModels] = useState<string[]>(initial?.visibleModels ?? []);
  const [activePanel, setActivePanel] = useState<EdgePanel | null>(null);
  const [showCode, setShowCode] = useState(false);
  const [visitedPanels, setVisitedPanels] = useState<EdgePanel[]>([]);
  const showPanel = useCallback((panel: EdgePanel | null) => {
    if (panel) setVisitedPanels(previous => previous.includes(panel) ? previous : [...previous, panel]);
    setActivePanel(panel);
  }, []);
  const selectNode = (id: string | null) => { select(id); if (id) { setBoardMode('pipeline'); showPanel('inspector'); } };
  const [space, setSpace] = useState<'constructor' | 'knowledge' | 'code'>('constructor');
  const [articleTarget, setArticleTarget] = useState<ArticleTarget | null>(null);
  const [knowledgeContext, setKnowledgeContext] = useState<Record<string, unknown>>({});
  const [codeContext, setCodeContext] = useState<Record<string, unknown>>({});
  const [baseRevision, setBaseRevision] = useState<string | null>(() => initial?.baseRevision ?? null);
  const [saved, setSaved] = useState<{ revision: string; name: string; pinned?: boolean } | null>(null);
  const [sourceOrigin, setSourceOrigin] = useState<string | null>(initial?.sourceOrigin ?? null);
  const [dirty, setDirty] = useState(initial?.dirty ?? !!initial);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState(initial ? 'Восстановлен черновик этой вкладки.' : '');
  const [jobId, setJobId] = useState<string | null>(() => sessionStorage.getItem(jobKey));
  const [pending, setPending] = useState<Submission[]>(() => pendingSubmissions(localStorage, receiptPrefix));
  const [budget, setBudget] = useState<Budget | null>(initial?.budget ?? null);
  const [environment, setEnvironment] = useState<EnvironmentChoice>(initial?.environment ?? null);
  const [formDraft, changeFormDraft] = useState<ConfigurationDraft | null>(initial?.formDraft ?? null);
  const [configDrafts, setConfigDrafts] = useState<{ key: string; value: ConfigurationDraft }[]>(initial?.configDrafts ?? []);
  const [storageError, setStorageError] = useState('');
  const [proposed, setProposed] = useState<ProposedConnection | null>(null);
  const sending = useRef(false);
  const latest = useRef({ pipeline, bindings });
  const openingGraph = useRef(0);
  latest.current = { pipeline, bindings };
  useEffect(() => {
    const origin = branch.project.items?.metadata?.provenance as { scenario_world?: string; scenario_graph?: string } | undefined;
    if (!origin?.scenario_world || !origin.scenario_graph || initial?.dirty || initial?.worldDirty) return;
    const items = branch.project.items ?? {};
    const chosenWorld = items[initial?.world?.name ?? origin.scenario_world];
    const chosenGraph = items[initial?.sourceOrigin ?? origin.scenario_graph];
    if (chosenWorld?.format_id !== 'experiment-system-1.0' || chosenGraph?.type !== 'PipelineDefinition') return;
    changeWorld(structuredClone(chosenWorld) as World);
    setWorldOrigin({ name: chosenWorld.name, revision: branch.revision });
    void openPipeline(chosenGraph as Pipeline, boardMode, chosenWorld.name);
  }, []);
  useEffect(()=>{
    // Adopt only updates to the graph currently open. A local draft keeps its base for conflict resolution.
    if (!graphChange || graphChange.revision !== branch.revision || baseRevision === branch.revision ||
        dirty || worldDirty || formDraft || busy || !graphChange.entity_ref.startsWith('/items/')) return;
    const name=graphChange.entity_ref.slice(7).replaceAll('~1','/').replaceAll('~0','~');
    if (name!==sourceOrigin && graphChange.payload.previous_graph!==sourceOrigin) return;
    const graph=branch.project.items?.[name];
    if (graph?.type==='PipelineDefinition') void openPipeline(graph as Pipeline,boardMode);
  },[graphChange,branch.revision]);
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
    } catch { setStorageError('Хранилище вкладки недоступно или заполнено. Черновики остаются в памяти; сохраните их на сервере или скопируйте JSON до закрытия.'); }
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
    refetchInterval: query => ['COMPLETE', 'FAILED', 'CANCELLED'].includes(query.state.data?.status ?? '') ? false : 800 });
  const result = useQuery({ queryKey: ['result', project, jobId], enabled: jobQuery.data?.status === 'COMPLETE',
    queryFn: () => request(projectUrl(project) + '/jobs/' + jobId + '/result') });
  function versionName(original: string) {
    let name = original + '_copy', index = 2;
    while (branch?.project.items?.[name]) name = original + '_copy_' + index++;
    return name;
  }
  const setPipeline = (value: Pipeline) => {
    changePipeline(saved && value.name === saved.name ? { ...value, name: versionName(value.name) } : value);
    setDirty(true); setSaved(null); setProposed(null);
  };
  const setBindings = (value: Record<string, string>) => {
    changeBindings(value); setDirty(true); setProposed(null);
    if (saved && (saved.pinned || missingBindings(value).length)) {
      changePipeline({ ...pipeline, name: versionName(pipeline.name) }); setSaved(null);
    } else if (saved && branch) setSaved({ ...saved, revision: branch.revision });
  };
  function setFormDraft(value: ConfigurationDraft | null) {
    if (modelTarget.current && value && value.data.type==='ExperimentIntent') modelTarget.current.form=value.id;
    changeFormDraft(value);
    if (value?.id === 'input:experiment_system') { changeWorld(value.data as World); setWorldDirty(true); setWorldOrigin(null); }
  }
  function updateWorld(value: World) {
    let next = value;
    if (worldOrigin && value.name === worldOrigin.name) {
      next = { ...value, name: versionName(value.name), provenance: { ...(value.provenance as object ?? {}), derived_from: { project_id: project,
        revision: worldOrigin.revision, object_name: worldOrigin.name } } };
    }
    changeWorld(next); setWorldDirty(true);
    if (formDraft?.id === 'input:experiment_system') changeFormDraft({ id: formDraft.id, data: next });
    return next;
  }
  const [showWorldIssues, setShowWorldIssues] = useState(false);
  const [focusIssue, setFocusIssue] = useState<WorldIssue | null>(null);
  const modelTarget = useRef<{ component: string; form: string; system: string } | null>(null);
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
    if (selection.section === 'operation') select(selection.id);
    showPanel('inspector');
  }
  function startWorld() {
    const descriptor = runtime.data?.form_schemas['input:experiment_system'];
    if (!descriptor) return;
    if (world && worldDirty) setConfigDrafts(previous => [...previous, { key: crypto.randomUUID(), value: { id: 'input:experiment_system', data: structuredClone(world) } }]);
    const value = structuredClone(descriptor.draft) as World;
    let name = 'world', index = 2; while (branch?.project.items?.[name]) name = 'world_' + index++;
    value.name = name; value.data.system_id = name;
    setShowWorldIssues(false); modelTarget.current = null;
    changeWorld(value); setWorldOrigin(null); setWorldDirty(true); setWorldPositions({}); setVisibleModels([]);
    setBoardMode('world'); setWorldSelection({ section: 'system', id: 'world' }); showPanel('palette');
  }
  async function openWorld(entity: Entity) {
    if (!branch || !Array.isArray((entity.data as any)?.components)) { setMessage('Состав не загружен целиком; откройте разрешённые данные через Python API.'); return; }
    if (world && worldDirty) setConfigDrafts(previous => [...previous, { key: crypto.randomUUID(), value: { id: 'input:experiment_system', data: structuredClone(world) } }]);
    setShowWorldIssues(false); modelTarget.current = null;
    changeWorld(structuredClone(entity) as World); setWorldOrigin({ name: entity.name, revision: branch.revision });
    setWorldDirty(false); setWorldPositions({}); setVisibleModels([]); setWorldSelection(null); setBoardMode('world');
    const selection = ++openingGraph.current;
    if (dirty || Object.values(bindings).includes(entity.name)) return;
    const graphs = Object.values(branch.project.items ?? {}).filter(item=>item.type==='PipelineDefinition');
    if (graphs.length === 1) {
      await openPipeline(graphs[0] as Pipeline, 'world', entity.name);
      return;
    }
    const previous = latest.current;
    let match: Pipeline | undefined;
    try {
      for (const graph of graphs) {
        const pinned = await request<{ bindings: Record<string,string> }>(base+'/workflow-bindings?'+new URLSearchParams({
          revision: branch.revision, object_name: graph.name }));
        if (openingGraph.current !== selection || latest.current.pipeline !== previous.pipeline || latest.current.bindings !== previous.bindings) return;
        if (!Object.values(pinned.bindings).includes(entity.name)) continue;
        if (match) {
          setMessage('У этого мира несколько графов. Выберите нужный во вкладке «Объекты».'); return;
        }
        match = graph as Pipeline;
      }
      if (match) await openPipeline(match, 'world', entity.name);
    } catch (error) { if (openingGraph.current === selection) setMessage(String(error)); }
  }
  async function restoreSketch(value:ReturnedSketch){
    const changed=value.world;
    let revision=value.revision;
    for(const [name,model] of Object.entries(value.models)){
      const copy=versionName(name);
      revision=(await saveEntity({...model,name:copy},name,revision)).revision;
      for(const row of changed.data.model_bindings??[])if(row.input_ref===name)row.input_ref=copy;
      for(const row of changed.data.components)if(row.input_ref===name)row.input_ref=copy;
    }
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
      setMessage(rebound ? 'Мир подключён к черновику графа. Сохраните граф для запуска.' : 'Мир сохранён.');
    } catch (error) { setMessage(String(error)); }
  }
  function addComponent(kind: string, roles: string[], title: string) {
    if (!world) return;
    const value = structuredClone(world);
    let n=1;
    while (value.data.components.some(c=>c.id===kind+'_'+n)) n++;
    const id=kind+'_'+n;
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
        if (!sender?.roles.includes('transmitter') || !receiver?.roles.includes('receiver')) throw new Error('Линия связывает передатчик с приёмником.');
        const next=structuredClone(world);
        let number=1;
        while(next.data.connections.some(connection=>connection.id==='link_'+number)) number++;
        const id='link_'+number;
        next.data.connections.push({ id, transmitter_id: sender.id, receiver_id: receiver.id }); updateWorld(next); setWorldSelection({ section: 'connection', id });
      } else setMessage('Выберите совместимые порты: вход модели и объект, прибор и носитель или передатчик и приёмник.');
    } catch (error) { setMessage(String(error)); }
  }
  function addWorldWorkflow() {
    if (!world) return;
    let alias = 'world', index = 2;
    while (pipeline.steps[alias] || (bindings[alias] && bindings[alias] !== world.name)) alias = 'world_' + index++;
    setBindings({ ...bindings, [alias]: world.name });
    const next = addL2L3(pipeline, alias);
    if (!Object.keys(pipeline.steps).length) next.name = world.name + '_pipeline';
    setPipeline(next); setMessage('Добавлены подготовка программы, расчёт расписания и исполнение.');
  }
  function selectFormDraft(value: ConfigurationDraft | null) {
    modelTarget.current = null;
    if (formDraft) setConfigDrafts(previous => [...previous, { key: crypto.randomUUID(), value: structuredClone(formDraft) }]);
    setFormDraft(value);
  }
  function restoreConfiguration(key: string) {
    const selected = configDrafts.find(item => item.key === key);
    if (!selected) return;
    selectFormDraft(selected.value); setConfigDrafts(previous => previous.filter(item => item.key !== key));
  }
  function copyConfiguration(entity: Entity) {
    if (!branch || !runtime.data || typeof entity.name !== 'string') return false;
    const path = '/items/' + entity.name.replace(/~/g, '~0').replace(/\//g, '~1');
    if (!branch.access.read_paths.some(scope => !scope || path === scope || path.startsWith(scope + '/'))) {
      setMessage('Для копии конфигурации нужно чтение объекта целиком.'); return false;
    }
    if (entity.payload_refs && Object.keys(entity.payload_refs).length) {
      setMessage('Объект содержит внешние данные. Для такой копии используйте явные ArtifactRef через Python API.'); return false;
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
    setMessage('Открыта копия конфигурации. Исходный объект сохранён.');
    return true;
  }
  function stashGraph() {
    if (!dirty) return;
    const value: GraphDraft = structuredClone({ key: graphDraftPrefix + crypto.randomUUID(), pipeline, bindings, positions, baseRevision, saved, sourceOrigin, budget, environment });
    sessionStorage.setItem(value.key, JSON.stringify(value));
    setGraphDrafts(previous => [...previous, value]);
  }
  async function openPipeline(value: Pipeline, mode: BoardMode = 'pipeline', requiredWorld?: string) {
    if (!branch) return;
    const version = ++openingGraph.current, previous = latest.current;
    let pinned;
    try {
      pinned = await request<{ bindings: Record<string, string>; pinned_inputs: boolean }>(base + '/workflow-bindings?' + new URLSearchParams({
        revision: branch.revision, object_name: value.name }));
      if (version !== openingGraph.current || requiredWorld && !Object.values(pinned.bindings).includes(requiredWorld)) return;
      if (latest.current.pipeline !== previous.pipeline || latest.current.bindings !== previous.bindings) {
        setMessage('За время открытия граф был изменён. Выберите состояние ещё раз.'); return;
      }
      stashGraph();
    } catch (error) { if (version === openingGraph.current) setMessage(String(error)); return; }
    changePipeline(structuredClone(value)); changeBindings(pinned.bindings); setPositions({}); setProposed(null);
    setBaseRevision(branch.revision); setSaved({ revision: branch.revision, name: value.name, pinned: pinned.pinned_inputs }); setDirty(false);
    setSourceOrigin(value.name);
    setMessage(Object.keys(pinned.bindings).length ? 'Открыт граф с сохранёнными входами.' : 'Открыт граф. Укажите входы запуска.');
    if (!worldDirty) {
      const linked=linkedWorld(branch.project.items??{}, previous.bindings, pinned.bindings, world?.name, requiredWorld);
      if(linked){
        changeWorld(structuredClone(linked));setWorldOrigin({name:linked.name,revision:branch.revision});
        setWorldPositions({});setWorldSelection(null);setVisibleModels([]);
      }
    }
    setBoardMode(mode);
  }
  function restoreGraph(value: GraphDraft) {
    try { stashGraph(); } catch (error) { setMessage('Не удалось сохранить черновик: ' + String(error)); return; }
    changePipeline(value.pipeline); changeBindings(value.bindings); setPositions(value.positions); setBaseRevision(value.baseRevision);
    setSaved(value.saved); setBudget(value.budget); setEnvironment(value.environment); setProposed(null); setDirty(true);
    setSourceOrigin(value.sourceOrigin ?? value.saved?.name ?? null);
    sessionStorage.removeItem(value.key); setGraphDrafts(previous => previous.filter(item => item.key !== value.key));
    setMessage('Черновик графа открыт с исходными данными.');
  }
  async function checkConnection(source: string, target: string) {
    if (!runtime.data || !branch || busy || branch.protected || !branch.access.capabilities.includes('edit')) return;
    const destination = pipeline.steps[target] && operationFor(pipeline.steps[target], runtime.data.catalogue.operations);
    const origin = pipeline.steps[source] && operationFor(pipeline.steps[source], runtime.data.catalogue.operations);
    if (!destination || source === target) { setMessage('Контракт операции назначения недоступен.'); return; }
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
        setMessage('Граф изменился во время проверки; проверьте связь ещё раз.'); return;
      }
      selectNode(target);
      if (result.status === 'COMPATIBLE') setPipeline(connectObject(pipeline, source, target));
      setProposed({ source, target, pipeline, bindings, result });
    } catch (error) { setMessage(String(error)); }
  }
  function acceptConnection() {
    if (!proposed || proposed.result.status !== 'UNKNOWN' || proposed.pipeline !== pipeline || proposed.bindings !== bindings) {
      setMessage('Граф изменился; проверьте связь ещё раз.'); return;
    }
    setPipeline(connectObject(pipeline, proposed.source, proposed.target)); setProposed(null);
  }
  async function saveEntity(entity: Entity,jsonOrigin?: string, revision=baseRevision, profile?:ProfileRef) {
    const parent = (entity.provenance as {derived_from?:{project_id?:string;object_name?:string}} | undefined)?.derived_from;
    if (!jsonOrigin && parent?.project_id===project && entity.type!=='PipelineDefinition') jsonOrigin=parent.object_name;
    setBusy(true);
    try {
      const answer = await request<{ revision: string }>(base + '/configure', { base_revision: revision, entity, ...(profile?{library_profile:profile}:{}), ...(jsonOrigin?{json_origin:jsonOrigin}:{}) });
      setBaseRevision(answer.revision); const refreshed=await refreshBranch();
      const target = modelTarget.current;
      if (target && world?.data.system_id === target.system && formDraft?.id === target.form && entity.name === formDraft.data.name
          && entity.type === 'ExperimentIntent' && world.data.components.some(c => c.id === target.component)) {
        const next = attachModel(world, target.component, entity.name);
        updateWorld(next); modelTarget.current = null;
        selectWorld({section:'binding', id:String(next.data.model_bindings!.findIndex(row => row.component_id === target.component))});
        setMessage('Вход модели сохранён. Выберите объект модели для привязки.');
      }
      return {...answer,entity:refreshed.data?.project.items?.[entity.name]};
    } finally { setBusy(false); }
  }
  async function saveGraph() {
    setBusy(true); setMessage('');
    try {
      const answer = await request<{ revision: string }>(base + '/configure', { base_revision: baseRevision, entity: pipeline, bindings,
        ...(sourceOrigin ? { source_origin: sourceOrigin } : {}) });
      const published = await request<{ pinned_inputs: boolean }>(base + '/workflow-bindings?' + new URLSearchParams({
        revision: answer.revision, object_name: pipeline.name }));
      setBaseRevision(answer.revision); setSaved({ revision: answer.revision, name: pipeline.name, pinned: published.pinned_inputs }); setDirty(false);
      setSourceOrigin(pipeline.name);
      sessionStorage.removeItem(draftKey); await refreshBranch(); setMessage('Граф сохранён.');
    } catch (error) {
      const detail = error instanceof ApiError && error.body.draft_id ? ' Черновик сохранён.' : '';
      setMessage(String(error) + detail);
    } finally { setBusy(false); }
  }
  async function send(submission: Submission) {
    if (sending.current) return;
    sending.current = true;
    showPanel('execution');
    setBusy(true); setMessage('');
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
    } finally { sending.current = false; setBusy(false); }
  }
  async function reconcile(submission: Submission) {
    setBusy(true);
    try {
      const answer = await request<{ job_id: string }>(projectUrl(project) + '/submissions?request_key=' + encodeURIComponent(submission.key));
      setJobId(answer.job_id); localStorage.removeItem(receiptPrefix + submission.key);
      showPanel('execution');
      setPending(pendingSubmissions(localStorage, receiptPrefix)); setMessage('Найдена принятая заявка.');
    } catch (error) { setMessage(String(error)); } finally { setBusy(false); }
  }
  async function submit() {
    if (!saved || missingBindings(bindings).length || !budget || !options.data || pending.length) return;
    const invalid = [...budgetErrors(budget, options.data.budget.limits[queue]), environmentError(environment, options.data)].filter(Boolean);
    if (invalid.length) { setMessage(invalid.join(' ')); return; }
    await send(snapshotSubmission(crypto.randomUUID(), saved, bindings, budget, environment, queue));
  }
  function ready(event: DockviewReadyEvent) {
    event.api.addPanel({ id: 'canvas', component: 'canvas', title: boardTitles[boardMode] });
  }
  const editable = !branch.protected && branch.is_branch_owner !== false && branch.access.capabilities.includes('edit');
  const canRun = branch.access.capabilities.includes('run') && branch.access.read_paths.includes('');
  const missingVerb = useMemo(() => {
    if (environment || !runtime.data) return false;
    const verbs = new Set(Object.values(runtime.data.catalogue.operations).map(row => row.contract.operation));
    return Object.values(pipeline.steps).some(step => !verbs.has(step.operation));
  }, [environment, runtime.data, pipeline.steps]);
  const invalidRun = missingVerb || !options.data || budgetErrors(budget, options.data.budget.limits[queue]).length > 0 || !!environmentError(environment, options.data);
  const worldRunBlocked = boardMode === 'world' && (!world || worldDirty || !Object.values(bindings).includes(world.name));
  const unassigned=missingBindings(bindings);
  const usesDraftWorld = worldDirty && !!world && Object.values(bindings).includes(world.name);
  const conflict = baseRevision !== null && baseRevision !== branch.revision;
  const formContext: DomainContext | undefined = runtime.data ? { projectId: project, branchId: branchName, revision: branch.revision, project: branch.project, readPaths: branch.access.read_paths,
    capabilities: branch.access.capabilities, protected: branch.protected,
    catalogue: { ...runtime.data.catalogue, input_forms: runtime.data.input_forms, system_inputs: runtime.data.system_inputs } as FormCatalogue, forms: runtime.data.form_schemas } : undefined;
  const worldIssues = showWorldIssues && world ? missingWorldFields(world) : [];
  const worldActions: WorldActions = { world, selection: worldSelection, context: formContext, editable: editable && !busy,
    dirty: worldDirty, start: startWorld, open: openWorld, update: updateWorld, select: selectWorld, addComponent,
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
    addWorkflow: addWorldWorkflow, connect: worldConnect, copyModel: entity => { if (copyConfiguration(entity)) showPanel('palette'); },
    removeComponent: id => { if (world) { try { updateWorld(removeComponent(world, id)); setWorldSelection(null); } catch (error) { setMessage(String(error)); } } } };
  return <Context.Provider value={{ branch, savedGraph: !dirty && saved?.revision===branch.revision && saved.name===pipeline.name, pipeline, setPipeline, bindings, setBindings, positions, setPositions,
    selected, select: selectNode, operations, editable, busy, saveEntity, job: jobQuery.data, result: result.data, jobId,
    runtime: runtime.data, runOptions:options.data, environment, formDraft, setFormDraft, checkConnection, proposed, acceptConnection,
    pending, retry: send, reconcile, canRun, openPipeline, selectFormDraft, copyConfiguration, configDrafts, restoreConfiguration,
    formContext, boardMode, calendar: branch.access.read_paths.includes('') && <Suspense fallback={<span>Загрузка календаря…</span>}><Calendar project={project} branch={branch} user={user}
          editable={editable} budget={budget} options={options.data} environment={environment}
          schedulerMethods={Object.fromEntries((runtime.data?.catalogue.engines ?? []).filter(e=>e.kind==='scheduler').map(e=>[e.plugin_id, e.capabilities?.solver_methods ?? []]))}
          onRevision={() => { void refreshBranch(); }} /></Suspense>, worldActions, worldPositions, setWorldPositions, visibleModels, worldConnect }}><main className="workbench-shell">
    <header className="work-header"><div className="project-switch"><strong>{projectTitle || readableName(branch.project.items?.metadata?.title, 'Проект')}</strong><button onClick={onBack}>Сменить проект</button></div>
      <nav aria-label="Пространства проекта"><button aria-pressed={space === 'knowledge'} onClick={() => setSpace('knowledge')}>Документация</button>
        <button aria-pressed={space === 'constructor'} onClick={() => setSpace('constructor')}>Конструктор</button>
        <button aria-pressed={space === 'code'} onClick={() => setSpace('code')}>IDE</button></nav><span>{branchName}</span>
      {space === 'constructor' && <>
      <ScenarioPicker onOpen={onOpenScenario} />
      <label>Название графа<input value={pipeline.name} disabled={!editable} onChange={event => setPipeline({ ...pipeline, name: event.target.value })} /></label>
      {editable && <button disabled={busy} onClick={()=>{
        stashGraph(); let name='workflow',n=2;while(branch.project.items?.[name] || name===pipeline.name)name='workflow_'+n++;
        const fresh=newPipeline(name);
        changePipeline(fresh);changeBindings({});setPositions({});setSaved(null);setSourceOrigin(null);
        setDirty(true);setBaseRevision(branch.revision);setProposed(null);select(null);setBoardMode('pipeline');showPanel('palette');
      }}>Новый граф</button>}
      {saved && editable && <button disabled={busy} onClick={() => setPipeline({ ...structuredClone(pipeline), name: pipeline.name + '_copy' })}>Создать копию графа</button>}
      <button disabled={!editable || busy || usesDraftWorld || !!unassigned.length || !Object.keys(pipeline.steps).length} onClick={() => void saveGraph()}>Сохранить граф</button>
      {!!unassigned.length && <small>Выберите объекты для входов: {unassigned.join(', ')}.</small>}
      {usesDraftWorld && <small>Заполните и сохраните мир, чтобы сохранить вычисления.</small>}
      <button disabled={!canRun || busy || !saved || !!unassigned.length || invalidRun || !!pending.length || worldRunBlocked} onClick={() => void submit()}>Запустить</button>
      </>}
    </header>
    <div className="status-strip" aria-live="polite">{message || (dirty ? 'Есть несохранённые изменения' : space === 'knowledge' ? 'Документация проекта' : space === 'code' ? 'IDE проекта' : 'Редактор графа')}
      <span className="connection-status" data-testid="project-stream">{connected ? 'Изменения подключены' : 'Соединение с потоком изменений восстанавливается'}</span>
      {conflict && (dirty || worldDirty || formDraft
        ? <strong> Ветка изменилась. Черновик сохранён; запись требует разрешения конфликта.</strong>
        : <span> В ветви появились изменения. Открыто выбранное состояние.</span>)}
      {branch.protected && <strong> Исходная ветвь защищена. Создайте свой вариант в списке проектов.</strong>}
    </div>
    {space==='code' && editable && branch.access.read_paths.includes('') &&
      <SketchControls project={project} branch={branch} graph={sourceOrigin??saved?.name??''} apply={restoreSketch}
        sketch={world && (dirty || worldDirty)?{world,graph:pipeline,bindings,positions,world_positions:worldPositions}:null}/>}
    {space==='constructor' && boardMode==='world' && worldIssues.length > 0 &&
      <section role="alert" className="world-issues"><strong>Заполните параметры мира</strong>
        {worldIssues.map(issue=><button key={issue.field} onClick={()=>{ selectWorld(issue.selection); setFocusIssue(issue); }}>{issue.label}</button>)}
      </section>}
    {storageError && <p role="alert">{storageError}</p>}
    {!!graphDrafts.length && <details className="graph-drafts"><summary>Черновики этой вкладки ({graphDrafts.length})</summary>
      {graphDrafts.map(value => <button key={value.key} disabled={busy} onClick={() => restoreGraph(value)}>Вернуть черновик {value.pipeline.name}</button>)}
    </details>}
    {space === 'constructor' && <>
      <nav className="board-modes" aria-label="Режим доски"><button aria-pressed={boardMode === 'world'} onClick={() => setBoardMode('world')}>Мир и модели</button>
        <button aria-pressed={boardMode === 'pipeline'} onClick={() => setBoardMode('pipeline')}>Вычисления</button>
        {(boardMode === 'pipeline' || boardMode === 'world' && world) && branch.access.read_paths.includes('') &&
          <button aria-pressed={showCode} onClick={()=>setShowCode(!showCode)}>{boardMode === 'world' ? 'Python мира' : 'Python графа'}</button>}
        {branch.access.read_paths.includes('') && <button aria-pressed={boardMode === 'calendar'} onClick={() => { setBoardMode('calendar'); showPanel(null); }}>Календарь</button>}
        {boardMode === 'world' && world && <><span>{readableName(world.name,'Мир')}, {worldDirty ? 'черновик мира' : 'сохранённый мир'}</span>
          <button disabled={!editable || busy || !worldDirty} onClick={() => void saveWorld()}>Сохранить мир</button></>}
      </nav>
        {showCode && boardMode === 'world' && world && branch.access.read_paths.includes('') &&
          <WorldSource base={base} revision={branch.revision} world={world} saveModel={saveEntity} nextName={versionName} update={editable && !busy ? updateWorld : undefined} />}
        {showCode && boardMode === 'pipeline' && branch.access.read_paths.includes('') &&
          <GraphSource base={base} revision={baseRevision ?? branch.revision} pipeline={pipeline} bindings={bindings}
            origin={sourceOrigin} selected={selected}/>}
      {options.error && <p role="alert">{String(options.error)}</p>}
    </>}
    <div className={'docking space-' + space}>
      <EdgePanels active={space === 'constructor' || activePanel === 'agent' ? activePanel : null} visited={visitedPanels}
        onChange={showPanel} storageKey={draftKey + ':windows'} status={pending.length ? `${pending.length} без подтверждения` : jobQuery.data?.phase}
        panels={{ ...(space === 'constructor' ? { palette: <Palette />, inspector: <Inspector />,
          run: <RunSettings queue={queue} options={options.data} budget={budget} environment={environment} disabled={busy || !canRun} onBudget={setBudget} onEnvironment={setEnvironment} />,
          execution: <Execution /> } : {}), agent: activePanel === 'agent' && <Suspense fallback={<p>Загрузка…</p>}>
            <AgentAccess onArticle={target => { setArticleTarget(target); setSpace('knowledge'); showPanel(null); }}
              project={project} user={user} branch={branch} space={space} selection={!branch.access.read_paths.includes('') ? undefined : space === 'constructor'
              ? boardMode === 'world' ? { world: world?.name, selected: worldSelection } : { graph: pipeline.name, node: selected, draft: dirty }
              : space === 'knowledge' ? knowledgeContext : codeContext} /></Suspense> }}
        canvas={space === 'constructor' ? <DockviewReact components={components} onReady={ready} theme={themeLight} />
          : space === 'code' ? <Suspense fallback={<p role="status">Загрузка исходника…</p>}><SourceView project={project} branch={branch} user={user} onContext={setCodeContext}
          initialGraph={sourceOrigin ?? saved?.name} selected={selected} onSelect={(name, id) => {
            const graph = branch.project.items?.[name];
            if (graph?.type === 'PipelineDefinition') {
              if (pipeline.name !== name || dirty) openPipeline(graph as Pipeline);
              selectNode(id); setSpace('constructor');
            }
          }} /></Suspense>
      : !catalogue.data ? <p role={catalogue.error ? 'alert' : 'status'}>{catalogue.error ? String(catalogue.error) : 'Загрузка справки…'}</p>
      : <Suspense fallback={<p role="status">Загрузка пространства «Документация»…</p>}><Knowledge key={JSON.stringify(branch.access)} project={project} branch={branch}
          graph={{ definition: pipeline, bindings, dirty, revision: baseRevision }}
          catalogue={catalogue.data} user={user} onContext={setKnowledgeContext} target={articleTarget} onCloseTarget={() => setArticleTarget(null)} initialSubject={selected ? pipeline.steps[selected]?.operation : undefined}
          onAdd={identifier => {
            const op = operations.find(value => value.id === identifier);
            if (!op || !editable) { setMessage('Операция недоступна в этой ветви или сохраняемом графе.'); return; }
            const next=appendOperation(pipeline,bindings,op);
            setPipeline(next.pipeline); selectNode(next.id); setSpace('constructor');
          }} /></Suspense> } />
    </div>
  </main></Context.Provider>;
}
