import RemoveResult from '../../projects/result-removal.tsx';
import {useState} from 'react';
import {useInfiniteQuery} from '@tanstack/react-query';
import {Download,Check, ChevronDown, ChevronRight, CircleCheck, File, FileJson2, Link2, ListTree,
  CalendarDays, SquareCode, Unlink, X, type LucideIcon} from './icons.ts';
import {request,projectUrl} from '../../api.ts';
import {diagnosticText,distinctTitles,fileChoices,readableName,stepLabel} from '../../presentation.ts';
import {Tool} from './actions.tsx';
import {datedTitle,inputAlias,inputCall,outputName,runDate,runInput,runName,validInputName,type Run,type Input,type Output,type Manual} from './analysis.ts';
import './inputs.css';

type Page={next_offset:number|null};
type Runs=Page & {runs:Run[];manual_schedules:Manual[];project_input_bytes:number};
type Files={inputs:{filename:string;reference:{sha256:string;size_bytes:number}}[];next_after:string|null};
type Bindings={
  disabled:boolean;
  selected:Record<string,Input>;
  change:(next:Record<string,Input>,bytes:number)=>void;
  insert:(alias:string,input:Input)=>void;
};
type Picker=Bindings & {bytes?:number};

function More({query,label}:{label:string;query:{
  hasNextPage:boolean;isFetching:boolean;fetchNextPage:()=>Promise<unknown>;error:Error|null;
}}){
  return <>
    {query.error && <p role="alert">{query.error.message}</p>}
    {query.hasNextPage && <button type="button" className="ide-data-more" disabled={query.isFetching}
      onClick={()=>void query.fetchNextPage()}>{query.isFetching?'Загрузка…':label}</button>}
  </>;
}

function size(bytes:number) {
  const scale=bytes>=1024**3?3:bytes>=1024**2?2:bytes>=1024?1:0;
  return (bytes/1024**scale).toLocaleString('ru-RU',{maximumFractionDigits:1})+' '+['Б','КиБ','МиБ','ГиБ'][scale];
}

function Source({kind,icon:Icon,input,title,detail,picker,download}:{
  download?:string;
  kind:'output'|'file'|'manual';icon:LucideIcon;input:Input;title:string;detail?:string;picker:Picker;
}){
  const [name,edit]=useState<string|null>(null);
  const {selected,bytes,change,insert}=picker;
  const alias=inputAlias(selected,input), linked=Object.hasOwn(selected,alias);
  const custom=name?.trim()??'';
  const unavailable=picker.disabled || bytes===undefined || Object.keys(selected).length>=64;
  const invalid=!validInputName(custom) || Object.hasOwn(selected,custom);
  function bind(key:string,withCode:boolean){
    if(bytes===undefined)return;
    if(!Object.hasOwn(selected,key))change({...selected,[key]:input},bytes);
    if(withCode)insert(key,input);
    edit(null);
  }
  return <div className={'ide-data-'+kind}>
    <div className="ide-data-row">
      <Icon aria-hidden="true" size={14}/>
      <div className="ide-data-caption" title={[input.label,detail].filter(Boolean).join(' · ')}>
        <span>{title}</span>{detail && <small>{detail}</small>}
      </div>
      {download && <a className="ide-icon" aria-label={'Скачать '+title} title={'Скачать '+title}
        href={download} download><Download size={15}/></a>}
      <Tool icon={Link2} label="Добавить вход без изменения кода" aria-expanded={name!==null}
        disabled={unavailable} onClick={()=>edit(name===null?(linked?'':alias):null)}/>
      <Tool icon={SquareCode} label="Вставить в скрипт" title={'Вставить в скрипт · '+inputCall(alias,input)}
        disabled={picker.disabled||!linked && unavailable} onClick={()=>bind(alias,true)}/>
    </div>
    {name!==null && !picker.disabled && <div className="ide-data-alias">
      <input aria-label="Имя в Python" placeholder="Имя в Python" autoFocus value={name}
        aria-invalid={invalid && !!name} onFocus={e=>e.currentTarget.select()} onChange={e=>edit(e.target.value)}
        onKeyDown={e=>{
          e.stopPropagation();
          if(e.key==='Escape')edit(null);
          if(e.key==='Enter'&&!invalid&&!unavailable){e.preventDefault();bind(custom,false);}
        }}/>
      <Tool icon={Check} label="Добавить вход" disabled={invalid||unavailable} onClick={()=>bind(custom,false)}/>
      <Tool icon={X} label="Отмена" onClick={()=>edit(null)}/>
      {invalid && name && <small>{Object.hasOwn(selected,custom)?diagnosticText('1942_UI_ANALYSIS_INPUT_TAKEN: Имя уже занято'):diagnosticText('1941_UI_ANALYSIS_INPUT_NAME: Укажите имя входа, например расписание, или путь внутри проекта')}</small>}
    </div>}
  </div>;
}

function RunRow({project,base,run,picker}:{project:string;base:string;run:Run;picker:Picker}){
  const [open,toggle]=useState(false);
  const outputs=useInfiniteQuery({
    queryKey:['script-outputs',base,run.job_id],enabled:open,initialPageParam:0,
    queryFn:({pageParam})=>request<Page & {outputs:Output[]}>(base+'/script-inputs?'+
      new URLSearchParams({job_id:run.job_id,offset:String(pageParam)})),
    getNextPageParam:page=>page.next_offset,
  });
  const choices=distinctTitles(outputs.data?.pages.flatMap(page=>page.outputs.map(o=>({...o,title:stepLabel(outputName(o))})))??[],'Результат');
  const label=datedTitle(run.title,run.created_at);
  return <div className="ide-data-run" data-run-id={run.job_id}>
    <button className="ide-data-toggle" type="button" aria-expanded={open} title={label} onClick={()=>toggle(!open)}>
      {open?<ChevronDown size={14}/>:<ChevronRight size={14}/>}
      <CircleCheck size={14}/><span>{run.title}</span><time dateTime={run.created_at}>{runDate(run.created_at)}</time>
    </button>
    {open && <div className="ide-data-outputs">
      {outputs.isPending && <p>Загрузка…</p>}
      {outputs.isSuccess && !choices.length && <p>У расчёта нет данных для скрипта</p>}
      {choices.flatMap(choice=>choice.has_catalogue ? [choice,{...choice,catalogue:true,
        title:'Исполнение · '+choice.title,description:'Каталог, задания и сеансы'}] : [choice]).map(output=>{
        const title=output.title;
        const input=runInput(run,{...output,title});
        return <Source key={JSON.stringify([output.step,output.variant,output.catalogue])} kind="output" title={title}
          icon={input.binary?File:output.description==='JSON'?FileJson2:ListTree}
          detail={[output.description,output.size_bytes!=null && size(output.size_bytes)].filter(Boolean).join(' · ')}
          input={input} picker={picker}/>;
      })}
      <More query={outputs} label="Ещё результаты"/>
      {run.can_delete && <RemoveResult project={project} job={run.job_id} title={label} revision={run.revision}
        linked={Object.values(picker.selected).some(({source})=>'job_id' in source && source.job_id===run.job_id)}/>}
    </div>}
  </div>;
}

export default function Inputs({base,project,...bindings}:Bindings & {base:string;project:string}){
  const list=useInfiniteQuery({
    queryKey:['script-inputs',base],initialPageParam:0,
    queryFn:({pageParam})=>request<Runs>(base+'/script-inputs?offset='+pageParam),
    getNextPageParam:page=>page.next_offset,
  });
  const files=useInfiniteQuery({
    queryKey:['script-files',project],initialPageParam:'',
    queryFn:({pageParam})=>request<Files>(projectUrl(project)+'/inputs?'+new URLSearchParams({after:pageParam})),
    getNextPageParam:page=>page.next_after,
  });
  const pages=list.data?.pages??[], runs=pages.flatMap(page=>page.runs);
  const manual=distinctTitles(pages.flatMap(page=>page.manual_schedules),'Правка');
  const options=fileChoices(files.data?.pages.flatMap(page=>page.inputs)??[]);
  const picker={...bindings,bytes:pages[0]?.project_input_bytes};
  const {selected,insert,change}=bindings;
  return <section className="ide-data" aria-label="Данные проекта">
    {Object.entries(selected).map(([name,input])=><div key={name} className="ide-data-link ide-data-row" inert={bindings.disabled}>
      <Link2 size={14}/>
      <div className="ide-data-caption" title={input.label}>
        <code>{inputCall(name,input)}</code><small>{input.label}</small>
      </div>
      <Tool icon={SquareCode} label={'Вставить '+name} onClick={()=>insert(name,input)}/>
      <Tool icon={Unlink} label={'Отвязать '+name} onClick={()=>{
        const next={...selected};delete next[name];change(next,picker.bytes??0);
      }}/>
    </div>)}
    {Object.keys(selected).length>=64 && <p>Для нового входа отвяжите один из 64 выбранных.</p>}
    {list.isPending && <p>Загрузка…</p>}
    {runs.map(run=><RunRow key={run.job_id} project={project} base={base} picker={picker} run={{...run,
      title:readableName(runName(run.title),'Расчёт')}}/>)}
    {!!manual.length && <div className="ide-data-group">Правки расписания</div>}
    {manual.map(({title,manual_schedule,revision})=><Source key={manual_schedule} kind="manual" icon={CalendarDays}
      title={title} input={{label:title,bytes:0,source:{manual_schedule,revision}}} picker={picker}/>)}
    <More query={list} label="Ещё расчёты и правки"/>
    {!!options.length && <div className="ide-data-group">Входные файлы</div>}
    {options.map(({title,filename,reference})=><Source key={reference.sha256} kind="file" icon={File} title={title}
      detail={size(reference.size_bytes)} download={projectUrl(project)+'/inputs/'+reference.sha256} picker={picker}
      input={{label:title,bytes:reference.size_bytes,source:{filename,sha256:reference.sha256}}}/>)}
    <More query={files} label="Ещё файлы"/>
    {list.isSuccess && files.isSuccess && !runs.length && !manual.length && !options.length &&
      <p>Здесь появятся готовые расчёты и входные файлы проекта.</p>}
  </section>;
}
