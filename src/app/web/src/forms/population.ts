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

export function candidate(graph:Pipeline,search:Search,point:Point){
  const copy=structuredClone(graph);
  if(!point || typeof point!=='object' || Array.isArray(point) ||
      Object.keys(point).length!==Object.keys(search.variables).length)throw Error('Проверьте состав переменных L1.');
  for(const [name,path] of Object.entries(search.variables)){
    const [id,...parts]=path.split('/');
    const step=copy.steps[id];
    if(!step||!Object.hasOwn(point,name)||!Number.isFinite(point[name])||
      ['obj','attributes','after','operation','task','compute_budget'].includes(parts[0]))
      throw Error('Проверьте значение и путь переменной '+name);
    let value:unknown=Object.hasOwn(step,parts[0])?step:step.attributes;
    for(const [index,key] of parts.entries()){
      if(!value||typeof value!=='object'||!Object.hasOwn(value,key))throw Error('Путь не найден в графе: '+path);
      const parent=value as Record<string,unknown>;
      value=parent[key];
      if(index===parts.length-1){
        if(!Number.isFinite(value))throw Error('Нужен численный параметр: '+path);
        parent[key]=point[name];
      }
    }
  }
  return copy;
}

// A user explicitly starts the outer loop. The isolated browser worker only proposes numbers.
export async function runSearch(source:Workflow,run:Run){
  const {request,base,branch,signal}=run;
  const search=searchOf(source.entity);
  if(!search)throw Error('Примените программу с L1_SEARCH в IDE.');
  const limit=search.generations??1;
  let points=search.initial, revision=source.revision, submitted=0;
  for(let generation=1;generation<=limit;generation++){
    signal.throwIfAborted();
    if(!Array.isArray(points))throw Error('Функция next_population должна вернуть список вариантов.');
    if(!points.length)return;
    if((submitted+=points.length)>(run.maxJobs??Infinity))throw Error('Следующее поколение превысит заданный лимит запусков.');
    for(const point of points)candidate(source.entity,search,point);
    if(generation===1)await request(base+'/branches',{revision,branch_id:branch},branch);
    const pending=new Map<string,Row>();
    for(const [index,values] of points.entries()){
      signal.throwIfAborted();
      const key=branch+'-'+generation+'-'+index;
      const entity=candidate(source.entity,search,values);
      const changed=await request<{revision:string}>(base+'/branches/'+branch+'/configure',
        {base_revision:revision,entity,source_origin:entity.name},key+'-configure');
      if(!changed.revision)throw Error('Проверьте правку в ветви '+branch);
      revision=changed.revision;
      signal.throwIfAborted();
      const job=await request<{revision:string;job_id:string}>(base+'/branches/'+branch+'/jobs',{
        revision,operation:search.execution_kind==='trainer'?'run_training_pipeline':'run_pipeline',
        object_name:entity.name,attributes:{bindings:source.bindings,...(run.budget?{compute_budget:run.budget}:{})},
        ...(run.environment?{environment:run.environment}:{})},key);
      if(!job.job_id||job.revision!==revision)throw Error('Не удалось подтвердить задание '+key);
      run.onJob?.(job.job_id);
      pending.set(job.job_id,{job_id:job.job_id,revision,generation,index,values,metrics:{},status:'QUEUED'});
    }
    const rows:Row[]=[];
    while(pending.size){
      for(const [id,row] of pending){
        signal.throwIfAborted();
        const url=base+'/jobs/'+encodeURIComponent(id);
        const state=await request<{id:string;status:string;revision:string}>(url);
        if(state.id!==id||state.revision!==row.revision)throw Error('Задание относится к другой ревизии.');
        if(!stopped.has(state.status))continue;
        row.status=state.status;
        if(row.status==='COMPLETE')for(const [name,field] of Object.entries(search.metrics)){
          const [step,...keys]=field.split('/'),path='/'+keys.join('/');
          const reply=await request<{step:string;path:string;revision:string;job_id:string;value:number}>(
            url+'/value?'+new URLSearchParams({step,path}));
          if(reply.job_id!==id||reply.revision!==row.revision||reply.path!==path||reply.step!==step||!Number.isFinite(reply.value))
            throw Error('Проверьте численную метрику '+name+' для задания '+id);
          row.metrics[name]=reply.value;
        }
        pending.delete(id); rows.push(row); run.onRow(row);
      }
      if(pending.size)await (run.pause?.()??new Promise(resolve=>setTimeout(resolve,900)));
    }
    if(rows.some(row=>row.status!=='COMPLETE'))throw Error('Не все варианты завершены. Следующее поколение не отправлено.');
    if(generation<limit)points=await run.advance(search.algorithm,rows);
  }
}
