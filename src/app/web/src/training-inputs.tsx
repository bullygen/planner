import {references} from './graph.ts';
import type {Pipeline} from './graph.ts';
import type {Branch, Entity} from './api.ts';
import {environmentError} from './submission.ts';
import type {EnvironmentChoice, RunOptions} from './submission.ts';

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

export default function TrainingInputs({id,branch,pipeline,bindings,options,environment,engines,select,choose,editable}:
  {id:string;branch:Branch;pipeline:Pipeline;bindings:Record<string,string>;options?:RunOptions;environment:EnvironmentChoice;
   engines:Record<string,any>[];select:(id:string)=>void;choose:(name:string,field:string)=>void;editable:boolean}) {
  const step = pipeline.steps[id];
  const attrs = {...step.attributes,...step};
  const parents=ancestors(id,pipeline,bindings);
  const items=branch.project.items ?? {};
  const data = [...parents].map(alias=>items[bindings[alias]]).filter((item): item is Entity =>
    !!item && ['DataProduct','DatasetManifest','TeacherPlans','ScenarioGeneratorConfig','TrainingInstances'].includes(item.type)
      && item.format_id!=='experiment-system-1.0');
  const weights = Object.values(items).filter(item=>item.type==='TrainingRun');
  const sources=[...parents].filter(key=>key!==id && pipeline.steps[key]?.operation==='train');
  const reason=options && environmentError(environment,options);
  const module=typeof attrs.module==='string' ? attrs.module : null;
  const field=step.operation==='train'?'initial_model': typeof attrs.model_entry==='string'?'model_entry':'training_run';
  const displayWeights = step.operation==='propose' || step.operation==='train';
  const pool=environment ? options?.environments.find(row=>row.id===environment.id && row.revision===environment.revision)?.trainer_pool : options?.current.trainer_pool;
  const poolText=pool==='configured' ? 'Настроен совместимый пул обучения.' : pool==='no_match' ? 'Для этого окружения нет совместимого пула обучения.'
    : 'Исполнитель назначается очередью при запуске.';
  const runtime=options ? environment?.id ?? 'Текущее окружение' : 'Загрузка окружения';
  return <section className="training-inputs" aria-label="Входы обучения"><h3>Данные и веса</h3>
    <p>Очередь обучения: trainer. {runtime}{reason && ', '+reason}. {poolText}</p>
    {module && <p>Модуль {module}: {engines.some(e=>e.kind==='training' && e.plugin_id===module) ? 'зарегистрирован' : 'отсутствует в каталоге текущего окружения'}.</p>}
    {data.length ? <ul>{data.map(item=><li key={item.name}>{item.name} ({item.type})
      {item.type==='ScenarioGeneratorConfig' && <details><summary>Семейства генератора</summary><ul>{((item.config as any)?.generation?.families ?? []).map((family:any)=><li key={family.family_id}>{family.family_id}, сеансов: {family.instances}</li>)}</ul></details>}
      {item.format_id==='vlbi-slot-trajectories-1.0' && <p>Обучающие траектории, набор {String((item.data as any)?.dataset_id ?? item.name)}.</p>}
    </li>)}</ul> : <p>Не выбран набор семейств или обучающих данных. Выберите источник шага ниже.</p>}
    {!!sources.length && <p>Веса готовят шаги {sources.map(key=><button type="button" key={key} onClick={()=>select(key)}>{key}</button>)}</p>}
    {displayWeights && !sources.length && !weights.length && <p>{step.operation==='propose' ? 'Для предложения расписания нужен результат обучения. Добавьте шаг обучения или откройте ветвь с весами.' : 'Обучение начинается без сохранённых весов.'}</p>}
    {!!weights.length && <details><summary>Сохранённые результаты обучения ({weights.length})</summary>
      {weights.map(item=><details key={item.name}><summary>{item.name}{[...parents].some(key=>bindings[key]===item.name)?' (вход шага)':''}</summary>
        <p>Версия проекта <code>{branch.revision}</code></p>
        {typeof (item.config as any)?.external_module==='string' && <p>Модуль {(item.config as any).external_module}</p>}
        {typeof (item.dataset_manifest as any)?.dataset_id==='string' && <p>Обучающий набор <code>{(item.dataset_manifest as any).dataset_id}</code></p>}
        {(Array.isArray(item.artifacts)?item.artifacts:[]).filter(ref=>ref.role==='external-training-data').map(ref=>
          <p key={ref.sha256}>Обучающие данные <code>{ref.sha256}</code></p>)}
        {(Array.isArray(item.artifacts)?item.artifacts:[]).filter(ref=>ref.role==='model-weights'||ref.role==='external-state:weights').map(ref=>
          <p key={ref.sha256}>Веса <code>{ref.sha256}</code>, {ref.size_bytes} байт</p>)}
        {displayWeights && <button type="button" disabled={!editable} onClick={()=>choose(item.name,field)}>Использовать эту версию весов</button>}
      </details>)}</details>}
  </section>;
}
