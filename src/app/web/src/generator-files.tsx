import {useState} from 'react';
import {useInfiniteQuery} from '@tanstack/react-query';
import {request} from './api.ts';
import {readableName} from './presentation.ts';

type FileRef={sha256:string;size_bytes:number;role?:string};
type FileChoice={filename:string;reference:FileRef};

export default function GeneratorFiles({base,encoded,saved,disabled,change}:
  {base:string;encoded:string;saved:Record<string,unknown>;disabled:boolean;change:(text:string)=>void}) {
  const [name,setName]=useState(''),[selected,setSelected]=useState('');
  const files=useInfiniteQuery({queryKey:['generator-files',base],initialPageParam:'',
    queryFn:({pageParam})=>request<{inputs:FileChoice[];next_after:string|null}>(base+'/inputs?after='+encodeURIComponent(pageParam)),
    getNextPageParam:page=>page.next_after});
  let inputs:Record<string,FileRef>;
  try {
    inputs=JSON.parse(encoded);
    if(!inputs || Array.isArray(inputs) || typeof inputs!=='object')throw Error();
  } catch {
    return <button disabled={disabled} onClick={()=>change(JSON.stringify(saved))}>Восстановить входные файлы программы</button>;
  }
  const choices=files.data?.pages.flatMap(page=>page.inputs) ?? [];
  const file=choices.find(choice=>choice.reference.sha256===selected);
  return <fieldset disabled={disabled}><legend>Входные файлы</legend>
    {Object.entries(inputs).map(([key,ref])=><p key={key}>{readableName(key,'Вход')}, {
      readableName(choices.find(row=>row.reference.sha256===ref?.sha256)?.filename,'Файл проекта')}
      <button type="button" onClick={()=>{const next={...inputs};delete next[key];change(JSON.stringify(next));}}>Убрать файл</button></p>)}
    <label>Имя входа программы<input value={name} onChange={event=>setName(event.target.value)}/></label>
    <label>Файл проекта<select value={selected} onChange={event=>setSelected(event.target.value)}>
      <option value="">Выберите файл</option>{choices.map(row=><option key={row.reference.sha256} value={row.reference.sha256}>
        {readableName(row.filename,'Файл')}, {row.reference.size_bytes} байт</option>)}</select></label>
    {files.error && <p role="alert">{String(files.error)}</p>}
    {files.hasNextPage && <button type="button" onClick={()=>void files.fetchNextPage()}>Ещё файлы</button>}
    <button type="button" disabled={!name.trim() || !file} onClick={()=>{
      if(!file)return;
      change(JSON.stringify({...inputs,[name.trim()]:file.reference}));setName('');setSelected('');
    }}>Назначить файл</button>
  </fieldset>;
}
