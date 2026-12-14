import {useEffect,useRef,useState} from 'react';
import {request} from '../../api.ts';
import {shownJson} from '../../presentation.ts';
import {analysis,validInputName,type Input} from './analysis.ts';

type Reply={output:string;report?:string;preview?:string;error?:string};
type Run=Reply & {path:string;running:boolean};
const assets=new Map<string,Promise<ArrayBuffer>>();
function asset(name:string){
  if(!assets.has(name))assets.set(name,fetch('/workbench/'+name).then(response=>{
    if(!response.ok)throw Error('Не удалось загрузить Python. Проверьте установку APS.');
    return response.arrayBuffer();
  }).catch(error=>{assets.delete(name);throw error;}));
  return assets.get(name)!;
}

export function useLocalPython(base:string){
  const [last,set]=useState<Run>();
  // Reuse only the last set of immutable job outputs in this open workspace.
  const snapshot=useRef<{key:string;data:unknown}|null>(null);
  const task=useRef<AbortController|null>(null);
  useEffect(()=>()=>{task.current?.abort();},[]);
  const stop=()=>{
    task.current?.abort();
    task.current=null;
    set(old=>old && {...old,output:'Остановлено',running:false});
  };
  async function run(path:string,source:string,chosen:Record<string,Input>){
    if(task.current)return;
    const controller=new AbortController();
    task.current=controller;
    set({path,running:true,output:'Подготовка Python…'});
    let worker:Worker|undefined;
    function finish(reply:Reply){
      if(controller.signal.aborted)return;
      controller.abort();
      task.current=null;
      set({...reply,path,running:false});
    }
    const timer=setTimeout(()=>finish({output:'',error:'Локальный расчёт остановлен через 60 с. Для долгой работы выберите сервер.'}),60000);
    controller.signal.onabort=()=>{clearTimeout(timer);worker?.terminate();};
    try {
      if(!Object.keys(chosen).every(validInputName))throw Error('Проверьте имена входов.');
      const {inputs,results}=analysis(path,chosen,0);
      const files=['pyodide.asm.wasm','python_stdlib.zip','pyodide-lock.json','numpy.whl'];
      const sources=Object.values(chosen);
      const key=sources.length && sources.every(item=>'job_id' in item.source)
        ? JSON.stringify([base,results]) : null;
      const selection=key && snapshot.current?.key===key ? snapshot.current.data :
        sources.length ? request(base+'/local-inputs',{inputs,results}) : {};
      const [data,runtime]=await Promise.all([
        selection,
        Promise.all(files.map(async name=>[name,await asset(name)])),
      ]);
      if(controller.signal.aborted)return;
      snapshot.current=key?{key,data}:null;
      worker=new Worker('/workbench/local-python.js');
      worker.onerror=()=>finish({output:'',error:'Не удалось запустить Python в браузере.'});
      worker.onmessage=({data})=>{
        if(typeof data?.output!=='string' || (data.report!=null && typeof data.report!=='string')
            || (data.error!=null && typeof data.error!=='string'))return;
        try {
          const preview=data.report && shownJson(JSON.parse(data.report));
          finish({output:data.output,error:data.error,report:data.report,preview});
        }catch{finish({output:data.output,error:'Не удалось показать отчёт JSON.'});}
      };
      set({path,running:true,output:'Выполняется в браузере…'});
      worker.postMessage({runtime:Object.fromEntries(runtime),source,path,inputs:data});
    }catch(error){finish({output:'',error:error instanceof Error?error.message:String(error)});}
  }
  return {last,run,stop,clear:()=>{snapshot.current=null;}};
}
