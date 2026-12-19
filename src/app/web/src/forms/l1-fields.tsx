import ContractForm from "./contract-forms.tsx";
import type {DomainContext} from "./domain-fields.tsx";
import {useState} from 'react';
import {FieldValue} from '../world/authoring-library.tsx';
import {searchOf,type Search} from './population.ts';
import type {Pipeline} from '../workflow/graph.ts';
import {engineOptions} from './module-model.js';

export const searchId=':aps-l1';

function variableOptions(graph:Pipeline){
  const found=new Map<string,number>();
  function visit(path:string,value:unknown){
    if(typeof value==='number')found.set(path,value);
    if(value && typeof value==='object')for(const [part,item] of Object.entries(value))visit(path+'/'+part,item);
  }
  for(const [id,step] of Object.entries(graph.steps)){
    for(const [key,value] of Object.entries({...step,...step.attributes}))
      if(!['attributes','after','obj','operation','task','compute_budget'].includes(key))visit(id+'/'+key,value);
  }
  return found;
}

export function SearchFields({graph,disabled,save}:{graph:Pipeline;disabled:boolean;save:(graph:Pipeline)=>void}){
  const prior=searchOf(graph);
  const fields=variableOptions(graph);
  const [first,seed]=Array.from(fields)[0]??['',0];
  const check=Object.keys(graph.steps).find(id=>graph.steps[id].operation==='check');
  const [draft,set]=useState<Search>(()=>prior??{
    variables:{x:first},metrics:{duration:check?check+'/actions/0/duration_s':''},
    initial:[{x:seed}],generations:1,execution_kind:Object.values(graph.steps).some(s=>s.operation==='train')?'trainer':'worker',
    algorithm:'def next_population(rows):\n    # Верните список новых значений или завершите поиск.\n    return []'});
  function update(values:Partial<Search>){set({...draft,...values});}
  function paths(key:'variables'|'metrics'){
    const entries=Object.entries(draft[key]);
    function change(index:number,name:string,path:string){
      if(entries.some(([existing],i)=>i!==index&&existing===name))return;
      const previous=entries[index]?.[0];
      entries[index]=[name,path];
      const edited:Partial<Search>={[key]:Object.fromEntries(entries)};
      if(key==='variables')edited.initial=draft.initial.map(point=>{
        const copy={...point};
        if(previous!==undefined)delete copy[previous];
        return {...copy,[name]:previous===undefined?(fields.get(path)??0):point[previous]};
      });
      update(edited);
    }
    function remove(name:string){
      const without=<T,>(record:Record<string,T>)=>Object.fromEntries(Object.entries(record).filter(([id])=>id!==name));
      update({[key]:without(draft[key]),...(key==='variables'?{initial:draft.initial.map(without)}:{})});
    }
    const prefix=key==='variables'?'x':'m';
    let index=1;
    while(Object.hasOwn(draft[key],prefix+index))index++;
    return <fieldset><legend>{key==='variables'?'Переменные решения':'Метрики для алгоритма'}</legend>
      {entries.map(([name,path],i)=><div key={i}>
        <label>Имя в Python<input value={name} onChange={e=>change(i,e.target.value,path)}/></label>
        {key==='variables'?<label>Параметр шага<select value={path} onChange={e=>change(i,name,e.target.value)}>
          {!fields.has(path)&&<option value={path}>{path||'Выберите параметр'}</option>}
          {[...fields].map(([value,current])=><option key={value} value={value}>{value} · {current}</option>)}
        </select></label>:<label>Шаг и путь к числу<input value={path} placeholder="estimate/metrics/sigma_ut1_s"
          onChange={e=>change(i,name,e.target.value)}/></label>}
        {entries.length>1&&<button onClick={()=>remove(name)}>Убрать {name}</button>}
      </div>)}
      <button onClick={()=>change(entries.length,prefix+index,key==='variables'?([...fields.keys()].find(path=>
        !Object.values(draft.variables).includes(path))??''):'')}>{key==='variables'?'Добавить переменную':'Добавить метрику'}</button>
    </fieldset>;
  }
  return <section className="panel-content"><h2>Внешний поиск L1</h2>
    <p>Один вариант запускает весь граф. Выбор следующего поколения выполняет Python в браузере.</p>
    <fieldset disabled={disabled}>
      <label>Очередь<select value={draft.execution_kind??'worker'} onChange={e=>update({execution_kind:e.target.value as Search['execution_kind']})}>
        <option value="worker">Вычисления</option><option value="trainer">Обучение</option></select></label>
      <label>Максимум поколений<input type="number" min={1} value={draft.generations??1}
        onChange={e=>update({generations:e.target.valueAsNumber||1})}/></label>
      {paths('variables')}{paths('metrics')}
      <fieldset><legend>Начальная популяция</legend>
        {draft.initial.map((point,index)=><div key={index}>
          {Object.entries(point).map(([name,value],i)=><label key={i}>Вариант {index+1} · {name}
            <input type="number" step="any" value={value} onChange={e=>{const initial=[...draft.initial];
              initial[index]={...point,[name]:e.target.valueAsNumber||0};update({initial});}}/></label>)}
          {draft.initial.length>1&&<button onClick={()=>update({initial:draft.initial.filter((_,i)=>index!==i)})}>Убрать вариант</button>}
        </div>)}
        <button onClick={()=>update({initial:[...draft.initial,{...draft.initial.at(-1)}]})}>Добавить вариант</button>
      </fieldset>
      <label>Алгоритм Python<textarea rows={9} value={draft.algorithm}
        onChange={e=>update({algorithm:e.target.value})}/></label>
      <button disabled={!fields.size} onClick={()=>save({...graph,provenance:{...graph.provenance as object,
        l1_search:{...draft,algorithm:draft.algorithm.trim()}}})}>Применить поиск L1</button>
      {!fields.size&&<p>Сначала задайте численный параметр в одном из шагов графа.</p>}
    </fieldset>
    <p>После сохранения откройте variants.py в IDE и нажмите «Запустить поиск L1».</p>
  </section>;
}

export function BuiltinFields({values,world,engines,save}:{values:Record<string,unknown>;world:any;
  engines:Record<string,any>[];save:(patch:Record<string,unknown>)=>void}){
  const config={...world?.data?.optimization,...values};
  const installed=engines.filter(engine=>engine.kind==='outer' && engine.scenarios?.includes('system-design'));
  const current=config.engine??'nsga';
  const modes=installed.find(item=>item.plugin_id===current)?.capabilities?.optimizer_modes;
  const mode=config.mode??'pareto';
  const specifications=modes?.[mode]?.properties??{};
  const parameters=config.parameters??{};
  const keys=new Set([...Object.keys(parameters),...Object.keys(specifications)]);
  const variables:Array<Record<string,any>>=Array.isArray(config.variables)?config.variables:[];
  function change(index:number,patch:Record<string,unknown>){
    save({variables:variables.map((entry,i)=>i===index?{...entry,...patch}:entry)});
  }
  return <fieldset className="block-settings"><legend>Поиск L1 по параметрам мира</legend>
    <label>Алгоритм из библиотеки<select value={current} onChange={e=>{
      const engine=e.target.value;
      const available=installed.find(item=>item.plugin_id===engine)?.capabilities?.optimizer_modes??{};
      save({engine,parameters:{},mode:mode in available?mode:'pareto' in available?'pareto':'extrema'});
    }}>
      {!modes&&<option value={current}>{current}</option>}
      {engineOptions(installed).map(({value,label})=><option key={value} value={value}>{label}</option>)}
    </select></label>
    <label>Режим<select value={mode} onChange={e=>save({mode:e.target.value})}>
      <option value="pareto" disabled={!!modes&&!modes.pareto}>Фронт Парето</option>
      <option value="extrema" disabled={!!modes&&!modes.extrema}>Экстремумы</option>
    </select></label>
    <FieldValue field="Попытки исправления" value={config.repair_limit??3} onChange={repair_limit=>save({repair_limit})}/>
    {[...keys].map(key=>{
      const spec=specifications[key]??{};
      const title=key==='population'?'Размер популяции':key==='generations'?'Число поколений':spec.title??key;
      const value=parameters[key]??spec.default;
      function update(next:unknown){save({parameters:{...parameters,[key]:next}});}
      if(typeof value==='number'||['integer','number'].includes(spec.type))return <label key={key}>{title}
        <input type="number" step={spec.type==='integer'?1:'any'} min={spec.minimum} max={spec.maximum} value={value??''}
          onChange={e=>{if(Number.isFinite(e.target.valueAsNumber))update(e.target.valueAsNumber);}}/></label>;
      return <FieldValue key={key} field={title} value={value??''} onChange={update}/>;
    })}
    {variables.map((item,i)=><fieldset key={i}><legend>Переменная {i+1}</legend>
      <label>Имя в результатах<input value={item.name??''} onChange={e=>change(i,{name:e.target.value})}/></label>
      {item.kind==='participant'?<FieldValue field="Прибор" value={item.component_id} onChange={component_id=>change(i,{component_id})}/>:
        <>
          {['Нижняя граница','Верхняя граница'].map((title,index)=><label key={title}>{title}
            <input type="number" step="any" value={item.bounds?.[index]??''} onChange={e=>{
              const bounds=[...(item.bounds??[])];
              if(Number.isFinite(e.target.valueAsNumber)){bounds[index]=e.target.valueAsNumber;change(i,{bounds});}
            }}/></label>)}
          <label>Шаг поиска<input type="number" step="any" value={item.step??''}
            onChange={e=>change(i,{step:e.target.value===''?undefined:e.target.valueAsNumber})}/></label>
          <FieldValue field="Связанные поля" value={item.targets??[]} onChange={targets=>change(i,{targets})}/>
        </>}
      <button onClick={()=>save({variables:variables.filter((_,index)=>index!==i)})}>Убрать переменную</button>
    </fieldset>)}
    {Array.isArray(world?.data?.observations)&&<ExposureVariable observations={world.data.observations}
      add={spec=>save({variables:[...variables,spec]})}/>}
    <details><summary>Вызов в Python</summary><code>planner.run_task · optimize_experiment_system · {current}</code></details>
  </fieldset>;
}

function ExposureVariable({observations,add}:{observations:{id:string;duration_s:number}[];add:(spec:object)=>void}){
  const [index,choose]=useState(''),[low,lower]=useState(''),[high,upper]=useState('');
  return <details>
    <summary>Добавить переменную экспозиции</summary>
    <label>Наблюдение<select value={index} onChange={event=>choose(event.target.value)}>
      <option value="">Выберите наблюдение</option>
      {observations.map((observation,i)=>typeof observation.duration_s==='number'&&
        <option key={i} value={i}>{observation.id} · {observation.duration_s} с</option>)}
    </select></label>
    <label>От, с<input type="number" step="any" value={low} onChange={event=>lower(event.target.value)}/></label>
    <label>До, с<input type="number" step="any" value={high} onChange={event=>upper(event.target.value)}/></label>
    <button disabled={!index||!(Number(low)>0&&Number(high)>Number(low))} onClick={()=>{
      add({name:'duration_'+(Number(index)+1),bounds:[Number(low),Number(high)],
        targets:[{path:['observations',Number(index),'duration_s']}]});
      choose('');lower('');upper('');
    }}>Добавить диапазон</button>
  </details>;
}

// planner.optimize takes its engine from ExperimentIntent.profile.outer.
// Its decision variables describe goals, unlike system-design's component paths.
export function IntentOptimizer({model,engine,values,context,save,disabled}:{
  model:Record<string,any>; engine:Record<string,any>; values:Record<string,any>; context:DomainContext;
  save:(patch:Record<string,unknown>)=>void; disabled:boolean;
}){
  const [goal,choose]=useState(''),[low,lower]=useState(''),[high,upper]=useState('');
  const mode=values.mode??'pareto';
  const modes=Object.keys(engine.capabilities?.optimizer_modes??{});
  const titles:Record<string,string>={pareto:'Фронт Парето',extrema:'Экстремумы',sensitivity:'Чувствительность'};
  const id='engine:outer:'+engine.plugin_id+':'+mode;
  const form=context.forms[id];
  const variables=Array.isArray(values.variables)?values.variables:[];
  const goals=Object.keys(model.goals?.items??{});
  return <fieldset className="block-settings"><legend>Оптимизация L1</legend>
    <p>Алгоритм входа «{model.name}» · {engine.plugin_id}. Его можно изменить в вычислительных модулях входа.</p>
    <label>Режим<select value={mode} onChange={e=>save({mode:e.target.value,parameters:undefined,
      ...(e.target.value==='sensitivity'?{variables:undefined}:{configurations:undefined})})}>
      {!modes.includes(mode)&&<option disabled value={mode}>{mode}, недоступно</option>}
      {modes.map(key=><option key={key} value={key}>{titles[key]??key}</option>)}
    </select></label>
    {form&&<ContractForm key={id} id={id} tagName="div" descriptor={form} context={context}
      data={values.parameters??{}} disabled={disabled} onChange={parameters=>save({parameters})}/>}
    {mode!=='sensitivity' && <>
      {variables.map((item:any,index:number)=><div key={index}>
        <FieldValue field={'Переменная '+(index+1)} value={item} initialOpen
          onChange={next=>save({variables:variables.map((row:any,i:number)=>i===index?next:row)})}/>
        <button onClick={()=>save({variables:variables.filter((_:any,i:number)=>i!==index)})}>Убрать переменную</button>
      </div>)}
      <label>Цель для изменения экспозиции<select value={goal} onChange={e=>choose(e.target.value)}>
        <option value="">Выберите цель</option>{goals.map(name=><option key={name}>{name}</option>)}
      </select></label>
      <label>От, с<input type="number" step="any" value={low} onChange={e=>lower(e.target.value)}/></label>
      <label>До, с<input type="number" step="any" value={high} onChange={e=>upper(e.target.value)}/></label>
      <button disabled={!goal||!(Number(low)>0 && Number(high)>Number(low))} onClick={()=>{
        save({variables:[...variables,{kind:'duration',goal_id:goal,bounds:[Number(low),Number(high)]}]});
        choose('');lower('');upper('');
      }}>Добавить диапазон экспозиции</button>
    </>}
    {mode==='sensitivity' && <FieldValue field="Конфигурации" value={values.configurations??[]}
      onChange={configurations=>save({configurations})}/>}
  </fieldset>;
}
