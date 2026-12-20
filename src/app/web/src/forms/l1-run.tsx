import {diagnosticText} from '../../../ide_extension/presentation.cjs';
import {useEffect,useRef,useState} from 'react';
import {branchUrl,projectUrl,request} from '../api.ts';
import {requestId} from '../request-id.ts';
import {asset} from '../workspace/editor/local.ts';
import {runSearch,acceptedSearch,type Row,type Point,type Workflow} from './population.ts';

// Use exactly the isolated local Python runtime used by Ctrl+Enter. No tokens or HTTP in user code.
async function advance(code:string,rows:Row[],signal:AbortSignal):Promise<Point[]>{
  const files=['pyodide.asm.wasm','python_stdlib.zip','pyodide-lock.json','numpy.whl'];
  const runtime=Object.fromEntries(await Promise.all(files.map(async name=>[name,await asset(name)])));
  signal.throwIfAborted();
  const worker=new Worker('/workbench/local-python.js');
  const source=[code,'import json','from planner.client.script import output_path',
    'rows = json.loads('+JSON.stringify(JSON.stringify(rows))+')',
    'output_path("report").write_text(json.dumps(next_population(rows), allow_nan=False))'].join('\n');
  return new Promise<Point[]>((resolve,reject)=>{
    const stop=()=>{worker.terminate();clearTimeout(timer);signal.removeEventListener('abort',cancel);};
    const cancel=()=>{stop();reject(signal.reason);};
    const timer=setTimeout(()=>{stop();reject(Error(diagnosticText('2079_UI_L1_ALGORITHM_TIMEOUT: Алгоритм не ответил за 60 секунд.')));},60000);
    signal.addEventListener('abort',cancel);
    worker.onerror=()=>{stop();reject(Error(diagnosticText('2105_UI_LOCAL_PYTHON_FAILED: Ошибка запуска Python в браузере.')));};
    worker.onmessage=({data})=>{
      stop();
      if(data?.error)return reject(Error(diagnosticText(String(data.error))));
      try{resolve(JSON.parse(data.report));}catch{reject(Error(diagnosticText('2089_UI_L1_RESPONSE_INVALID: Проверьте ответ next_population.')));}
    };
    worker.postMessage({runtime,source,path:'next_population.py',inputs:{}});
  });
}

export function PopulationRun({project,branch,revision,name,disabled,text,settings}:{
  project:string;branch:string;revision:string;name:string;disabled:boolean;text:string;
  settings:()=>Promise<{budget?:unknown;environment?:unknown}>;
}){
  const [results,set]=useState<Row[]>([]), [jobs,add]=useState<string[]>([]), [message,show]=useState('');
  const [running,mark]=useState(false), [limit,change]=useState(10), [fork,select]=useState('');
  const panel=useRef<HTMLDialogElement>(null),task=useRef<AbortController|null>(null);
  useEffect(()=>()=>{task.current?.abort();},[project,branch,revision]);
  const [verified,read]=useState<Workflow>();
  async function open(){
    panel.current?.showModal();
    read(undefined);show('Проверяю принятую программу…');
    try{
      const source=await request<Workflow>(branchUrl(project,branch)+'/workflow?'+new URLSearchParams({object_name:name,revision}));
      const search=acceptedSearch(source,text);
      if(source.revision!==revision||source.entity.name!==name||!search)
        throw Error(diagnosticText('2093_UI_L1_VARIANTS_REQUIRED: Примените вычисления и откройте принятый variants.py.'));
      change(Math.max(10,search.initial.length*(search.generations??1)));
      show('Вариантов в первом поколении — '+search.initial.length+'. Поколений — до '+(search.generations??1)+'.');
      read(source);
    }catch(error){show(String(error));}
  }
  async function start(){
    if(task.current||!verified||!acceptedSearch(verified,text)||verified.revision!==revision)return;
    const controller=new AbortController();
    task.current=controller;
    set([]);add([]);mark(true);show('Проверяю принятую программу…');select('');
    try{
      const source=verified;
      const options=await settings();
      const id='l1-'+requestId();
      select(id);show('Расчёт популяции…');
      await runSearch(source,{base:projectUrl(project),branch:id,signal:controller.signal,request,
        maxJobs:limit,advance:(code,rows)=>advance(code,rows,controller.signal),onJob:job=>add(old=>[...old,job]),onRow:row=>set(old=>[...old,row]),
        budget:options.budget,environment:options.environment});
      show('Поиск завершён.');
    }catch(error){show(controller.signal.aborted?'Новые задания не отправляются. Принятые остаются в очереди.':String(error));}
    finally{task.current=null;mark(false);}
  }
  return <>
    <button className="ide-icon" disabled={disabled&&!running} title="Запустить поиск L1" aria-label="Запустить поиск L1"
      onClick={()=>void open()}>L1</button>
    <dialog ref={panel} aria-label="Поиск L1" onCancel={()=>task.current?.abort()}
      style={{width:'min(640px,85vw)',maxHeight:'75vh',border:'1px solid #aac2d4',borderRadius:8}}>
      <h2>Поиск L1 · {name}</h2>
      <p>Для вариантов будет создана отдельная ветвь. Каждое задание запускает принятый граф на сервере.
        Функция next_population получает метрики в браузере. Оставьте это окно открытым до завершения.</p>
      <label>Лимит заданий за поиск <input type="number" min={1} value={limit} disabled={running}
        onChange={e=>change(e.target.valueAsNumber||0)}/></label>
      {running?<button onClick={()=>task.current?.abort()}>Остановить поиск</button>:
        <button disabled={disabled||!verified||limit<1||!Number.isSafeInteger(limit)} onClick={()=>void start()}>Поставить варианты в очередь</button>}
      <button onClick={()=>{task.current?.abort();panel.current?.close();}}>Закрыть</button>
      {fork&&<p>Ветвь {fork}</p>}
      <p aria-live="polite">{message}</p>
      {jobs.map(id=>{
        const row=results.find(result=>result.job_id===id);
        return <p key={id}>{id} · {row?'Поколение '+row.generation+' · '+row.status+' · '+JSON.stringify(row.values)+' → '+JSON.stringify(row.metrics):'В очереди'}</p>;
      })}
      {!!results.length&&<a download="population.json" href={'data:application/json;charset=utf-8,'+encodeURIComponent(JSON.stringify(results))}>
        Скачать варианты и метрики</a>}
    </dialog>
  </>;
}
