import {useState} from 'react';
import {useQuery} from '@tanstack/react-query';
import {ApiError, branchUrl, projectUrl, request, type Branch, type Job} from '../api.ts';
import {shownJson} from '../presentation.ts';
import {comparisonSteps, type Pipeline} from './graph.ts';
import type {EnvironmentChoice, RunOptions} from './submission.ts';

type Workspace = {id:string; base_revision:string; version:number; files:Record<string,unknown>};
type Applied = {workspace_version:number; script_request:string; revision:string};
export type Saved = {revision:string; manifest:{pipeline:{obj:string;bindings:Record<string,string>}};
  result:{data:{steps:Record<string,{status:string}>}}};
type Receipt = {workspace:string; job:string};
type Report = Record<string,unknown>;

function storedReceipt(key:string):Receipt|null {
  try {
    const saved=JSON.parse(sessionStorage.getItem(key)??'null');
    return typeof saved?.workspace==='string' && typeof saved.job==='string'?saved:null;
  } catch {return null;}
}

function ReportTable({report}:{report:Report}) {
  const clean=JSON.parse(shownJson(report)) as Report;
  const left=clean['Опорный экран'] as Report, right=clean['Рабочий экран'] as Report;
  if (!left || !right) return <pre>{shownJson(report)}</pre>;
  const value=(n:unknown):string=>{
    if(n==null)return 'Нет данных';
    if(typeof n==='number')return n===0?'0':String(Number(n.toPrecision(9)));
    if(typeof n==='boolean')return n?'Да':'Нет';
    if(Array.isArray(n))return n.map(value).join(', ');
    if(typeof n==='object')return Object.entries(n).map(([k,v])=>k+' = '+value(v)).join(', ');
    return String(n);
  };
  return <section aria-label="Сравнение экранов">
    <strong>Изменение пиковой доли при переходе от опорного экрана к рабочему</strong> {value(clean['Изменение пиковой доли'])}
    <table className="result-table"><thead><tr><th>Величина</th><th>Опорный экран</th><th>Рабочий экран</th></tr></thead>
      <tbody>{Array.from(new Set([...Object.keys(left),...Object.keys(right)])).map(key=>
        <tr key={key}><th scope="row">{key}</th><td>{value(left[key])}</td><td>{value(right[key])}</td></tr>)}</tbody></table>
    {Object.entries(clean).filter(([key])=>!['Опорный экран','Рабочий экран','Изменение пиковой доли'].includes(key))
      .map(([key,v])=><p key={key}><strong>{key}</strong> {value(v)}</p>)}
  </section>;
}

export default function Comparison({branch,job,saved,options,choice,canRun,storageKey,onPublished}:{
  branch:Branch; job:string; saved:Saved; options?:RunOptions; choice:EnvironmentChoice; canRun:boolean;
  storageKey:string; onPublished:(revision:string)=>void;
}) {
  const {project_id, branch_id}=branch, {revision,manifest,result}=saved;
  const {obj,bindings}=manifest.pipeline;
  const root=projectUrl(project_id)+'/workspaces';
  const [busy,setBusy]=useState(false), [error,setError]=useState('');
  const [receipt,setReceipt]=useState<Receipt|null>(()=>storedReceipt(storageKey));
  const [retry,setRetry]=useState<{workspace:string;applied:Applied}|null>(null);
  // The current draft can have different names, dependencies and worlds.
  const source=useQuery({queryKey:['comparison',project_id,branch_id,revision],staleTime:Infinity,
    queryFn:()=>request<Branch>(branchUrl(project_id,branch_id)+'?'+new URLSearchParams({revision}))});
  const items=source.data?.project.items;
  const pipeline=items?.[obj] as Pipeline | undefined;
  const steps=pipeline?.steps && comparisonSteps(pipeline,bindings);
  const input=steps && pipeline?.steps[steps.search].obj?.slice(1);
  const world=input && items?.[bindings[input]]?.data as {optimization?:{variables?:{name:string}[]}}|undefined;
  const report=useQuery({queryKey:['screen-report',project_id,receipt],enabled:!!receipt,
    queryFn:async()=>{
      const url=root+'/'+encodeURIComponent(receipt!.workspace)+'/jobs/'+encodeURIComponent(receipt!.job);
      const state=await request<Job>(url);
      if(state.status==='COMPLETE')return (await request<{analysis_report:Report}>(url+'?result=true')).analysis_report;
      if(['FAILED','CANCELLED'].includes(state.status))throw new Error('Сравнение остановлено. Проверьте команды и измерения в обоих сеансах.');
      return null;
    },refetchInterval:q=>q.state.error || q.state.data?false:1500});
  if (!steps || !world || !world.optimization?.variables?.some(v=>v.name==='right_y_m') ||
      Object.values(steps).some(id=>result.data.steps[id]?.status!=='COMPLETE')) return null;
  const env=options?.environments.find(e=>e.available && e.container_image &&
    (!choice || choice.id===e.id && choice.revision===e.revision && choice.manifest_digest===e.manifest_digest));
  async function publish(steps:Record<string,string>){
    const box=await request<Workspace>(root,{branch_id,revision:branch.revision,graph_name:obj});
    if(box.base_revision!==branch.revision)throw new Error('Согласуйте изменения ветви с IDE и повторите сравнение.');
    const base=root+'/'+box.id, file='compare.py';
    let version=box.version;
    if(!Object.hasOwn(box.files,file)){
      const entries=await request<{name:string;value:string}[]>('/api/v1/authoring-library/analysis');
      const template=entries.find(e=>e.name===file);
      if(!template)throw new Error('В библиотеке отсутствует compare.py.');
      version=(await request<Workspace>(base+'/files',{version,changes:{[file]:template.value}},'template-'+job+'-'+version)).version;
    }
    const results=Object.fromEntries(Object.entries(steps).map(([name,step])=>[name,{job_id:job,revision,step,variant:null}]));
    const configuration={files:[file],entrypoint:file,argv:[],environment:{},inputs:{},results,
      outputs:{report:{path:'report.json',media_type:'application/json',max_bytes:1024**2,json_schema:{type:'object'}}},
      seed:42,network:'none',disk_bytes:128*1024**2,log_bytes:8192};
    let name='Сравнение экранов';
    for(let i=2;branch.project.items?.[name];i++)name='Сравнение экранов '+i;
    const applied=await request<Applied>(base+'/scripts',{version,base_revision:box.base_revision,name,configuration},'compare-'+job+'-'+version);
    onPublished(applied.revision);
    return {workspace:box.id,applied};
  }
  async function submit(){
    if(!env || !options || !steps)return;
    setBusy(true);setError('');
    try {
      const {workspace,applied}=retry ?? await publish(steps);
      setRetry({workspace,applied});
      const limits=options.budget.limits.worker;
      const budget={...limits,cpu_count:1,rss_bytes:Math.min(512*1024**2,limits.rss_bytes),
        wall_time_s:Math.min(60,limits.wall_time_s),cpu_time_s:Math.min(60,limits.cpu_time_s)};
      const submitted=await request<{job_id:string}>(root+'/'+workspace+'/scripts/jobs',{version:applied.workspace_version,
        script_request:applied.script_request,budget,environment:{id:env.id,revision:env.revision}},'report-'+applied.script_request);
      const next={workspace,job:submitted.job_id};
      setRetry(null);
      setReceipt(next);
      sessionStorage.setItem(storageKey,JSON.stringify(next));
    } catch(e) {
      if(e instanceof ApiError && e.status<500)setRetry(null);
      setError(e instanceof ApiError && e.status===409?'Ветка изменилась. Согласуйте файлы в IDE.':String(e));
    }
    finally{setBusy(false);}
  }
  const waiting=!!receipt && !report.error && !report.data;
  return <>
    {canRun && <><button disabled={busy || waiting || !env} onClick={()=>void submit()}>{retry && !busy?'Повторить отправку сравнения':'Сравнить экраны'}</button>
      <small> {env?'Запустить сохранённый compare.py для двух сеансов этого задания. Если файла нет, он будет добавлен из библиотеки.':'Выберите доступное окружение для скриптов в панели «Запуск».'}</small></>}
    {(error || report.error) && <p role="alert">{error || String(report.error)}</p>}
    {(busy || waiting) && <p role="status">{busy?'Подготовка сравнения…':'Сравнение в очереди или выполняется…'}</p>}
    {report.data && <ReportTable report={report.data}/>}
  </>;
}
