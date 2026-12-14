import {useState} from 'react';
import {useQuery} from '@tanstack/react-query';
import {request,projectUrl} from '../../api.ts';
import {distinctTitles,fileChoices} from '../../presentation.ts';
import {datedTitle,type Run,type Input,type Output,type Manual} from './analysis.ts';

type Page={next_offset:number|null};
type Runs=Page & {runs:Run[];manual_schedules:Manual[];project_input_bytes:number};
type Files={inputs:{filename:string;reference:{sha256:string;size_bytes:number}}[];next_after?:string};

function Pager({offset,next,move}:{offset:number;next?:number|null;move:(step:number)=>void}) {
  if(!offset && !next)return null;
  return <div><button disabled={!offset} onClick={()=>move(offset-20)}>Назад</button>
    <button disabled={!next} onClick={()=>move(next!)}>Далее</button></div>;
}

export default function Inputs({base,project,selected,change,refresh}:{
  base:string;project:string;selected:Record<string,Input>;change:(next:Record<string,Input>,bytes:number)=>void; refresh:number;
}) {
  const [offset,setOffset]=useState(0), [part,setPart]=useState(0), [pick,setPick]=useState(''), [index,setIndex]=useState(0);
  const [alias,setAlias]=useState('опыт1'), [after,setAfter]=useState('');
  const list=useQuery({queryKey:['script-inputs',base,offset,refresh],placeholderData:previous=>previous,
    queryFn:()=>request<Runs>(base+'/script-inputs?offset='+offset)});
  const runs=distinctTitles((list.data?.runs??[]).map(row=>({...row,title:datedTitle(row.title,row.created_at)})));
  const manual=list.data?.manual_schedules??[];
  const files=useQuery({queryKey:['script-files',project,after,refresh],
    queryFn:()=>request<Files>(projectUrl(project)+'/inputs?'+new URLSearchParams({after}))});
  const options=fileChoices(files.data?.inputs??[]);
  const values=[...runs,...manual,...options];
  const identity=(value:typeof values[number])=>'job_id' in value?value.job_id:'filename' in value?value.filename:value.manual_schedule;
  const i=Math.max(0,values.findIndex(v=>identity(v)===pick)), row=values[i];
  const job=row && 'job_id' in row?row.job_id:'';
  const outputs=useQuery({queryKey:['script-outputs',base,job,part],enabled:!!job,
    queryFn:()=>request<Page & {outputs:Output[]}>(base+'/script-inputs?'+new URLSearchParams({job_id:job,offset:String(part)}))});
  const choices=distinctTitles(outputs.data?.outputs??[]), item=choices[index];
  function select(value:string){setPick(value?identity(values[Number(value)]):'');setPart(0);setIndex(0);}
  function add(){
    const source='filename' in row?{filename:row.filename,sha256:row.reference.sha256}:
      'manual_schedule' in row?{manual_schedule:row.manual_schedule,revision:row.revision}:
        {job_id:row.job_id,revision:row.revision,step:item.step,variant:item.variant};
    const bytes='filename' in row?row.reference.size_bytes:item?.size_bytes??0;
    const next={...selected,[alias.trim()]:{source,bytes,binary:!!job&&item.description==='Файл',label:row.title+(job?' · '+item.title:'')}};
    change(next,list.data!.project_input_bytes);
    let number=1;
    while('опыт'+number in next)number++;
    setAlias('опыт'+number);
  }
  const error=list.error||outputs.error||files.error;
  return <>
    {error && <p role="alert">{error.message}</p>}
    {!!values.length && <><label>Сохранённый расчёт<select value={i} onChange={e=>select(e.target.value)}>
      {values.map((entry,k)=><option key={k} value={k}>{entry.title}</option>)}</select></label>
      <Pager offset={offset} next={list.data?.next_offset} move={n=>{setOffset(n);select('');}}/>
      {files.data?.next_after && <button onClick={()=>{setAfter(files.data!.next_after!);select('');}}>Другие файлы</button>}
      {after && <button onClick={()=>{setAfter('');select('');}}>Первые файлы</button>}
      {job && <><label>Шаг или вариант<select value={index} onChange={e=>setIndex(Number(e.target.value))}>
        {choices.map((entry,k)=><option key={k} value={k}>{entry.title} · {entry.description}</option>)}</select></label>
        <Pager offset={part} next={outputs.data?.next_offset} move={n=>{setPart(n);setIndex(0);}}/></>}
      <label>Имя в Python<input value={alias} onChange={e=>setAlias(e.target.value)}/></label>
      <button disabled={!list.data||!alias.trim()||alias.trim() in selected||!row||!!job&&!item} onClick={add}>Добавить вход</button></>}
    {Object.entries(selected).map(([name,{label}])=><div key={name}><b>{name}</b> {label}
      <button aria-label={'Убрать '+name} onClick={()=>{const next={...selected};delete next[name];change(next,list.data?.project_input_bytes??0);}}>Убрать</button></div>)}
  </>;
}
