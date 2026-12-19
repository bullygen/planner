import {blockTitle} from '../forms/blocks/fields.ts';
import {useState} from 'react';
import {useQuery} from '@tanstack/react-query';
import {branchUrl, request, type Entity} from '../api.ts';
import {inputContract, type Description} from '../forms/input-contracts.ts';
import {technicalField,readableName} from '../presentation.ts';
import ExperimentFields from '../forms/experiment-fields.tsx';
import type {WorldActions} from './world-tools.tsx';

export type ProfileRef={collection:string;name:string}|{world_collections:string[]};
type Entry={kind:string;name:string;label:string;value:any;world?:string;goal_model?:string;uses_files?:boolean;operation?:string;task?:string|null};
type Props={world?:WorldActions;save?:(item:Entity,ref:ProfileRef)=>Promise<unknown>;
  operation?:{name:string;task?:unknown;apply:(data:Record<string,unknown>)=>void}};
const groups:Record<string,string>={input:'Модель или входные данные',settings:'Параметр мира',components:'Физический объект',
  model_bindings:'Связь с моделью',mounts:'Крепление',connections:'Радиолиния',observations:'Наблюдение',
  transfers:'Передача данных',state_conditions:'Условие состояния',constraints:'Ограничение',operation:'Настройки операции'};
const names:Record<string,string>={name:'Название',id:'Имя объекта',title:'Название на доске',system_id:'Название установки',
  epoch_utc:'Эпоха, UTC',horizon_s:'Длительность, с',duration_s:'Экспозиция, с',joint_science:'Совместная обработка',
  geometry_step_s:'Шаг геометрии, с',position_m:'Положение, м',quaternion_wxyz:'Кватернион крепления',
  receiver_id:'Приёмник',instrument_ids:'Приборы',carrier_id:'Носитель',instrument_id:'Прибор',target_id:'Цель',
  component_id:'Объект на доске',input_ref:'Имя физической модели',object_id:'Объект модели',seed:'Зерно генератора',
  blocks:'Принятые блоки расписания',decisions:'Решения планировщика',initial_schedule:'Исходное расписание',
  config:'Настройки',parameters:'Параметры',goals:'Цели',items:'Записи',data:'Данные',scenario:'Модель',kind:'Тип',
  bandwidth:'Полоса пропускания',learning_rate:'Скорость обучения',epochs:'Эпохи обучения',
  max_training_steps:'Предел шагов обучения',max_validation_steps:'Предел шагов проверки',profile:'Профиль',
  updates:'Число обновлений',family:'Семейство сеансов',desired_return:'Целевая награда',contrast_return:'Награда для сравнения'};
export const fieldTitle=(key:string)=>names[key]??key;
const hidden=new Set(['type','provenance','payload_refs','artifacts','data_schema','format_id','schema','isactive','parameter_registry_binding']);
const label=(key:string)=>Object.hasOwn(names,key)?names[key]:blockTitle(key);

export function FieldValue({field,value,onChange,disabled=false,path='',readOnlyFields,initialOpen=false}:
  {field:string;value:any;onChange:(v:any)=>void;disabled?:boolean;path?:string;readOnlyFields?:string[];initialOpen?:boolean}) {
  const [expanded,setExpanded]=useState(initialOpen);
  if(value?.type==='ArtifactRef')return <p>{field}, файл из библиотеки</p>;
  if(value!==null && typeof value==='object'){
    const rows=Object.entries(value).filter(([key])=>!technicalField(key) && !hidden.has(key));
    if(!rows.length)return null;
    return <details className="physical-values" open={expanded} onToggle={e=>setExpanded(e.currentTarget.open)}><summary>{field}</summary>{expanded && rows.map(([key,item])=>
      <FieldValue key={key} field={Array.isArray(value)?String(Number(key)+1):label(key)} value={item} path={path+'/'+key}
        disabled={disabled || readOnlyFields?.includes(key)} onChange={next=>{const copy=Array.isArray(value)?[...value]:{...value};copy[key]=next;onChange(copy);}}/>)}</details>;
  }
  if(value===null || typeof value==='string' && technicalField(value))return null;
  if(typeof value==='string'){
    // A trailing separator can be an unfinished name. Keep the editor mounted while typing.
    const stem=value.replace(/[\s:·_-]+$/, '');
    if(stem && readableName(stem,'Сохранено')!==stem.trim()) return <span>{field}, {readableName(value,'Сохранено')}</span>;
  }
  if(typeof value==='boolean')return <label>{field}<input type="checkbox" data-field={path} checked={value} disabled={disabled}
    onChange={e=>onChange(e.target.checked)}/></label>;
  return <label>{field}<input data-field={path} type={typeof value==='number'?'number':'text'} step={typeof value==='number'?'any':undefined}
    disabled={disabled} value={value} onChange={e=>onChange(typeof value==='number'?(Number.isFinite(e.target.valueAsNumber)?e.target.valueAsNumber:value):e.target.value)}/></label>;
}

const links:Record<string,string[]>={mounts:['instrument_id','carrier_id'],connections:['transmitter_id','receiver_id'],
  model_bindings:['component_id','input_ref','object_id'],observations:['target_id','instrument_ids'],transfers:['connection_id','observation_ids','instrument_ids']};

function LinkInputs({actions,row,draft,edit}:{actions:WorldActions;row:Entry;draft:any;edit:(v:any)=>void}){
  const {kind}=row;
  const scene=actions.world,context=actions.context;
  const model=kind==='model_bindings'?draft.input_ref:'';
  const descriptor=useQuery({queryKey:['authoring-model',context?.projectId,context?.revision,model],enabled:!!context&&!!model,
    queryFn:()=>request<Description>(branchUrl(context!.projectId,context!.branchId)+'/input-description?'+new URLSearchParams({revision:context!.revision,object_name:model})),staleTime:Infinity});
  if(!scene||!context)return null;
  const roles:Record<string,string[]>={instrument_id:['instrument','transmitter','receiver'],carrier_id:['carrier'],transmitter_id:['transmitter'],
    receiver_id:['receiver'],target_id:['target'],instrument_ids:['instrument']};
  return <>{(links[kind]??[]).filter(key=>Object.hasOwn(draft,key)).map(key=>{
    const options:{value:string;label:string}[]=key==='input_ref'?inputContract.projectInputs(context.project,context.catalogue):key==='object_id'?
      (descriptor.data?.objects??[]).map(item=>({value:item.id,label:item.title||item.id})):['connection_id','observation_ids'].includes(key)?
      (scene.data[key==='connection_id'?'connections':'observations']??[]).map((item:any)=>({value:item.id,label:item.title??item.id})):
      scene.data.components.filter(item=>!roles[key]||item.roles.some(role=>roles[key].includes(role))).map(item=>({value:item.id,label:item.title??item.id}));
    const multi=Array.isArray(draft[key]);
    if(multi){
      // A multiple select reports values in option order. Retain the observing program's order.
      const order=new Map<string,number>(row.value[key].map((id:string,index:number)=>[id,index]));
      options.sort((a,b)=>(order.get(a.value)??order.size)-(order.get(b.value)??order.size));
    }
    return <label key={key}>{label(key)}<select data-port={key} multiple={multi} value={draft[key]} onChange={event=>{
      const value=multi?Array.from(event.currentTarget.selectedOptions,opt=>opt.value):event.target.value;
      edit({...draft,[key]:value,...(key==='input_ref'?{object_id:''}:{})});}}>
      {!multi&&<option value="">Выберите на доске</option>}{options.map(o=><option key={o.value} value={o.value}>{readableName(o.label,'Объект')}</option>)}
    </select></label>;
  })}</>;
}

export default function AuthoringLibrary({world,save,operation}:Props){
  const [open,setOpen]=useState(false),[collection,setCollection]=useState(''),[group,setGroup]=useState('input');
  const [selected,select]=useState(''),[draft,edit]=useState<any>(),[busy,setBusy]=useState(false),[message,notify]=useState('');
  const catalogue=useQuery({queryKey:['authoring-catalogue'],enabled:open,staleTime:Infinity,queryFn:()=>request<{id:string;title:string}[]>('/api/v1/scenarios?components=true')});
  const entries=useQuery({queryKey:['authoring-library',collection],enabled:open&&!!collection,staleTime:Infinity,
    queryFn:()=>request<Entry[]>('/api/v1/authoring-library/'+collection)});
  const rows=(entries.data??[]).filter(row=> operation ? row.kind==='operation' && row.operation===operation.name && (row.task??null)===(operation.task??null) : row.kind!=='operation');
  const keys=[...new Set(rows.map(row=>row.kind))];
  const kind=operation?'operation':keys.includes(group)?group:keys[0];
  const choices=rows.filter(row=>row.kind===kind);
  const keyOf=(row:Entry)=>JSON.stringify([row.world??'',row.kind,row.name]);
  const row=choices.find(row=>keyOf(row)===selected);
  const disabled=busy||!row||(!operation && !world?.editable);
  const needsLink=row && (links[row.kind]??[]).some(key=>Object.hasOwn(draft,key) && !draft[key]?.length);
  const relation=!!row && (row.kind==='mounts' || row.kind==='connections');
  const identity=relation ? [...links[row.kind],...(row.kind==='connections'?['id']:[])] : [];
  const existing=relation && (world?.world?.data[row.kind]??[]).find((item:Record<string,unknown>)=>
    identity.every(field=>item[field]===draft[field]));
  const incomplete=!!existing && Object.keys(existing).every(field=>identity.includes(field));
  function reset(){select('');edit(undefined);notify('');}
  async function add(outline=false){
    if(!row)return;
    setBusy(true);notify('');
    try{
      if(operation)operation.apply(draft);
      else if(row.kind==='input' && save)await save(draft,{collection,name:row.name});
      else if(world?.world){
        const next=structuredClone(world.world);
        if(row.kind==='settings')next.data[row.name]=draft;
        else {
          const values=(next.data[row.kind]??[]) as Record<string,unknown>[];
          if(incomplete && !outline){
            const index=values.findIndex(item=>identity.every(field=>item[field]===draft[field]));
            next.data[row.kind]=values.map((item,at)=>at===index?structuredClone(draft):item);
          }else{
          if(values.some(value=>draft.id && draft.id===value.id || row.kind==='model_bindings' && draft.component_id===value.component_id && draft.input_ref===value.input_ref && draft.object_id===value.object_id ||
              row.kind==='mounts' && draft.instrument_id===value.instrument_id))throw Error('Эта запись уже есть. Выберите другое имя или измените запись на доске.');
          next.data[row.kind]=[...values,outline?Object.fromEntries(identity.map(field=>[field,draft[field]])):structuredClone(draft)];
          }
        }
        if(row.uses_files || row.goal_model){
          const previous=next.provenance as {library_collections?:string[];linked_goal_ids?:string[]} | undefined;
          next.provenance={...previous,library_collections:[...new Set([...(previous?.library_collections??[]),collection])],
            ...(row.goal_model?{linked_goal_ids:[...new Set([...(previous?.linked_goal_ids??[]),draft.id])]}:{})};
        }
        world.update(next);
      }else throw Error('Сначала создайте мир на доске.');
      notify(row.kind==='input'?'Вход сохранён в проекте.':operation?'Настройки применены к шагу.':incomplete?'Связь заполнена.':'Добавлено в черновик мира.');
    }catch(error){notify(String(error));}finally{setBusy(false);}
  }
  return <details className="authoring-library" onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>{operation?'Настройки из библиотеки':'Библиотека установок и измерений'}</summary>
    {open && <><label>Коллекция<select value={collection} onChange={e=>{setCollection(e.target.value);reset();}}>
      <option value="">Выберите установку</option>{catalogue.data?.map(item=><option key={item.id} value={item.id}>{item.title}</option>)}</select></label>
    {!!keys.length && !operation && <label>Что внести<select value={kind} onChange={e=>{setGroup(e.target.value);reset();}}>
      {keys.map(key=><option key={key} value={key}>{groups[key]}</option>)}</select></label>}
    {!!choices.length && <label>Запись библиотеки<select value={selected} onChange={e=>{const next=choices.find(v=>keyOf(v)===e.target.value);
      select(e.target.value);
      const values=structuredClone(next?.value);
      if(next?.goal_model){
        const model=world?.context?.project.items?.[next.goal_model] as {goals?:{items?:Record<string,{duration_s:number}>}}|undefined;
        const goal=model?.goals?.items?.[values.id];
        if(goal)values.duration_s=goal.duration_s;
      }
      if(next)for(const key of links[next.kind]??[])if(Object.hasOwn(values,key))values[key]=Array.isArray(values[key])?[]:'';
      edit(values);notify('');}}>
      <option value="">Выберите запись</option>{choices.map(v=><option key={keyOf(v)} value={keyOf(v)}>{v.world?readableName(v.world)+', ':''}{v.kind==='settings'?label(v.name):readableName(v.label)}</option>)}</select></label>}
    {row && <>{row.kind==='input' && draft.type==='ExperimentIntent' && <ExperimentFields data={draft} disabled={disabled} onChange={edit}/>}
      {world && links[row.kind] && <LinkInputs actions={world} row={row} draft={draft} edit={edit}/>}
      <FieldValue field={row.kind==='settings'?label(row.name):'Значения записи'}
        value={links[row.kind]?Object.fromEntries(Object.entries(draft).filter(([field])=>!links[row.kind].includes(field))):draft}
        disabled={disabled} onChange={next=>edit(links[row.kind]?{...draft,...next}:next)}/>
      {relation && !existing && <button disabled={disabled||!!needsLink} onClick={()=>void add(true)}>Разместить связь</button>}
      <button disabled={disabled||!!needsLink} onClick={()=>void add()}>{operation?'Применить к шагу':row.kind==='input'?'Сохранить вход в проекте':incomplete?'Заполнить связь':'Добавить в мир'}</button></>}
    {entries.error && <p role="alert">{String(entries.error)}</p>}{message && <p role="status">{message}</p>}</>}
  </details>;
}
