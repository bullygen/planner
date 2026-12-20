import {PopulationRun} from '../../forms/l1-run.tsx';
import {useContext,useEffect, useRef, useState} from 'react';
import {Display} from '../../knowledge/display.ts';
import {useQuery,useQueryClient} from '@tanstack/react-query';
import {ApiError,request,uploadInput} from '../../api.ts';
import {requestId} from '../../request-id.ts';
import {useLocalPython} from './local.ts';
import Monitor from 'lucide-react/icons/monitor';
import Server from 'lucide-react/icons/server';
import Square from 'lucide-react/icons/square';
import {useProjectInputs} from '../../projects/project-inputs.tsx';
import {diagnosticText,inputFilename, runTitle, shownJson} from '../../presentation.ts';
import JobLog from '../../workflow/job-log.tsx';
import type {Workspace} from '../browser-editor.tsx';
import {analysis,datedTitle,outputMedia,validInputName,type Input} from './analysis.ts';
import {Activity, Play, Download, PanelsTopLeft, RotateCw, SquareTerminal, ChevronDown, ChevronUp, ListOrdered} from './icons.ts';
import {Tool} from './actions.tsx';


type Launch={version:number;script_request?:string;bindings?:Record<string,string>;budget:unknown;environment:unknown};
type Job={id:string;status:string;operation:string;object_name:string;created_at:string};
type Result={status:string;analysis_report?:unknown;result?:{artifacts?:Record<string,{media_type:string}>;data?:{outputs?:string[]};format_id?:string};error?:unknown};
const labels:Record<string,string>={COMPLETE:'Готово',FAILED:'Ошибка',CANCELLED:'Отменено',RUNNING:'Выполняется',WAITING_RESOURCE:'Ожидание ресурсов'};
const terminal=new Set(['COMPLETE','FAILED','CANCELLED','DELETED']);

function ResultFile({name,project,href,blob,media=outputMedia(name),update}:{
  name:string;project:string;href?:string;blob?:Blob;media?:string;update:()=>void;
}){
  const {files}=useProjectInputs(project);
  const suffix=media==='application/json'?'.json':media==='image/png'?'.png':media==='text/plain'?'.txt':'';
  const original=name.includes('.')?name:name+suffix;
  const [filename,setName]=useState(original),[busy,setBusy]=useState(false),[message,setMessage]=useState('');
  const [url,setUrl]=useState('');
  useEffect(()=>{
    if(!blob)return;
    const link=URL.createObjectURL(blob);
    setUrl(link);
    return ()=>URL.revokeObjectURL(link);
  },[blob]);
  async function save(){
    setBusy(true);setMessage('');
    try {
      let file=blob;
      if(!file && href){
        const response=await fetch(href,{credentials:'same-origin'});
        if(!response.ok)throw Error(diagnosticText('2144_UI_RUN_FILE_UNAVAILABLE: Файл недоступен. Проверьте задание и права доступа.'));
        file=await response.blob();
      }
      if(!file)return;
      const saved=await uploadInput(project,file.slice(0,file.size,media),filename);
      setMessage('В данных проекта · '+saved.filename);
      update();
    }catch(error){setMessage(error instanceof Error?error.message:String(error));}
    finally{setBusy(false);}
  }
  return <div className="output-heading result-file">
    <a download={original} href={href??url} aria-label={blob&&name==='report.json'?'Скачать локальный отчёт':undefined}>
      <Download size={14}/>Скачать {inputFilename(name)}</a>
    {files.data?.canUpload && <>
      <input aria-label={'Имя в проекте для '+name} value={filename} disabled={busy}
        onChange={event=>{setName(event.target.value);setMessage('');}}/>
      <button disabled={busy||!validInputName(filename)} onClick={()=>void save()}
        title="Сохранить во входных файлах для участников проекта">Сохранить в проект</button>
    </>}
    {message && <span role="status">{message}</span>}
  </div>;
}

function savedFile(base:string,workspace:Workspace,path:string){
  return request<{text:string}>(base+'/file?'+new URLSearchParams({path,revision:workspace.head_commit}));
}

export async function configuration(base:string,workspace:Workspace,path:string) {
  if(!(path in workspace.files))return {};
  const file=await savedFile(base,workspace,path);
  try {
    const data=JSON.parse(file.text);
    if(data && typeof data==='object' && !Array.isArray(data))return data;
  }catch{ /* Explain which file needs attention. */ }
  throw Error(diagnosticText('2145_UI_RUN_SETTINGS_JSON: Проверьте ')+path+'. Нужен объект JSON.');
}

export function useRuns({base,workspace,project,branch,path,source,blocked,chosen,bytes,refresh,lock}:{
  base:string;workspace:Workspace;project:string;branch:string;path:string;source?:string;blocked:boolean;
  chosen:Record<string,Input>;bytes:number;refresh:()=>Promise<void>;lock:(value:boolean)=>void;
}){
  const link=useContext(Display);
  const analysisRun=link?.view==='analysis'&&workspace.id===link.workspace_id?link.run_id:undefined;
  const [pane,show]=useState<'result'|'jobs'|'local'|null>(analysisRun?'result':null);
  const local=useLocalPython(base);
  const last=local.last;
  function preview(){
    if(source===undefined || !path.endsWith('.py'))return;
    show('local');
    void local.run(path,source,chosen);
  }
  const manifest=path==='script.json';
  const queries=useQueryClient();
  function update(){
    local.clear();
    void queries.invalidateQueries({queryKey:['project-inputs',project]});
    void queries.invalidateQueries({queryKey:['script-inputs',base]});
    void queries.invalidateQueries({queryKey:['script-files',project]});
    void queries.invalidateQueries({queryKey:['script-outputs',base]});
  }
  const [job,setJob]=useState(analysisRun??''),[error,setError]=useState('');

  const pending=useRef<{url:string;key:string;body:Launch}|null>(null);
  const history=useQuery({queryKey:['editor-jobs',base],queryFn:()=>request<{jobs:Job[]}>(base+'/jobs')});
  const id=job||history.data?.jobs[0]?.id;
  const state=useQuery({queryKey:['editor-job',base,id],enabled:!!id,queryFn:()=>request<Result>(base+'/jobs/'+id),
    refetchInterval:q=>terminal.has(q.state.data?.status??'')?false:800});
  const status=state.data?.status;
  useEffect(()=>{if(status==='DELETED'){setJob('');show('jobs');}},[status]);
  const report=useQuery({queryKey:['editor-result',base,id],enabled:pane==='result' && status==='COMPLETE',
    queryFn:()=>request<Result>(base+'/jobs/'+id+'?result=true')});
  useEffect(()=>{if(status==='COMPLETE'){update();void history.refetch();}},[id,status]);
  async function run(script:boolean) {
    lock(true);setError('');
    try {
      if(!pending.current) {
        const {version,base_revision}=workspace;
        const settings=await configuration(base,workspace,'run.json');
        const options=script?settings:settings.graph??{};
        const body:Launch={version,budget:options.budget??null,environment:options.environment??null};
        if(script){
          const config=manifest && 'script.json' in workspace.files ? await configuration(base,workspace,'script.json')
            : analysis(path,chosen,bytes,(await savedFile(base,workspace,path)).text);
          const accepted=await request<{script_request:string;workspace_version:number}>(base+'/scripts',{
            version,base_revision,name:'Анализ '+new Date().toISOString(),configuration:config},requestId());
          body.version=accepted.workspace_version;
          body.script_request=accepted.script_request;
        }else{
          body.bindings=workspace.project_manifest?{}:await configuration(base,workspace,'bindings.json');
        }
        pending.current={url:base+(script?'/scripts/jobs':'/jobs'),key:requestId(),body};
      }
      const action=pending.current;
      const result=await request<{job_id:string}>(action.url,action.body,action.key);
      pending.current=null;
      setJob(result.job_id);show('result');void history.refetch();
    }catch(reason){
      show('result');
      if(reason instanceof ApiError && reason.status<500)pending.current=null;
      setError(reason instanceof Error?reason.message:String(reason));
    }finally{
      try {await refresh();}catch(reason){setError(String(reason));}
      lock(false);
    }
  }
  const problem=error||history.error?.message||state.error?.message||report.error?.message;
  const script=manifest||path.endsWith('.py');
  const current=history.data?.jobs.find(row=>row.id===id);
  const toggle=(choice:'result'|'jobs'|'local')=>show(pane===choice?null:choice);
  const actions=<>
    {path==='variants.py' && source && /^L1_SEARCH\s*=/m.test(source) && workspace.graph_name &&
      <PopulationRun project={project} branch={branch} revision={workspace.base_revision} name={workspace.graph_name}
        disabled={blocked||!!pending.current} text={source} settings={async()=>(await configuration(base,workspace,'run.json')).graph??{}}/>}
    <Tool icon={PanelsTopLeft} label="Запустить расчёт" disabled={blocked||!!pending.current||!workspace.graph_name} onClick={()=>void run(false)}/>
    <Tool icon={Server} label={manifest?'Запустить по script.json':'Выполнить скрипт на сервере'} shortcut="Ctrl+Shift+Enter"
      disabled={blocked||!!pending.current||!script} onClick={()=>void run(true)}/>
    {last?.running?<Tool icon={Square} label="Остановить локальный расчёт" onClick={local.stop}/>:
      <Tool icon={Play} label="Выполнить в браузере" shortcut="Ctrl+Enter" className="ide-icon run-script"
        disabled={!path.endsWith('.py')||source===undefined} onClick={preview}/>}
  </>;
  useEffect(()=>{
    function key(event:KeyboardEvent){
      if(event.key!=='Enter'||!(event.ctrlKey||event.metaKey)||!script)return;
      if(!(event.target instanceof HTMLElement) || !event.target.closest('.browser-editor'))return;
      // CodeMirror maps Ctrl+Enter to inserting a line. Handle it before the editor.
      event.preventDefault();
      event.stopPropagation();
      if(event.repeat)return;
      if(!manifest&&!event.shiftKey)preview();
      else if(!blocked&&!pending.current)void run(true);
    }
    window.addEventListener('keydown',key,true);
    return ()=>window.removeEventListener('keydown',key,true);
  });
  const panel=<section className={'ide-output'+(pane?' expanded':'')} aria-label="Результаты IDE">
    <div className="output-tabs">
      <button aria-pressed={pane==='local'} onClick={()=>toggle('local')}><Monitor size={15}/>В браузере</button>
      <button aria-pressed={pane==='result'} onClick={()=>toggle('result')}><SquareTerminal size={15}/>Вывод</button>
      <button aria-pressed={pane==='jobs'} onClick={()=>toggle('jobs')}><ListOrdered size={15}/>Задания</button>
      {pane!=='local' && status && <span className="job-state"><Activity size={14}/>{labels[status]??'В очереди'}</span>}
      <Tool icon={RotateCw} label="Обновить задания" onClick={()=>void history.refetch()}/>
      <Tool icon={pane?ChevronDown:ChevronUp} label={pane?'Свернуть вывод':'Развернуть вывод'} onClick={()=>show(pane?null:'result')}/>
    </div>
    {pane==='local' && <div className="output-content local-output">
      {last?<><div className="output-heading">{inputFilename(last.path)}</div>
      {last.report && <ResultFile name="report.json" project={project} blob={new Blob([last.report])} update={update}/>}
      {last.files?.map(file=><ResultFile key={file.name} {...file} project={project} update={update}/>)}
      {last.error && <pre role="alert">{last.error}</pre>}
      {last.output && <pre>{last.output}</pre>}
      {last.preview && <pre>{last.preview}</pre>}
      {!last.output&&!last.error&&!last.report&&!last.files?.length && <p>Готово. Для вывода используйте print().</p>}</>:
      <p>Откройте скрипт Python и нажмите Ctrl+Enter.</p>}
    </div>}
    {pane && pane!=='local' && <div className="output-content">
      {pending.current && <button onClick={()=>void run(false)}>Повторить отправку</button>}
      {problem && <p role="alert">{problem}</p>}
      {!id && !problem && <p>Здесь появятся результаты расчётов и скриптов.</p>}
      {status==='DELETED' ? <p>Результат удалён.</p> : pane==='jobs' ? history.data?.jobs.map((j,i)=><button key={j.id} className="job-row" onClick={()=>{setJob(j.id);show('result');}}>
        <span>{i+1}. {datedTitle(runTitle(j),j.created_at)}</span>{labels[j.status]??'В очереди'}</button>) :
        id && <><div className="output-heading">{current && datedTitle(runTitle(current),current.created_at)}
        </div>
        {report.data?.result?.format_id==='aps-script-result-1.0' && report.data.result.data?.outputs?.map(name=>
          <ResultFile key={id+':'+name} name={name} project={project} media={report.data?.result?.artifacts?.[name]?.media_type}
            href={base+'/jobs/'+id+'/output?'+new URLSearchParams({name})} update={update}/>)}
        {state.data?.error!=null && <pre>{shownJson(state.data.error)}</pre>}
        {report.data && (report.data.analysis_report!==undefined || report.data.result?.format_id!=='aps-script-result-1.0') && <pre className="analysis-report">{shownJson(report.data.analysis_report??report.data.result)}</pre>}
        <JobLog key={id} project={project} job={id}/></>}
    </div>}
  </section>;
  return {actions,panel,update};
}
