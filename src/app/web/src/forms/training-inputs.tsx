import {sessionRows} from './blocks/fields.ts';
import {useState} from 'react';
import {useInfiniteQuery} from '@tanstack/react-query';
import {branchUrl,request} from '../api.ts';
import {when, readableName} from '../presentation.ts';
import {references} from '../workflow/graph.ts';
import type {Pipeline} from '../workflow/graph.ts';
import type {Branch, Entity} from '../api.ts';
import {environmentError} from '../workflow/submission.ts';
import type {EnvironmentChoice, RunOptions} from '../workflow/submission.ts';

function ancestors(id:string,pipeline:Pipeline,bindings:Record<string,string>) {
  const known = new Set([...Object.keys(pipeline.steps),...Object.keys(bindings)]);
  const result = new Set<string>();
  const pending = [id];
  while (pending.length) {
    const key=pending.pop()!;
    if (result.has(key)) continue;
    result.add(key);
    if (pipeline.steps[key]) pending.push(...references(pipeline.steps[key],known));
  }
  return result;
}

type PublishedTraining = {job:string; revision:string; name:string; created_at:string; module:string|null;
  dataset_id:string|null; datasets:string[]; initial_contract:string|null; weights:{sha256:string;size_bytes:number}[]};

function PublishedWeights({branch,graph,step}:{branch:Branch;graph:string;step:string}) {
  const [open,setOpen]=useState(false);
  const {project_id,branch_id,revision}=branch;
  const query=useInfiniteQuery({queryKey:['history-runs',project_id,branch_id,revision,'weights',graph,step],
    enabled:open,initialPageParam:0,
    queryFn:({pageParam})=>request<{results:PublishedTraining[];next_offset:number|null}>(branchUrl(project_id,branch_id)
      +'/training-results?'+new URLSearchParams({revision,graph,step,offset:String(pageParam)})),
    getNextPageParam:page=>page.next_offset ?? undefined});
  const rows=query.data?.pages.flatMap(page=>page.results) ?? [];
  return <details onToggle={event=>setOpen(event.currentTarget.open)}><summary>Веса завершённых запусков</summary>
    {open && (query.isPending ? <p>Загрузка результатов…</p> : query.error ? <p role="alert">{String(query.error)}</p> : <>
      {!rows.length && <p>У этого шага пока нет опубликованных весов.</p>}
      {rows.map(row=><div key={row.job} data-training-job={row.job}><p><strong>{readableName(row.name,'Обучение')}</strong>, {when(row.created_at)}</p>
        {row.module && <p>Модуль {row.module}</p>}
        {row.dataset_id && <p>Обучающий набор <code>{readableName(row.dataset_id,'Сохранённый набор')}</code></p>}
        {!!row.datasets.length && <p>Файлы обучающих данных: {row.datasets.length}</p>}
        {row.initial_contract && <p>Использованы исходные веса</p>}
        {row.weights.map(weight=><p key={weight.sha256}>Файл весов, {weight.size_bytes} байт</p>)}</div>)}
      {query.hasNextPage && <button type="button" onClick={()=>void query.fetchNextPage()}>Ещё запуски</button>}
    </>)}
  </details>;
}

export default function TrainingInputs({resolvedModule,id,branch,pipeline,bindings,options,environment,engines,select,choose,editable,saved}:
  {resolvedModule?:string;id:string;branch:Branch;pipeline:Pipeline;bindings:Record<string,string>;options?:RunOptions;environment:EnvironmentChoice;
   engines?:Record<string,any>[];select:(id:string)=>void;choose:(name:string,field:string)=>void;editable:boolean;saved:boolean}) {
  const step = pipeline.steps[id];
  const attrs = {...step.attributes,...step};
  const parents=ancestors(id,pipeline,bindings);
  const items=branch.project.items ?? {};
  const data = [...parents].map(alias=>items[bindings[alias]]).filter((item): item is Entity =>
    !!item && ['DataProduct','DatasetManifest','TeacherPlans','GenerationConfig','TrainingInstances'].includes(item.type)
      && item.format_id!=='experiment-system-1.0');
  const weights = Object.values(items).filter(item=>item.type==='TrainingRun');
  const sources=[...parents].filter(key=>key!==id && pipeline.steps[key]?.operation==='train');
  const reason=options && environmentError(environment,options);
  const module=resolvedModule || (typeof attrs.module==='string' ? attrs.module : null);
  const field=step.operation==='train'?'initial_model': typeof attrs.model_entry==='string'?'model_entry':'training_run';
  const direct=attrs.training_run ?? attrs.model_entry;
  const publishedStep=step.operation==='train' ? id : step.operation==='propose' && typeof direct==='string'
    && direct.startsWith('@') && pipeline.steps[direct.slice(1)]?.operation==='train' ? direct.slice(1) : null;
  const displayWeights = step.operation==='propose' || step.operation==='train';
  const pool=environment ? options?.environments.find(row=>row.id===environment.id && row.revision===environment.revision)?.trainer_pool : options?.current.trainer_pool;
  const poolText=pool==='configured' ? 'Настроен совместимый пул обучения.' : pool==='no_match' ? 'Для этого окружения нет совместимого пула обучения.'
    : 'Исполнитель назначается очередью при запуске.';
  const runtime=options ? environment?.id ?? 'Текущее окружение' : 'Загрузка окружения';
  return <section className="training-inputs" aria-label="Входы обучения"><h3>Данные и веса</h3>
    <p>Очередь обучения: trainer. {runtime}{reason && ', '+reason}. {poolText}</p>
    {module && <p>Модуль {readableName(module,'обучения')} {engines === undefined ? 'проверяется'
      : engines.some(e=>e.kind==='training' && e.plugin_id===module) ? 'зарегистрирован' : 'отсутствует в каталоге текущего окружения'}.</p>}
    {data.length ? <ul>{data.map(item=><li key={item.name}>{readableName(item.name,'Данные')} ({item.type})
      {(item.type==='GenerationConfig'||item.format_id==='vlbi-heldout-sessions-1.0') &&
        <details><summary>{item.type==='GenerationConfig'?'Семейства генератора':'Проверочные сеансы'}</summary>
          <p>{item.type==='GenerationConfig'?'Каждое семейство хранит свои условия. Правка контрольного мира на доске их не меняет.':
            'Сеансы используют общую исходную модель и индивидуальные изменения. Веса обучаются на отдельном наборе траекторий.'}</p>
          <ul>{sessionRows(item).map((text,index)=><li key={index}>{text}</li>)}</ul></details>}
      {item.format_id==='vlbi-slot-trajectories-1.0' && <p>Обучающие траектории, набор {readableName((item.data as any)?.dataset_id ?? item.name,'Сохранённый набор')}.</p>}
    </li>)}</ul> : <p>Не выбран набор семейств или обучающих данных. Выберите источник шага ниже.</p>}
    {!!sources.length && <p>Веса готовят шаги {sources.map(key=><button type="button" key={key} onClick={()=>select(key)}>{readableName(key,'Обучение')}</button>)}</p>}
    {displayWeights && !sources.length && !weights.length && <p>{step.operation==='propose' ? 'Для предложения расписания нужен результат обучения. Добавьте шаг обучения или откройте ветвь с весами.' : 'Обучение начинается без сохранённых весов.'}</p>}
    {saved && publishedStep && <PublishedWeights key={publishedStep} branch={branch} graph={pipeline.name} step={publishedStep}/>}
    {!!weights.length && <details><summary>Сохранённые результаты обучения ({weights.length})</summary>
      {weights.map(item=><details key={item.name}><summary>{readableName(item.name,'Модель')}{[...parents].some(key=>bindings[key]===item.name)?' (вход шага)':''}</summary>
        {typeof (item.config as any)?.external_module==='string' && <p>Модуль {(item.config as any).external_module}</p>}
        {typeof (item.dataset_manifest as any)?.dataset_id==='string' && <p>Обучающий набор <code>{readableName((item.dataset_manifest as any).dataset_id,'Сохранённый набор')}</code></p>}
        {(Array.isArray(item.artifacts)?item.artifacts:[]).filter(ref=>ref.role==='external-training-data').map(ref=>
          <p key={ref.sha256}>Файл обучающих данных, {ref.size_bytes} байт</p>)}
        {(Array.isArray(item.artifacts)?item.artifacts:[]).filter(ref=>ref.role==='model-weights'||ref.role==='external-state:weights').map(ref=>
          <p key={ref.sha256}>Файл весов, {ref.size_bytes} байт</p>)}
        {displayWeights && <button type="button" disabled={!editable} onClick={()=>choose(item.name,field)}>Использовать эти веса</button>}
      </details>)}</details>}
  </section>;
}
