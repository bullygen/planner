import {diagnosticText} from '../../../ide_extension/presentation.cjs';
import type {Pipeline} from '../workflow/graph.ts';

export type Point=Record<string,number>;
export type Search={variables:Record<string,string>;metrics:Record<string,string>;initial:Point[];
  generations?:number;execution_kind?:'worker'|'trainer';algorithm:string};
export type Workflow={entity:Pipeline;bindings:Record<string,string>;revision:string;files?:Record<string,string>};
export type Row={values:Point;metrics:Point;status:string;job_id:string;revision:string;generation:number;index:number};
type Run={maxJobs?:number;base:string; branch:string; signal:AbortSignal; request:<T>(path:string,body?:unknown,key?:string)=>Promise<T>;
  advance:(code:string,rows:Row[])=>Promise<Point[]>;onRow:(row:Row)=>void;onJob?:(id:string)=>void;
  pause?:()=>Promise<void>;budget?:unknown;environment?:unknown};
const stopped=new Set(['FAILED','DELETED','PAUSED','CANCELLED','UNKNOWN_EXTERNAL_OUTCOME','COMPLETE']);
export function searchOf(graph:Pipeline):Search|undefined{
  return (graph.provenance as {l1_search?:Search}|undefined)?.l1_search;
}

export function acceptedSearch(source:Workflow,text:string){
  if(text && source.files?.['variants.py']===text)return searchOf(source.entity);
}

// A user explicitly starts the outer loop. The isolated browser worker only proposes numbers.
export async function runSearch(source:Workflow,run:Run){
  const {request,base,branch,signal}=run;
  const search=searchOf(source.entity);
  if(!search)throw Error(diagnosticText('2090_UI_L1_SEARCH_MISSING: Примените программу с L1_SEARCH в IDE.'));
  // Resolve paths once, on a private copy. Each submitted variant gets its own snapshot.
  const template=structuredClone(source.entity);
  const targets=Object.entries(search.variables).map(([name,path])=>{
    const [id,...parts]=path.split('/');
    const step=template.steps[id];
    if(!Object.hasOwn(template.steps,id) || !parts.length ||
      ['obj','attributes','after','operation','task','compute_budget'].includes(parts[0]))
      throw Error(diagnosticText('2092_UI_L1_VARIABLE_INVALID: Проверьте значение и путь переменной ')+name);
    let value:unknown=Object.hasOwn(step,parts[0])?step:step.attributes;
    let parent:Record<string,unknown>;
    for(const key of parts){
      if(!value||typeof value!=='object'||!Object.hasOwn(value,key))throw Error(diagnosticText('2087_UI_L1_PATH_MISSING: Путь не найден в графе: ')+path);
      parent=value as Record<string,unknown>;
      value=parent[key];
    }
    if(!Number.isFinite(value))throw Error(diagnosticText('2086_UI_L1_PARAMETER_NOT_NUMERIC: Нужен численный параметр: ')+path);
    return {name,parent:parent!,key:parts.at(-1)!};
  });
  const limit=search.generations??1;
  let points=search.initial, revision=source.revision, submitted=0;
  for(let generation=1;generation<=limit;generation++){
    signal.throwIfAborted();
    if(!Array.isArray(points))throw Error(diagnosticText('2088_UI_L1_POPULATION_NOT_ARRAY: Функция next_population должна вернуть список вариантов.'));
    if(!points.length)return;
    if((submitted+=points.length)>(run.maxJobs??Infinity))throw Error(diagnosticText('2082_UI_L1_JOB_LIMIT: Следующее поколение превысит заданный лимит запусков.'));
    for(const point of points){
      if(!point || typeof point!=='object' || Array.isArray(point) || Object.keys(point).length!==targets.length)
        throw Error(diagnosticText('2091_UI_L1_VARIABLES_INVALID: Проверьте состав переменных L1.'));
      for(const {name} of targets)if(!Object.hasOwn(point,name)||!Number.isFinite(point[name]))
        throw Error(diagnosticText('2092_UI_L1_VARIABLE_INVALID: Проверьте значение и путь переменной ')+name);
    }
    if(generation===1)await request(base+'/branches',{revision,branch_id:branch},branch);
    const pending=new Map<string,Row>();
    for(const [index,values] of points.entries()){
      signal.throwIfAborted();
      const key=branch+'-'+generation+'-'+index;
      for(const {name,parent,key} of targets)parent[key]=values[name];
      const entity=structuredClone(template);
      const changed=await request<{revision:string}>(base+'/branches/'+branch+'/configure',
        {base_revision:revision,entity,source_origin:entity.name},key+'-configure');
      if(!changed.revision)throw Error(diagnosticText('2080_UI_L1_BRANCH_NOT_SAVED: Проверьте правку в ветви ')+branch);
      revision=changed.revision;
      signal.throwIfAborted();
      const job=await request<{revision:string;job_id:string}>(base+'/branches/'+branch+'/jobs',{
        revision,operation:search.execution_kind==='trainer'?'run_training_pipeline':'run_pipeline',
        object_name:entity.name,attributes:{bindings:source.bindings,...(run.budget?{compute_budget:run.budget}:{})},
        ...(run.environment?{environment:run.environment}:{})},key);
      if(!job.job_id||job.revision!==revision)throw Error(diagnosticText('2084_UI_L1_JOB_UNCONFIRMED: Не удалось подтвердить задание ')+key);
      run.onJob?.(job.job_id);
      pending.set(job.job_id,{job_id:job.job_id,revision,generation,index,values,metrics:{},status:'QUEUED'});
    }
    const rows:Row[]=[];
    while(pending.size){
      for(const [id,row] of pending){
        signal.throwIfAborted();
        const url=base+'/jobs/'+encodeURIComponent(id);
        const state=await request<{id:string;status:string;revision:string}>(url);
        if(state.id!==id||state.revision!==row.revision)throw Error(diagnosticText('2083_UI_L1_JOB_REVISION_MISMATCH: Задание относится к другой ревизии.'));
        if(!stopped.has(state.status))continue;
        row.status=state.status;
        if(row.status==='COMPLETE')for(const [name,field] of Object.entries(search.metrics)){
          const [step,...keys]=field.split('/'),path='/'+keys.join('/');
          const reply=await request<{step:string;path:string;revision:string;job_id:string;value:number}>(
            url+'/value?'+new URLSearchParams({step,path}));
          if(reply.job_id!==id||reply.revision!==row.revision||reply.path!==path||reply.step!==step||!Number.isFinite(reply.value))
            throw Error(diagnosticText('2085_UI_L1_METRIC_INVALID: Проверьте численную метрику ')+name+' для задания '+id);
          row.metrics[name]=reply.value;
        }
        pending.delete(id); rows.push(row); run.onRow(row);
      }
      if(pending.size)await (run.pause?.()??new Promise(resolve=>setTimeout(resolve,900)));
    }
    if(rows.some(row=>row.status!=='COMPLETE'))throw Error(diagnosticText('2081_UI_L1_GENERATION_INCOMPLETE: Не все варианты завершены. Следующее поколение не отправлено.'));
    if(generation<limit)points=await run.advance(search.algorithm,rows);
  }
}
