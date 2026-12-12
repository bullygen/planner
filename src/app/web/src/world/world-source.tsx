import {downloadText} from '../presentation.ts';
import {useEffect, useRef, useState} from 'react';
import {request, type Entity} from '../api.ts';
import type {World} from './world.ts';

type Preview = {source_text:string; needs_inputs:boolean; physical_inputs:unknown};
export type PhysicalChanges = {world:World; models:Record<string,Entity>};
export type ApplyPhysical = (change:PhysicalChanges,revision:string)=>Promise<World>;

export default function WorldSource({base, revision, world, applyPhysical, peer=false, sources, onDraft}:
  {base:string; revision:string; world:World; applyPhysical?:ApplyPhysical;peer?:boolean;sources?:Record<string,string>;onDraft?:(dirty:boolean)=>void}) {
  const [preview,setPreview]=useState<Preview|null>(null);
  const [text,setText]=useState('');
  const [dirty,setDirty]=useState(false);
  const [saving,setSaving]=useState(false);
  const [error,setError]=useState('');
  const [picked,setPicked]=useState('');
  const files=Object.keys(sources??{});
  const file=files.includes(picked)?picked:files[0];
  const editing=useRef(false);
  const editBase=useRef<{world:World; revision:string}|null>(null);
  const applied=useRef<{world:string;source:string}|null>(null);
  const generation=useRef(0);
  useEffect(()=>{onDraft?.(dirty);},[dirty,onDraft]);
  useEffect(()=>()=>onDraft?.(false),[onDraft]);
  useEffect(()=>{
    const id=++generation.current;
    const timer=setTimeout(()=>{
      const key=base+'/world-source/'+world.name;
      const previous=applied.current?.world===world.name ? applied.current.source : sessionStorage.getItem(key);
      void request<Preview>(base+'/world-preview',{revision,entity:world,previous_source:previous}).then(result=>{
        if(id!==generation.current)return;
        setPreview(result);
        if(!editing.current){setText(result.source_text);setError('');}
      }).catch(reason=>{if(id===generation.current)setError(String(reason));});
    },180);
    return ()=>{++generation.current;clearTimeout(timer);};
  },[base,revision,world]);
  async function apply() {
    if(!applyPhysical || !preview || saving)return;
    if(editBase.current?.world!==world || editBase.current?.revision!==revision){
      setError('Доска изменилась во время ввода. Скачайте свой текст, верните код с доски и перенесите правку.');
      return;
    }
    const id=generation.current;
    setSaving(true);
    try {
      const result=await request<PhysicalChanges>(base+'/world-preview',{revision,entity:world,source_text:text});
      if(generation.current!==id)throw Error('Мир изменился во время чтения. Проверьте текст и повторите.');
      const draft=await applyPhysical(result,revision);
      applied.current={world:draft.name,source:text};
      editing.current=false;
      sessionStorage.setItem(base+'/world-source/'+draft.name,text);
      setDirty(false);
      setError('');
    } catch(reason){setError(String(reason));}
    finally{setSaving(false);}
  }
  return <section className="graph-source" aria-label="Исходник мира">
    {peer && files.length>1 && <label>Файл модели в IDE<select value={file} onChange={event=>setPicked(event.target.value)}>{files.map(path=><option key={path}>{path}</option>)}</select></label>}
    <textarea aria-label="Код мира на Python" rows={12} value={sources?.[file]??text} readOnly={peer || !applyPhysical || saving || !preview}
      onChange={event=>{
        if(!editing.current)editBase.current={world,revision};
        editing.current=true;setDirty(true);setText(event.target.value);
      }}/>
    {applyPhysical && <button disabled={!dirty || saving} onClick={()=>void apply()}>Применить к миру</button>}
    {dirty && !peer && <button disabled={saving} onClick={()=>{editing.current=false;setDirty(false);setText(preview?.source_text ?? '');setError('');}}>Вернуть код с доски</button>}
    {!peer && <button disabled={!preview} onClick={()=>downloadText('world.py',text)}>Скачать Python</button>}
    {!peer && preview?.needs_inputs && <button onClick={()=>downloadText('physical_inputs.json',JSON.stringify(preview.physical_inputs,null,2))}>Скачать физические входы</button>}
    {error && <p role="alert">{error}</p>}
  </section>;
}
