import { createContext, lazy, Suspense, useContext, useEffect, useMemo, useState } from 'react';
import { DockviewReact, themeLight } from 'dockview-react';
import type { DockviewReadyEvent } from 'dockview-react';
import { Background, Controls, ReactFlow, useNodesState } from '@xyflow/react';
import type { Node, ReactFlowInstance } from '@xyflow/react';
import { useQuery } from '@tanstack/react-query';
import Form from '@rjsf/core';
import validator from '@rjsf/validator-ajv8';
import type { RJSFSchema } from '@rjsf/utils';
import { ApiError, branchUrl, projectUrl, request } from './api.ts';
import type { Branch, Catalogue, Entity, Job } from './api.ts';
import { editParameters, newPipeline, projection } from './graph.ts';
import type { Pipeline, Positions, Step } from './graph.ts';
import { useProjectEvents } from './project-events.ts';

const Knowledge = lazy(() => import('./knowledge.tsx'));

type Operation = { id: string; operation: string; task: string | null; description: string;
  side_effect_class: string; interfaces: string[]; input_types: string[]; result_types: string[];
  parameters_schema: RJSFSchema; execution_kind: string; provider_id: string; contract_version: string };
type Work = { branch: Branch; pipeline: Pipeline; setPipeline: (value: Pipeline) => void;
  bindings: Record<string, string>; setBindings: (value: Record<string, string>) => void;
  positions: Positions; setPositions: (value: Positions) => void; selected: string | null;
  select: (value: string | null) => void; operations: Operation[]; editable: boolean; busy: boolean;
  saveEntity: (entity: Entity) => Promise<void>; job: Job | undefined; result: unknown; jobId: string | null };
const Context = createContext<Work | null>(null);
function useWork() { const work = useContext(Context); if (!work) throw new Error('Missing workbench'); return work; }

function Canvas() {
  const work = useWork();
  const graph = useMemo(() => projection(work.pipeline, work.bindings, work.positions), [work.pipeline, work.bindings, work.positions]);
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>(graph.nodes);
  const [view, setView] = useState<ReactFlowInstance<Node> | null>(null);
  useEffect(() => setNodes(graph.nodes), [graph]);
  useEffect(() => {
    const timer = setTimeout(() => { void view?.fitView({ padding: .2, maxZoom: 1 }); }, 50);
    return () => clearTimeout(timer);
  }, [view, graph.nodes.length]);
  return <div className="canvas" aria-label="Схема вычислений">
    <ReactFlow nodes={nodes} edges={graph.edges} fitView fitViewOptions={{ maxZoom: 1 }} onInit={setView}
      nodesConnectable={work.editable} deleteKeyCode={null}
      onNodesChange={onNodesChange}
      onNodeClick={(_, node) => work.select(node.id)}
      onNodeDragStop={(_, node) => work.setPositions({ ...work.positions, [node.id]: node.position })}
      onConnect={connection => {
        if (!work.editable || !connection.source || !connection.target || connection.source === connection.target) return;
        const step = work.pipeline.steps[connection.target];
        if (step) work.setPipeline({ ...work.pipeline, steps: { ...work.pipeline.steps,
          [connection.target]: { ...step, obj: '@' + connection.source } } });
      }}>
      <Background /><Controls />
    </ReactFlow>
    {!graph.nodes.length && <p className="canvas-hint">Добавьте вход из проекта и операцию из палитры.</p>}
  </div>;
}

function Palette() {
  const work = useWork();
  const [search, setSearch] = useState('');
  const [object, setObject] = useState('');
  const [alias, setAlias] = useState('input');
  const [entityText, setEntityText] = useState('{\n  "type": "DataProduct",\n  "name": "input",\n  "format_id": "user-data",\n  "data": {}\n}');
  const [error, setError] = useState('');
  return <section className="panel-content">
    <h2>Объекты проекта</h2>
    <ul className="object-list">{Object.values(work.branch.project.items ?? {}).map(item => <li key={item.name}>
      <button onClick={() => {
        if (item.type === 'PipelineDefinition') {
          work.setPipeline({ ...structuredClone(item), name: item.name + '_copy' } as Pipeline);
          work.select(null);
        } else setObject(item.name);
      }}>{item.name}<small>{item.type}</small></button></li>)}</ul>
    <fieldset disabled={!work.editable || work.busy}>
      <legend>Вход графа</legend>
      <label htmlFor="input-object">Объект</label><select id="input-object" value={object} onChange={event => setObject(event.target.value)}>
        <option value="">Выберите объект</option>{Object.values(work.branch.project.items ?? {}).map(item =>
          <option key={item.name}>{item.name}</option>)}</select>
      <label>Имя входа<input value={alias} onChange={event => setAlias(event.target.value)} /></label>
      <button onClick={() => {
        if (!object || !/^[A-Za-z][A-Za-z0-9_]*$/.test(alias) || work.pipeline.steps[alias] || work.bindings[alias]) {
          setError('Выберите объект и новое имя входа из латинских букв, цифр и _.'); return;
        }
        setError(''); work.setBindings({ ...work.bindings, [alias]: object });
      }}>Добавить вход</button>
    </fieldset>
    <details><summary>Добавить конфигурацию</summary>
      <label>Описание объекта (JSON)<textarea rows={10} value={entityText} onChange={event => setEntityText(event.target.value)} /></label>
      <button disabled={!work.editable || work.busy} onClick={() => {
        try { const entity = JSON.parse(entityText) as Entity; void work.saveEntity(entity).catch(reason => setError(String(reason))); }
        catch (reason) { setError(String(reason)); }
      }}>Сохранить объект</button>
    </details>
    {error && <p role="alert">{error}</p>}
    <h2>Операции</h2>
    <label>Поиск операции<input value={search} onChange={event => setSearch(event.target.value)} /></label>
    <ul className="operation-list">{work.operations.filter(op => (op.id + op.description).toLowerCase().includes(search.toLowerCase())).map(op =>
      <li key={op.id}><button disabled={!work.editable} onClick={() => {
        let index = 1; while (work.pipeline.steps['step_' + index] || work.bindings['step_' + index]) index++;
        const id = 'step_' + index;
        const firstInput = Object.keys(work.bindings)[0];
        work.setPipeline({ ...work.pipeline, steps: { ...work.pipeline.steps, [id]: {
          operation: op.operation, obj: firstInput ? '@' + firstInput : null,
          attributes: op.task ? { task: op.task } : {},
        } } }); work.select(id);
      }}>{op.id}<small>{op.input_types.join(', ')} → {op.result_types.join(', ')}</small></button></li>)}</ul>
  </section>;
}

function Inspector() {
  const work = useWork();
  const step = work.selected ? work.pipeline.steps[work.selected] : undefined;
  const [raw, setRaw] = useState('');
  const [error, setError] = useState('');
  useEffect(() => { setRaw(JSON.stringify(step ?? {}, null, 2)); setError(''); }, [step]);
  if (!step || !work.selected) return <section className="panel-content"><h2>Параметры</h2><p>Выберите операцию на схеме.</p>
    {work.selected && <p>Вход: {work.bindings[work.selected]}</p>}</section>;
  const descriptor = work.operations.find(item => item.operation === step.operation && item.task === (step.attributes?.task ?? step.task ?? null));
  const update = (value: Step) => work.setPipeline({ ...work.pipeline, steps: { ...work.pipeline.steps, [work.selected!]: value } });
  const parameters = { ...step.attributes, ...Object.fromEntries(Object.entries(step).filter(([key]) => !['operation', 'obj', 'after', 'attributes'].includes(key))) };
  // Schema-free values remain explicit JSON below. Do not invent a scientific type.
  const schema = descriptor?.parameters_schema;
  const formProperties = Object.fromEntries(Object.entries(schema?.properties ?? {}).filter(([, value]) =>
    typeof value === 'object' && (value.type || value.enum)));
  const editableSchema: RJSFSchema = { type: 'object', properties: formProperties,
    required: (schema?.required ?? []).filter(key => key in formProperties) };
  return <section className="panel-content">
    <h2>{work.selected}: {step.operation}</h2><p>{descriptor?.description}</p>
    <p className="subtle">{descriptor?.provider_id} · контракт {descriptor?.contract_version}</p>
    <fieldset disabled={!work.editable || work.busy}>
      <label htmlFor="step-source">Источник объекта</label><select id="step-source" value={step.obj ?? ''} onChange={event => update({ ...step, obj: event.target.value || null })}>
        <option value="">Проект</option>{[...Object.keys(work.bindings), ...Object.keys(work.pipeline.steps)].filter(id => id !== work.selected).map(id =>
          <option key={id} value={'@' + id}>{id}</option>)}</select>
      {step.operation === 'inspect' && <label>Поле объекта<input value={String(parameters.get ?? '')} onChange={event =>
        update(editParameters(step, { get: event.target.value }))} /></label>}
      {Object.keys(formProperties).length > 0 && <Form schema={editableSchema} validator={validator}
        formData={Object.fromEntries(Object.entries(parameters).filter(([key]) => key in formProperties))}
        onChange={event => update(editParameters(step, event.formData ?? {}, Object.keys(formProperties)))}
        uiSchema={{ 'ui:submitButtonOptions': { norender: true } }} />}
      <details><summary>Все поля шага (JSON)</summary>
        <label>Шаг<textarea rows={14} value={raw} onChange={event => setRaw(event.target.value)} /></label>
        <button onClick={() => { try { const value = JSON.parse(raw) as Step; if (!value.operation) throw new Error('Нужна операция');
          update(value); setError(''); } catch (reason) { setError(String(reason)); } }}>Применить поля</button>
      </details>
    </fieldset>
    {error && <p role="alert">{error}</p>}
    <p>Связи и параметры окончательно проверяются контрактом planner при подаче задания.</p>
  </section>;
}

function Execution() {
  const work = useWork();
  const saved = work.result as { revision?: string; result?: unknown; manifest?: unknown } | undefined;
  const steps = (saved?.result as { data?: { steps?: Record<string, { status: string; output?: { value?: unknown } }> } } | undefined)?.data?.steps;
  return <section className="panel-content">
    {!work.jobId ? <p>Сохраните граф и отправьте его в очередь.</p> : <>
      <p role="status"><strong>{work.job?.phase ?? 'Получение состояния…'}</strong> · <code>{work.jobId}</code></p>
      {saved !== undefined && <><p className="subtle">Исходная ревизия: {saved.revision}</p>
        <div data-testid="job-result">{steps ? <table className="result-table"><thead><tr><th>Шаг</th><th>Состояние</th><th>Результат</th></tr></thead>
          <tbody>{Object.entries(steps).map(([id, row]) => <tr key={id}><td>{id}</td><td>{row.status}</td>
            <td><pre>{JSON.stringify(row.output?.value ?? row.output ?? null, null, 2)}</pre></td></tr>)}</tbody></table>
          : <pre>{JSON.stringify(saved.result, null, 2)}</pre>}</div>
        <details><summary>Происхождение и окружение запуска</summary><pre>{JSON.stringify(saved.manifest, null, 2)}</pre></details></>}
    </>}
  </section>;
}

const components = { canvas: Canvas, palette: Palette, inspector: Inspector, execution: Execution };

export function Workbench({ project, branchName, user, onBack }: { project: string; branchName: string; user: string; onBack: () => void }) {
  const connected = useProjectEvents(project);
  const base = branchUrl(project, branchName);
  const branchQuery = useQuery({ queryKey: ['branch', project, branchName], queryFn: () => request<Branch>(base), refetchInterval: 5000 });
  const catalogue = useQuery({ queryKey: ['catalogue'], queryFn: () => request<Catalogue>('/api/catalogue') });
  const draftKey = `aps-draft:${user}:${project}:${branchName}`;
  const initial = useMemo(() => {
    try {
      const raw = sessionStorage.getItem(draftKey);
      if (!raw) return null;
      const value = JSON.parse(raw) as { pipeline: Pipeline; bindings: Record<string, string>; positions: Positions; baseRevision: string | null };
      return value.pipeline?.type === 'PipelineDefinition' && value.pipeline.steps && value.bindings ? value : null;
    } catch { return null; }
  }, [draftKey]);
  const [pipeline, changePipeline] = useState<Pipeline>(() => initial?.pipeline ?? newPipeline('workflow'));
  const [bindings, changeBindings] = useState<Record<string, string>>(() => initial?.bindings ?? {});
  const [positions, setPositions] = useState<Positions>(() => initial?.positions ?? {});
  const [selected, select] = useState<string | null>(null);
  const [space, setSpace] = useState<'constructor' | 'knowledge'>('constructor');
  const [baseRevision, setBaseRevision] = useState<string | null>(() => initial?.baseRevision ?? null);
  const [saved, setSaved] = useState<{ revision: string; name: string } | null>(null);
  const [dirty, setDirty] = useState(!!initial);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState(initial ? 'Восстановлен черновик этой вкладки.' : '');
  const [jobId, setJobId] = useState<string | null>(null);
  const [pending, setPending] = useState<{ key: string; body: unknown } | null>(null);
  useEffect(() => {
    if (dirty) sessionStorage.setItem(draftKey, JSON.stringify({ pipeline, bindings, positions, baseRevision }));
  }, [draftKey, pipeline, bindings, positions, baseRevision, dirty]);
  const branch = branchQuery.data;
  useEffect(() => { if (branch && baseRevision === null) setBaseRevision(branch.revision); }, [branch, baseRevision]);
  const operations = useMemo(() => Object.values(catalogue.data?.public_operations ?? {}).map(value => value as Operation)
    .filter(op => !['external', 'edit'].includes(op.side_effect_class) && !['run_pipeline', 'run_training_pipeline'].includes(op.operation)
      && (op.interfaces.includes('http') || op.operation === 'inspect') && op.execution_kind !== 'trainer'), [catalogue.data]);
  const jobQuery = useQuery({ queryKey: ['job', project, jobId], enabled: !!jobId,
    queryFn: () => request<Job>(projectUrl(project) + '/jobs/' + jobId),
    refetchInterval: query => ['COMPLETE', 'FAILED', 'CANCELLED'].includes(query.state.data?.status ?? '') ? false : 800 });
  const result = useQuery({ queryKey: ['result', project, jobId], enabled: jobQuery.data?.status === 'COMPLETE',
    queryFn: () => request(projectUrl(project) + '/jobs/' + jobId + '/result') });
  const setPipeline = (value: Pipeline) => { changePipeline(value); setDirty(true); setSaved(null); };
  const setBindings = (value: Record<string, string>) => { changeBindings(value); setDirty(true); setSaved(null); };
  async function saveEntity(entity: Entity) {
    setBusy(true);
    try {
      const answer = await request<{ revision: string }>(base + '/configure', { base_revision: baseRevision, entity });
      setBaseRevision(answer.revision); await branchQuery.refetch();
    } finally { setBusy(false); }
  }
  async function saveGraph() {
    setBusy(true); setMessage('');
    try {
      const answer = await request<{ revision: string }>(base + '/configure', { base_revision: baseRevision, entity: pipeline });
      setBaseRevision(answer.revision); setSaved({ revision: answer.revision, name: pipeline.name }); setDirty(false);
      sessionStorage.removeItem(draftKey); await branchQuery.refetch(); setMessage('Граф сохранён в новой ревизии.');
    } catch (error) {
      const detail = error instanceof ApiError && error.body.draft_id ? ` Серверный черновик: ${error.body.draft_id}.` : '';
      setMessage(String(error) + detail);
    } finally { setBusy(false); }
  }
  async function submit() {
    if (!saved && !pending) return;
    const submission = pending ?? { key: crypto.randomUUID(), body: { revision: saved!.revision,
      operation: 'run_pipeline', object_name: saved!.name, attributes: { bindings } } };
    setPending(submission); setBusy(true); setMessage('');
    try {
      const answer = await request<{ job_id: string }>(base + '/jobs', submission.body, submission.key);
      setJobId(answer.job_id); setPending(null); setMessage('Задание принято в общую очередь.');
    } catch (error) {
      if (error instanceof ApiError && error.status < 500) setPending(null);
      setMessage(String(error));
    } finally { setBusy(false); }
  }
  function ready(event: DockviewReadyEvent) {
    const canvas = event.api.addPanel({ id: 'canvas', component: 'canvas', title: 'Схема вычислений' });
    event.api.addPanel({ id: 'palette', component: 'palette', title: 'Объекты и операции', position: { referencePanel: canvas, direction: 'left' }, initialWidth: 270 });
    event.api.addPanel({ id: 'inspector', component: 'inspector', title: 'Параметры', position: { referencePanel: canvas, direction: 'right' }, initialWidth: 330 });
    event.api.addPanel({ id: 'execution', component: 'execution', title: 'Выполнение', position: { referencePanel: canvas, direction: 'below' }, initialHeight: 200 });
  }
  if (branchQuery.error) return <section><p role="alert">{String(branchQuery.error)}</p><button onClick={onBack}>К проектам</button></section>;
  if (!branch || !catalogue.data) return <p role="status">Загрузка проекта и контрактов…{String(catalogue.error ?? '')}</p>;
  const editable = !branch.protected && branch.access.capabilities.includes('edit');
  const canRun = branch.access.capabilities.includes('run');
  const conflict = baseRevision !== null && baseRevision !== branch.revision;
  return <Context.Provider value={{ branch, pipeline, setPipeline, bindings, setBindings, positions, setPositions,
    selected, select, operations, editable, busy, saveEntity, job: jobQuery.data, result: result.data, jobId }}>
    <header className="work-header"><button onClick={onBack}>Проекты</button>
      <nav aria-label="Пространства проекта"><button aria-pressed={space === 'knowledge'} onClick={() => setSpace('knowledge')}>Знания</button>
        <button aria-pressed={space === 'constructor'} onClick={() => setSpace('constructor')}>Конструктор</button>
        <button disabled title="Рабочая область IDE пока не подключена">Код</button></nav><span>{branchName}</span>
      {space === 'constructor' && <>
      <label>Имя версии графа<input value={pipeline.name} disabled={!editable} onChange={event => setPipeline({ ...pipeline, name: event.target.value })} /></label>
      <button disabled={!editable || busy || !Object.keys(pipeline.steps).length} onClick={() => void saveGraph()}>Сохранить граф</button>
      <button disabled={!canRun || busy || (!saved && !pending)} onClick={() => void submit()}>{pending ? 'Повторить отправку' : 'Запустить'}</button>
      </>}
    </header>
    <div className="status-strip" aria-live="polite">{message || (dirty ? 'Есть несохранённые изменения' : space === 'knowledge' ? 'Знания проекта' : 'Редактор графа')}
      <span className="connection-status" data-testid="project-stream">{connected ? 'Изменения подключены' : 'Соединение с потоком изменений восстанавливается'}</span>
      {conflict && <strong> Ветка изменилась. Черновик сохранён; запись требует разрешения конфликта.</strong>}
      {branch.protected && <strong> Исходная ветвь защищена. Создайте свой вариант в списке проектов.</strong>}
    </div>
    {space === 'constructor' ? <div className="docking"><DockviewReact components={components} onReady={ready} theme={themeLight} /></div>
      : <Suspense fallback={<p role="status">Загрузка пространства «Знания»…</p>}><Knowledge project={project} branch={branch}
          graph={{ definition: pipeline, bindings, dirty, revision: baseRevision }}
          catalogue={catalogue.data} user={user} initialSubject={selected ? pipeline.steps[selected]?.operation : undefined}
          onAdd={identifier => {
            const op = operations.find(value => value.id === identifier);
            if (!op || !editable) { setMessage('Операция недоступна в этой ветви или сохраняемом графе.'); return; }
            let index = 1; while (pipeline.steps['step_' + index] || bindings['step_' + index]) index++;
            const id = 'step_' + index;
            const input = Object.keys(bindings)[0];
            setPipeline({ ...pipeline, steps: { ...pipeline.steps, [id]: { operation: op.operation,
              obj: input ? '@' + input : null, attributes: op.task ? { task: op.task } : {} } } });
            select(id); setSpace('constructor');
          }} /></Suspense>}
  </Context.Provider>;
}
