import {useState} from 'react';
import {useQuery} from '@tanstack/react-query';
import {branchUrl, request} from './api.ts';
import {inputContract} from './input-contracts.ts';
import type {DomainContext} from './domain-fields.tsx';

type Passport = {configuration_id:string; revision:number; registry_id:string; fields:{
  label:string; unit:string; value:number|null; path:string[]; source:string; reason:string|null}[]};

export function PassportFields({context,data,onChange,disabled}:{context:DomainContext;data:Record<string,any>;
  onChange:(value:Record<string,unknown>)=>void;disabled:boolean}) {
  const [name,setName] = useState('');
  const choices = Object.values(context.project.items ?? {}).filter(item=>item.format_id==='parameter-registry-1.0');
  const current = choices.some(item=>item.name===name) ? name : '';
  const query = useQuery({queryKey:['passport-fields',context.projectId,context.branchId,context.revision,current],enabled:!!current,
    queryFn:()=>request<Passport>(branchUrl(context.projectId,context.branchId)+'/passport-fields?'+new URLSearchParams({object_name:current,revision:context.revision})),
    staleTime:Infinity});
  if (!choices.length) return null;
  const passport = query.data;
  const attached = data.scenario?.config?.parameter_registry;
  function apply() {
    if (!passport || attached || disabled) return;
    let next = data;
    for (const field of passport.fields) {
      if (field.value!==null) next=inputContract.replace(next,['scenario','config',...field.path],field.value);
    }
    onChange({...next,provenance:{...next.provenance,parameter_source:{object_name:current,project_revision:context.revision,
      registry_id:passport.registry_id,configuration_id:passport.configuration_id,revision:passport.revision}}});
  }
  return <section><label>Паспорт параметров аппарата<select value={current} disabled={disabled} onChange={event=>setName(event.target.value)}>
    <option value="">Выберите паспорт проекта</option>{choices.map(item=><option key={item.name}>{item.name}</option>)}</select></label>
    {query.isLoading && <p>Чтение паспорта…</p>}{query.error && <p role="alert">{String(query.error)}</p>}
    {passport && <><p>{passport.configuration_id}, версия {passport.revision}</p>
      <ul>{passport.fields.map(f=><li key={f.path.join('.')}>{f.label}: {f.value===null ? f.reason || 'Значение неизвестно' : f.value+' '+f.unit} ({f.source})</li>)}</ul>
      {attached ? <p>У входа уже закреплён паспорт {attached.registry_id}, версия {attached.revision}.</p>
        : <button type="button" disabled={disabled || !passport.fields.some(f=>f.value!==null)} onClick={apply}>Перенести значения в черновик</button>}</>}
  </section>;
}
