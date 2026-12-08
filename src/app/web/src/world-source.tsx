import {useEffect, useRef, useState} from 'react';
import {request, type Entity} from './api.ts';
import type {World} from './world.ts';

type Preview = {source_text:string; needs_inputs:boolean; physical_inputs:unknown};
type Parsed = {world:World; models:Record<string,Entity>};

function download(name:string, value:string) {
  const url=URL.createObjectURL(new Blob([value],{type:'text/plain;charset=utf-8'}));
  const link=document.createElement('a');
  link.href=url;
  link.download=name;
  link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}

export default function WorldSource({base, revision, world, saveModel, update, nextName}:
  {base:string; revision:string; world:World; nextName:(name:string)=>string;
   saveModel:(entity:Entity,origin:string,revision:string)=>Promise<{revision:string}>;
   update?: (world:World)=>World}) {
  const [preview,setPreview]=useState<Preview|null>(null);
  const [text,setText]=useState('');
  const [dirty,setDirty]=useState(false);
  const [saving,setSaving]=useState(false);
  const [error,setError]=useState('');
  const editing=useRef(false);
  const editBase=useRef<{world:World; revision:string}|null>(null);
  const applied=useRef<{world:string;source:string}|null>(null);
  const generation=useRef(0);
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
    if(!update || !preview || saving)return;
    if(editBase.current?.world!==world || editBase.current?.revision!==revision){
      setError('Доска изменилась во время ввода. Скачайте свой текст, верните код с доски и перенесите правку.');
      return;
    }
    const id=generation.current;
    setSaving(true);
    try {
      const result=await request<Parsed>(base+'/world-preview',{revision,entity:world,source_text:text});
      if(generation.current!==id)throw Error('Мир изменился во время чтения. Проверьте текст и повторите.');
      const changed=result.world;
      let current=revision;
      for(const [name,model] of Object.entries(result.models)) {
        const copy=nextName(name);
        current=(await saveModel({...model,name:copy},name,current)).revision;
        for(const binding of changed.data.model_bindings ?? [])if(binding.input_ref===name)binding.input_ref=copy;
        for(const component of changed.data.components)if(component.input_ref===name)component.input_ref=copy;
      }
      const draft=update(changed);
      applied.current={world:draft.name,source:text};
      editing.current=false;
      sessionStorage.setItem(base+'/world-source/'+draft.name,text);
      setDirty(false);
      setError('');
    } catch(reason){setError(String(reason));}
    finally{setSaving(false);}
  }
  return <section className="graph-source" aria-label="Исходник мира">
    <textarea aria-label="Код мира на Python" rows={12} value={text} readOnly={!update || saving || !preview}
      onChange={event=>{
        if(!editing.current)editBase.current={world,revision};
        editing.current=true;setDirty(true);setText(event.target.value);
      }}/>
    {update && <button disabled={!dirty || saving} onClick={()=>void apply()}>Применить к миру</button>}
    {dirty && <button disabled={saving} onClick={()=>{editing.current=false;setDirty(false);setText(preview?.source_text ?? '');setError('');}}>Вернуть код с доски</button>}
    <button disabled={!preview} onClick={()=>download('world.py',text)}>Скачать Python</button>
    {preview?.needs_inputs && <button onClick={()=>download('physical_inputs.json',JSON.stringify(preview.physical_inputs,null,2))}>Скачать физические входы</button>}
    {error && <p role="alert">{error}</p>}
  </section>;
}
