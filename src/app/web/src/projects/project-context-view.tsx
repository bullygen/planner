import {readableName, shownJson, technicalField} from '../presentation.ts';
import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { branchUrl, projectUrl, request } from '../api.ts';
import type { Branch } from '../api.ts';
import { engineLevels, fieldMeaning, projectBlocks, projectObjects, selectedEngines } from './project-context.ts';
import type { ContextCatalogue, ObjectRecord } from './project-context.ts';
import type { ReferenceTarget } from '../knowledge/reference.tsx';
import type { Pipeline } from '../workflow/graph.ts';

function Field({ record, path, value, catalogue, onGuide }: { record: ObjectRecord; path: string[]; value: unknown;
  catalogue: ContextCatalogue; onGuide: (target: ReferenceTarget) => void }) {
  const [open, setOpen] = useState(false);
  const meaning = fieldMeaning(record, path, catalogue);
  const composite = value !== null && typeof value === 'object';
  const entries = composite ? Object.entries(value as Record<string, unknown>) : [];
  if (technicalField(path.at(-1) ?? '')) return null;
  return <div className="context-field" data-path={path.join('/')}>
    <div><code>{readableName(path.at(-1),'Поле')}</code>{meaning.units.length > 0 && <small>Единицы: {meaning.units.join(', ')}</small>}</div>
    <div>{meaning.description ? <p className="field-description">{meaning.description}</p> : <small>Описание этого поля не предоставлено.</small>}
      {composite ? <details open={open} onToggle={event => setOpen(event.currentTarget.open)}>
        <summary>{Array.isArray(value) ? 'Список' : 'Объект'}, {entries.length} элементов</summary>
        {open && entries.slice(0, 100).map(([key, child]) => <Field key={key} record={record} path={[...path, key]}
          value={child} catalogue={catalogue} onGuide={onGuide} />)}
        {open && entries.length > 100 && <p>Показаны первые 100 элементов. Полное значение доступно в снимке проекта.</p>}
      </details> : <pre>{value === null ? 'Не задано (null)' : typeof value === 'string' ? readableName(value,'Сохранено') : JSON.stringify(value)}</pre>}
      {meaning.guides.map(guide => <button className="text-button" key={guide} onClick={() => onGuide({ id: 'docs/planner/' + guide })}>Объяснение в руководстве</button>)}
    </div>
  </div>;
}

export type WorkingGraph = { definition: Pipeline; bindings: Record<string, string>; dirty: boolean; revision: string | null };

export default function ProjectContextView({ project, branch, graph, onGuide }: {
  project: string; branch: Branch; graph: WorkingGraph; onGuide: (target: ReferenceTarget) => void;
}) {
  const runtime = useQuery({ queryKey: ['runtime-catalogue', project],
    queryFn: () => request<{ catalogue: ContextCatalogue }>(projectUrl(project) + '/runtime-catalogue') });
  const [selected, setSelected] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [runId, setRunId] = useState('');
  const catalogue = runtime.data?.catalogue;
  const context = useMemo(() => catalogue ? projectObjects(branch, catalogue) : { objects: [], truncated: false }, [branch, catalogue]);
  const blocks = useMemo(() => catalogue ? projectBlocks(context.objects, catalogue) : [], [context.objects, catalogue]);
  const engines = useMemo(() => catalogue ? selectedEngines(context.objects, catalogue) : [], [context.objects, catalogue]);
  const activeBlocks = useMemo(() => catalogue ? projectBlocks([{ path: '$working-graph', name: graph.definition.name,
    type: 'PipelineDefinition', value: graph.definition, ancestors: [] }], catalogue) : [], [graph.definition, catalogue]);
  const object = context.objects.find(value => value.path === selected) ?? context.objects[0];
  const fullRead = branch.access.read_paths.includes('');
  const runs = useQuery({ queryKey: ['project-runs', project, branch.branch_id], enabled: fullRead,
    queryFn: () => request<{ runs: { id: string; operation: string; object_name: string; status: string; revision: string }[] }>(branchUrl(project, branch.branch_id) + '/runs') });
  const run = useQuery({ queryKey: ['project-run-context', project, runId], enabled: !!runId && fullRead,
    queryFn: () => request<{ job: Record<string, any>; manifest: Record<string, any> | null; engine_usage: string;
      outputs?: { name: string; fingerprint: string }[]; result?: Record<string, any>; registry?: Record<string, any>[];
      input_project?: Branch['project']; measurement_reference?: unknown }>(projectUrl(project) + '/jobs/' + runId + '/context') });
  if (runtime.error) return <section className="knowledge-article"><p role="alert">{String(runtime.error)}</p></section>;
  if (!catalogue) return <section className="knowledge-article"><p role="status">Загрузка структуры проекта…</p></section>;
  return <section className="knowledge-article project-context" aria-label="Контекст текущего проекта" data-revision={branch.revision}>
    <h1>Текущий проект</h1><p>Ветвь: <strong>{readableName(branch.branch_id,'Рабочая ветвь')}</strong></p>
    <p>Объекты и значения взяты из принятого снимка с учётом ваших прав. Несохранённый граф остаётся отдельным черновиком.</p>
    <h2>Объекты конфигурации</h2>
    <label>Найти объект<input value={search} onChange={event => setSearch(event.target.value)} /></label>
    <div className="context-object-list">{context.objects.filter(row => (row.name + row.type + row.path).toLowerCase().includes(search.toLowerCase())).map(row =>
      <button key={row.path} aria-pressed={row.path === object?.path} onClick={() => setSelected(row.path)}>
        {readableName(row.name)}<small>{row.type ?? 'Тип не открыт правами'}</small></button>)}</div>
    {context.truncated && <p>Индекс ограничен первыми 1000 объектами; данные не удалены.</p>}
    {object && <section data-testid="object-inspector"><h3>{readableName(object.name,'Объект')}: {object.type ?? 'частичная проекция'}</h3>
      <p>{object.type && catalogue.types[object.type]?.description}</p>
      {Object.entries(object.value).map(([key, value]) => <Field key={object.path + '/' + key} record={object} path={[key]}
        value={value} catalogue={catalogue} onGuide={onGuide} />)}</section>}
    <h2>Блоки вычислений L1–L5</h2>
    {activeBlocks.length > 0 && <section><h3>{graph.dirty ? 'Черновик вычислений' : 'Вычисления на доске'}</h3>
      <table data-testid="working-blocks"><thead><tr><th>Узел / уровень</th><th>Вход</th><th>Выбор из профиля входа</th></tr></thead>
        <tbody>{activeBlocks.map(block => {
          const alias = typeof block.step.obj === 'string' && block.step.obj.startsWith('@') ? block.step.obj.slice(1) : null;
          const input = alias ? graph.bindings[alias] : null;
          const prefix = input ? '/items/' + input.replace(/~/g, '~0').replace(/\//g, '~1') + '/' : null;
          const selected = prefix ? engines.filter(engine => engine.path.startsWith(prefix) && (block.level === engine.level || !/^L[1-5]$/.test(block.level))) : [];
          const module = block.step.module ?? block.step.attributes?.module;
          const override = block.step.operation === 'train' && typeof module === 'string' && !module.startsWith('@') ? module : null;
          return <tr key={block.id}><td>{readableName(block.id,'Шаг')}, {block.level}<small>{block.step.operation}</small></td>
            <td>{readableName(input ?? block.step.obj,'контекст MSB')}</td><td>{override ? 'training: ' + override + ' (параметр шага)' : selected.length ? selected.map(engine => engine.kind + ': ' + engine.id).join(', ')
              : 'Нет однозначной привязки профиля; результат шага требует данных запуска'}</td></tr>;
        })}</tbody></table><p className="subtle">Привязки взяты из рабочего графа. Они не являются поимённой трассой вызовов.</p></section>}
    {blocks.length ? <table data-testid="project-blocks"><thead><tr><th>Шаг</th><th>Уровень</th><th>Операция и вход</th><th>Поставщик контракта</th></tr></thead>
      <tbody>{blocks.map(block => <tr key={block.id}><td>{readableName(block.id,'Шаг')}</td><td>{block.level}</td>
        <td>{block.step.operation}<small>{readableName(block.step.obj, 'проект / контекст MSB')}</small></td>
        <td>{block.descriptor?.contract.provider_id ?? 'Контракт отсутствует в выбранном runtime'}</td></tr>)}</tbody></table>
      : <p>В принятой конфигурации нет PipelineDefinition с шагами. Профиль движков сам по себе не создаёт блоки.</p>}
    <h2>Движки, выбранные в конфигурации</h2>
    {engines.length ? <table data-testid="selected-engines"><thead><tr><th>Уровень</th><th>Профиль</th><th>Движок</th><th>Состояние</th></tr></thead>
      <tbody>{engines.map(engine => <tr key={engine.path + engine.kind}><td>{engine.level}, {engine.kind}</td><td>{engine.profile}<small>{readableName(engine.path,'Профиль')}</small></td>
        <td>{engine.id}</td><td>{engine.specification ? 'Зарегистрирован в текущем runtime' : 'Нет в текущем runtime'}
          {engine.specification?.capabilities.workflow_placeholder === true && <small>Номинальная проверка; не научная модель</small>}
          {engine.scope === 'pipeline-metadata' && <small>Поле профиля графа; фактический выбор задают входы его операций</small>}</td></tr>)}</tbody></table>
      : <p>В доступной части конфигурации нет явно выбранных EngineProfile.</p>}
    <h2>Сохранённые запуски этой ветви</h2>
    {!fullRead ? <p>Результаты запусков требуют чтения всех их входов; частичный доступ к конфигурации не открывает эти данные.</p> : <>
      {runs.error && <p role="alert">{String(runs.error)}</p>}
      <label htmlFor="context-run">Запуск</label><select id="context-run" value={runId} onChange={event => setRunId(event.target.value)}>
        <option value="">Выберите запуск</option>{runs.data?.runs.map(item => <option key={item.id} value={item.id}>{readableName(item.object_name)}, {item.operation}, {item.status}</option>)}</select>
      {run.error && <p role="alert">{String(run.error)}</p>}
      {run.data && <section><p>Состояние: {run.data.job.status}</p>
        <p>Поимённый журнал вызовов движков в этом формате не записан. Наличие движка в окружении не подтверждает его вызов.</p>
        {run.data.outputs?.length ? <><h3>Опубликованные объекты</h3><ul>{run.data.outputs.map(item => <li key={item.name}>{readableName(item.name)}</li>)}</ul></> : null}
        {run.data.result && <details><summary>Значения основного результата</summary><pre>{shownJson(run.data.result)}</pre></details>}
        {run.data.registry && <details><summary>Зафиксированный состав окружения запуска</summary><ul>{run.data.registry.map(item =>
          <li key={item.kind + item.plugin_id}>{engineLevels[item.kind] ?? '—'}, {item.kind}/{item.plugin_id}</li>)}</ul></details>}
        {run.data.input_project && <details><summary>Профили из закреплённых входов запуска</summary><ul>{selectedEngines(projectObjects({ ...branch,
          active_workflow: typeof run.data.job.object_name === 'string' ? run.data.job.object_name : null,
          project: run.data.input_project }, catalogue).objects, catalogue).map(engine => <li key={engine.path + engine.kind}>
            {engine.level}, {readableName(engine.path)}, {engine.kind}: {engine.id}</li>)}</ul></details>}
        {!!run.data.measurement_reference && <details><summary>Ссылка на измерения evaluate</summary><pre>{shownJson(run.data.measurement_reference)}</pre>
          <p>Счётчики этапов относятся к записанному scope evaluate; они не являются поимённым журналом всех движков.</p></details>}
      </section>}
    </>}
  </section>;
}
