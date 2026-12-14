import {useEffect,useState} from 'react';
import {request} from '../../api.ts';
import {requestId} from '../../request-id.ts';

type Diff={local:string|null;incoming:string|null};
type Preview={request_id:string; files:Record<string,{conflict:boolean;changed:boolean;deleted:boolean}>};
export default function Merge({base,version,target,graph,refresh,disabled}:{
  base:string;version:number;target:string;graph:string;refresh:()=>Promise<void>;disabled:boolean;
}) {
  const [preview,setPreview]=useState<Preview>(),[error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const [conflicts,setConflicts]=useState<Record<string,Diff>>({});
  const [resolutions,resolve]=useState<Record<string,string|null>>({});
  useEffect(()=>{
    if(disabled||!graph||preview||error)return;
    const timer=setTimeout(()=>void merge(true),300);
    return ()=>clearTimeout(timer);
  },[disabled,graph,preview,error]);
  async function merge(automatic=false){
    setBusy(true);setError('');
    try{
      if(!preview) {
        const value=await request<Preview>(base+'/merges',{version,target_revision:target,target_graph:graph},requestId());
        if(automatic && Object.values(value.files).every(f=>!f.conflict&&!f.deleted)){
          await request(base+'/merges/'+value.request_id+'/apply',{version,resolutions:{}},requestId());
          await refresh();
          return;
        }
        const diff:Record<string,Diff>={};
        for(const [path,f] of Object.entries(value.files)) if(f.conflict)
          diff[path]=await request<Diff>(base+'/merges/'+value.request_id+'/file?'+new URLSearchParams({path}));
        setConflicts(diff);setPreview(value);
      }else{
        await request(base+'/merges/'+preview.request_id+'/apply',{version,resolutions},requestId());
        await refresh();
      }
    }catch(e){setError(String(e));}finally{setBusy(false);}
  }
  return <section className="editor-merge">
    Проект изменился. {busy?'Сравниваем файлы…':disabled?'Сначала сохраните свои правки.':'Сверьте исходники с конструктором.'}
    {preview && <p>Изменятся файлы {Object.keys(preview.files).filter(p=>preview.files[p].changed).join(', ')||'только в основе проекта'}.</p>}
    {Object.entries(conflicts).map(([path,diff])=><fieldset key={path}><legend>{path}</legend>
      {(['local','incoming'] as const).map(key=><label key={key}>
        <input type="radio" name={path} onChange={()=>resolve({...resolutions,[path]:diff[key]})}/>
        {key==='local'?'Мой файл':'Из конструктора'}<pre>{diff[key]??'Удалить файл'}</pre></label>)}</fieldset>)}
    <button disabled={busy||disabled||Object.keys(conflicts).some(p=>!(p in resolutions))} onClick={()=>void merge()}>
      {preview?'Объединить файлы':'Сравнить с проектом'}</button>
    {error && <p role="alert">{error}</p>}
  </section>;
}
