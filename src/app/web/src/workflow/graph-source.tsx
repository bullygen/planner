import {useEffect, useState} from 'react';
import {request} from '../api.ts';
import type {Pipeline} from './graph.ts';

export default function GraphSource({base, revision, pipeline, bindings, origin, selected}:
  {base:string; revision:string; pipeline:Pipeline; bindings:Record<string,string>; origin:string|null; selected:string|null}) {
  type Preview={source_text:string; source_map:Record<string,{start:number[];end:number[]}>};
  const [preview,setPreview]=useState<Preview|null>(null);
  const [error,setError]=useState('');
  useEffect(()=>{
    let current=true;
    setPreview(null); setError('');
    const timer=setTimeout(()=>{
      const names=Object.fromEntries(Object.entries(bindings).map(([key,value])=>[key,value || key]));
      void request<Preview>(base+'/workflow-preview',{revision,entity:pipeline,bindings:names,source_origin:origin})
        .then(value=>{if(current)setPreview(value);}).catch(reason=>{if(current)setError(String(reason));});
    },180);
    return ()=>{current=false;clearTimeout(timer);};
  },[base,revision,pipeline,bindings,origin]);
  const span=selected && preview?.source_map[selected];
  const ranges=span ? [span] : Object.values(preview?.source_map ?? {});
  const text=preview && ranges.length ? preview.source_text.split(/\r?\n/)
    .slice(Math.min(...ranges.map(row=>row.start[0]))-1,Math.max(...ranges.map(row=>row.end[0]))).join('\n') : '';

  return <section className="graph-source" aria-label="Исходник черновика" aria-live="polite">
    {error ? <p role="alert">{error}</p> : text ? <pre>{text}</pre> : <p>Подготовка исходника…</p>}
  </section>;
}
