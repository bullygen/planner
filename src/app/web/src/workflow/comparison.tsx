import {useState} from 'react';
import {useQuery} from '@tanstack/react-query';
import {ApiError, branchUrl, projectUrl, request, useBranchRuns, type Branch, type Job} from '../api.ts';
import {diagnosticText,distinctTitles, runTitle, shownJson, when} from '../presentation.ts';
import {comparisonResults, type Saved} from './graph.ts';
import {comparisonEnvironment, type EnvironmentChoice, type RunOptions} from './submission.ts';

type Workspace = {id:string; base_revision:string; version:number; files:Record<string,unknown>};
type Applied = {workspace_version:number; script_request:string; revision:string};
type Receipt = {workspace:string; job:string; reference:string};
type Report = Record<string,unknown>;

function storedReceipt(key:string):Receipt|null {
  try {
    const saved=JSON.parse(sessionStorage.getItem(key)??'null');
    return typeof saved?.workspace==='string' && typeof saved.job==='string' && typeof saved.reference==='string'?saved:null;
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

type Props = {
  branch:Branch; job:string; saved:Saved; options?:RunOptions; choice:EnvironmentChoice; canRun:boolean;
  storageKey:string; onPublished:(revision:string)=>void;
};

// Each immutable job can use its own revision, world binding and Python step names.
function useScreen({project_id,branch_id}:Branch, job:string, saved?:Saved) {
  const revision=saved?.revision;
  const source=useQuery({queryKey:['comparison',project_id,branch_id,revision],enabled:!!revision,staleTime:Infinity,
    queryFn:()=>request<Branch>(branchUrl(project_id,branch_id)+'?'+new URLSearchParams({revision:revision!}))});
  const results=comparisonResults(job,saved,source.data);
  return {results,error:source.error,pending:source.isFetching};
}

export default function Comparison(props:Props) {
  const screen=useScreen(props.branch,props.job,props.saved);
  return screen.results && <CompareRuns {...props} trial={screen.results}/>;
}

function CompareRuns({branch,job,saved,options,choice,canRun,storageKey,onPublished,trial}:Props & {
  trial:NonNullable<ReturnType<typeof comparisonResults>>;
}) {
  const {project_id, branch_id}=branch, obj=saved.manifest.pipeline.obj;
  const root=projectUrl(project_id)+'/workspaces';
  const [busy,setBusy]=useState(false), [error,setError]=useState('');
  const [receipt,setReceipt]=useState<Receipt|null>(()=>storedReceipt(storageKey));
  const [retry,setRetry]=useState<{workspace:string;applied:Applied}|null>(null);
  const [custom,setCustom]=useState(false);
  const [other,select]=useState(receipt?.reference??'');
  const jobs=useBranchRuns(branch);
  const runs=distinctTitles((jobs.data?.pages.flatMap(page=>page.runs)??[])
    .filter(row=>row.id!==job && row.status==='COMPLETE' && row.operation==='run_pipeline')
    .map(row=>({id:row.id,title:runTitle(row)+' ('+when(row.created_at)+')'})), 'Задание');
  const reference=useQuery({queryKey:['reference-job',project_id,other],enabled:!!other,
    queryFn:()=>request<Saved>(projectUrl(project_id)+'/jobs/'+encodeURIComponent(other)+'/result')});
  const screen=useScreen(branch,other,reference.data);
  const report=useQuery({queryKey:['screen-report',project_id,receipt],enabled:!!receipt,
    queryFn:async()=>{
      const url=root+'/'+encodeURIComponent(receipt!.workspace)+'/jobs/'+encodeURIComponent(receipt!.job);
      const state=await request<Job>(url);
      if(state.status==='COMPLETE')return (await request<{analysis_report:Report}>(url+'?result=true')).analysis_report;
      if(['FAILED','CANCELLED'].includes(state.status))throw new Error(diagnosticText('1961_UI_COMPARISON_STOPPED: Сравнение остановлено. Проверьте команды и измерения в обоих сеансах.'));
      return null;
    },refetchInterval:q=>q.state.error || q.state.data?false:1500});
  const env=comparisonEnvironment(options,choice);
  async function publish(results:Record<string,unknown>){
    const box=await request<Workspace>(root,{branch_id,revision:branch.revision,graph_name:obj});
    if(box.base_revision!==branch.revision)throw new Error(diagnosticText('1958_UI_COMPARISON_BRANCH_STALE: Согласуйте изменения ветви с IDE и повторите сравнение.'));
    const base=root+'/'+box.id;
    let version=box.version, file='variants.py';
    if(custom){
      if(!Object.hasOwn(box.files,file))throw Error(diagnosticText('1960_UI_COMPARISON_SCRIPT_REQUIRED: Сохраните свой variants.py в IDE или выберите скрипт из библиотеки.'));
    }else{
      const entries=await request<{compare:boolean;value:string}[]>('/api/v1/authoring-library/analysis');
      const template=entries.find(e=>e.compare);
      if(!template)throw Error(diagnosticText('1962_UI_COMPARISON_TEMPLATE_MISSING: В библиотеке отсутствует скрипт сравнения экранов.'));
      for(let i=2;Object.hasOwn(box.files,file);i++)file='variants_'+i+'.py';
      version=(await request<Workspace>(base+'/files',{version,changes:{[file]:template.value}},'template-'+job+'-'+version)).version;
    }
    const configuration={files:[file],entrypoint:file,argv:['--compare-saved'],environment:{},inputs:{},results,
      outputs:{report:{path:'report.json',media_type:'application/json',max_bytes:1024**2,json_schema:{type:'object'}}},
      seed:42,network:'none',disk_bytes:128*1024**2,log_bytes:8192};
    let name='Сравнение экранов';
    for(let i=2;branch.project.items?.[name];i++)name='Сравнение экранов '+i;
    const applied=await request<Applied>(base+'/scripts',{version,base_revision:box.base_revision,name,configuration},'compare-'+job+'-'+version);
    onPublished(applied.revision);
    return {workspace:box.id,applied};
  }
  async function submit(){
    if(env===undefined || !options || !screen.results || other===job)return;
    const results={...trial,...Object.fromEntries(Object.entries(screen.results).map(([name,ref])=>['reference_'+name,ref]))};
    setBusy(true);setError('');
    try {
      const {workspace,applied}=retry ?? await publish(results);
      setRetry({workspace,applied});
      const limits=options.budget.limits.worker;
      const budget={...limits,cpu_count:1,rss_bytes:Math.min(512*1024**2,limits.rss_bytes),
        wall_time_s:Math.min(60,limits.wall_time_s),cpu_time_s:Math.min(60,limits.cpu_time_s)};
      const submitted=await request<{job_id:string}>(root+'/'+workspace+'/scripts/jobs',{version:applied.workspace_version,
        script_request:applied.script_request,budget,environment:env},'report-'+applied.script_request);
      const next={workspace,job:submitted.job_id,reference:other};
      setRetry(null);
      setReceipt(next);
      sessionStorage.setItem(storageKey,JSON.stringify(next));
    } catch(e) {
      if(e instanceof ApiError && e.status<500)setRetry(null);
      setError(e instanceof ApiError && e.status===409?diagnosticText('1958_UI_COMPARISON_BRANCH_STALE: Ветка изменилась. Согласуйте файлы в IDE.', e.body.code):String(e));
    }
    finally{setBusy(false);}
  }
  const waiting=!!receipt && !report.error && !report.data;
  const problem=jobs.error || reference.error || screen.error;
  const ready=runs.some(run=>run.id===other) && screen.results && !problem;
  return <>
    {canRun && <>
      <label>Опорное задание<select value={other} disabled={busy || waiting} onChange={event=>{
        select(event.target.value);setReceipt(null);setRetry(null);setError('');sessionStorage.removeItem(storageKey);
      }}>
        <option value="">Выберите другой завершённый расчёт</option>
        {runs.map(run=><option key={run.id} value={run.id}>{run.title}</option>)}
      </select></label>
      {jobs.hasNextPage && <button disabled={jobs.isFetching} onClick={()=>void jobs.fetchNextPage()}>Ещё задания</button>}
      <label><input type="checkbox" checked={custom} disabled={busy || waiting}
        onChange={event=>{setCustom(event.target.checked);setRetry(null);setError('');}}/>Использовать свой variants.py из IDE</label>
      <button disabled={busy || waiting || !ready || env===undefined} onClick={()=>void submit()}>{retry && !busy?'Повторить отправку сравнения':'Сравнить экраны'}</button>
      <small>{env===undefined?'Выберите окружение для скриптов в панели «Запуск».':
        custom?'Скрипт получит аргумент --compare-saved и результаты двух расчётов.':
        'Скрипт из библиотеки сохранится отдельным файлом. Для сравнения нужны одинаковые команды и интервалы.'}</small>
      {problem?<p role="alert">{String(problem)}</p>:other && !ready && !jobs.isFetching && !reference.isFetching &&
        !screen.pending && <p role="alert">{diagnosticText('1959_UI_COMPARISON_RESULT_INVALID: Выберите расчёт одного экрана с измерениями и оценкой.')}</p>}
    </>}
    {(error || report.error) && <p role="alert">{error || String(report.error)}</p>}
    {(busy || waiting) && <p role="status">{busy?'Подготовка сравнения…':'Сравнение в очереди или выполняется…'}</p>}
    {report.data && <ReportTable report={report.data}/>}
  </>;
}
