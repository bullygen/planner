import {useEffect, useRef, useState} from 'react';
import {useQuery} from '@tanstack/react-query';
import {branchUrl, request} from './api.ts';
import {inputFilename, distinctTitles, readableName} from './presentation.ts';
import type {WorldActions} from './world-tools.tsx';
import type {PhysicalChanges} from './world-source.tsx';

type Role = {owner:string; role:string; title:string; filename:string|null};
type Files = {roles:Role[]; filenames:string[]};

export default function WorldFiles({actions,owner}:{actions:WorldActions;owner?:string}) {
  const {world,context}=actions;
  const [open,setOpen]=useState(false),[selected,setSelected]=useState('');
  const [name,setName]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  const base=context && branchUrl(context.projectId,context.branchId)+'/world-preview';
  const revision=context?.revision;
  const current=useRef({world,revision,base});
  current.current={world,revision,base};
  useEffect(()=>{setName('');setError('');},[world,revision,selected]);
  const query=useQuery({queryKey:['world-files',base,revision,open?world:null],enabled:!!world && !!base && open && !actions.privatePreview && !!context?.readPaths.includes(''),
    queryFn:()=>request<Files>(base!,{revision,entity:world,file_selection:{}})});
  if(!world || !context || actions.privatePreview || !context.readPaths.includes(''))return null;
  const rows=(query.data?.roles??[]).filter(row=>!owner || row.owner===owner);
  const index=(row:Role)=>JSON.stringify([row.owner,row.role]);
  const row=rows.find(item=>index(item)===selected)??rows[0];
  const owners=new Set(rows.map(item=>item.owner));
  const options=distinctTitles((query.data?.filenames??[]).map(name=>({id:name,title:inputFilename(name)})), 'Данные');
  async function apply(){
    if(!row || !name || !revision || !base)return;
    setBusy(true);setError('');
    try{
      const data=await request<PhysicalChanges>(base,{revision,entity:world,
        file_selection:{owner:row.owner,role:row.role,name}});
      if(world!==current.current.world || revision!==current.current.revision || base!==current.current.base)return;
      await actions.applyPhysical(data,revision);
      setName('');
    }catch(cause){setError(String(cause));}
    finally{setBusy(false);}
  }
  return <details onToggle={ev=>setOpen(ev.currentTarget.open)}>
    <summary>Таблицы физической модели</summary>
    {open && query.isLoading && <p role="status">Загрузка таблиц…</p>}
    {query.error && <p role="alert">{String(query.error)}</p>}
    {query.data && !row && <p>Привязанных таблиц нет.</p>}
    {row && <fieldset disabled={!actions.editable || busy}><legend>Выбор таблицы</legend>
      <label>Назначение таблицы<select value={index(row)} onChange={ev=>setSelected(ev.target.value)}>
        {rows.map(item=><option key={index(item)} value={index(item)}>{readableName(item.title,'Таблица модели')}{owners.size>1?', '+readableName(item.owner,'Модель'):''}</option>)}
      </select></label>
      <p>Сейчас используется {row.filename ? inputFilename(row.filename) : 'исходная таблица модели'}.</p>
      <label>Зарегистрированный файл<select value={name} onChange={ev=>setName(ev.target.value)}>
        <option value="">Выберите файл проекта</option>
        {options.map(file=><option key={file.id} value={file.id}>{file.title}</option>)}
      </select></label>
      <button disabled={!name || name===row.filename} onClick={()=>void apply()}>Применить таблицу к миру</button>
    </fieldset>}
    {error && <p role="alert">{error}</p>}
  </details>;
}
