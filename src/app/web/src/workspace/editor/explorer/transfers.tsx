import {useRef,useState,type DragEvent} from 'react';
import {useQueryClient} from '@tanstack/react-query';
import Upload from 'lucide-react/icons/upload';
import {request,uploadInput} from '../../../api.ts';
import {diagnosticText,downloadText} from '../../../presentation.ts';
import {Tool} from '../actions.tsx';
import {filename} from './tree.ts';
import {inspectFiles,importIssue,type Incoming} from './imports.ts';

export function useTransfers({project,base,head,files,changes,emptyProgram,canUpload,disabled,add,notify}:{
  project:string; base:string; head:string; files:Record<string,unknown>; changes:Record<string,string|null>;
  emptyProgram?:boolean; canUpload:boolean; disabled:boolean; add:(texts:Record<string,string>)=>void; notify:(message:string)=>void;
}){
  const queries=useQueryClient();
  const chooser=useRef<HTMLInputElement>(null), dialog=useRef<HTMLDialogElement>(null);
  const [rows,setRows]=useState<Incoming[]>([]), [error,setError]=useState('');
  const [busy,setBusy]=useState(false), [drag,highlight]=useState(false);
  const sizes:Record<string,number>={};
  if(rows.length){
    for(const [name,info] of Object.entries(files))sizes[name]=(info as {bytes:number}).bytes;
    // Only the server's untouched starter file can give way to an imported main.py.
    if(emptyProgram && rows.some(row=>!row.shared && row.path==='main.py'))delete sizes['main.py'];
    for(const [name,text] of Object.entries(changes)){
      if(text===null)delete sizes[name];else sizes[name]=new TextEncoder().encode(text).length;
    }
  }
  const issue=importIssue(rows,sizes,canUpload);
  async function begin(selected:File[],folder='',shared=false){
    if(!selected.length||busy||disabled)return;
    setError('');setRows([]);setBusy(true);dialog.current?.showModal();
    try{setRows(await inspectFiles(selected,folder,shared));}
    catch{setError(diagnosticText('1986_UI_FILE_READ_FAILED: Не удалось прочитать файл. Перетащите отдельные файлы ещё раз.'));}
    finally{setBusy(false);}
  }
  async function accept(){
    if(issue||busy||disabled)return;
    setBusy(true);setError('');
    const texts:Record<string,string>={}, saved:string[]=[];
    try{
      for (const [i,row] of rows.entries()){
        if(!row.shared){texts[row.path]=row.text!;continue;}
        const name=row.saved??(await uploadInput(project,row.file,row.path)).filename;
        setRows(list=>list.map((r,j)=>i===j?{...r,saved:name}:r));
        saved.push(name);
      }
      add(texts);
      if(saved.length)notify('В данных проекта · '+saved.join(', '));
      dialog.current?.close();
    }catch(error){setError(error instanceof Error?error.message:String(error));}
    finally{
      if(saved.length)for(const key of ['project-inputs','script-files'])void queries.invalidateQueries({queryKey:[key,project]});
      setBusy(false);
    }
  }
  async function download(path:string){
    try{
      const text=changes[path]??(await request<{text:string}>(base+'/file?'+new URLSearchParams({path,revision:head}))).text;
      downloadText(filename(path),text);
    }catch(error){notify(error instanceof Error?error.message:String(error));}
  }
  const drop={
    'data-import':drag,
    onDragOverCapture(event:DragEvent){
      if(!event.dataTransfer.types.includes('Files'))return;
      event.preventDefault();event.stopPropagation();
      event.dataTransfer.dropEffect=disabled||busy?'none':'copy';
      highlight(!disabled&&!busy);
    },
    onDragLeaveCapture(event:DragEvent){
      if(!event.currentTarget.contains(event.relatedTarget as Node|null))highlight(false);
    },
    onDropCapture(event:DragEvent){
      if(!event.dataTransfer.types.includes('Files'))return;
      event.preventDefault();event.stopPropagation();highlight(false);
      const target=event.target as HTMLElement;
      void begin(Array.from(event.dataTransfer.files),target.closest<HTMLElement>('[data-folder]')?.dataset.folder,
        !!target.closest('.ide-data-body,.ide-data-heading'));
    }
  };
  const upload=<Tool label="Загрузить файлы" icon={Upload} disabled={disabled||busy}
    onClick={()=>chooser.current?.click()}/>;
  const modal=<>
    <input type="file" multiple hidden ref={chooser} onChange={event=>{
      void begin(Array.from(event.target.files??[]));event.target.value='';
    }}/>
    <dialog ref={dialog} className="ide-import" aria-label="Добавить файлы" onCancel={event=>{if(busy)event.preventDefault();}}
      onClose={()=>setRows([])}>
      <h2>Добавить файлы</h2>
      <p>Текст в IDE откроется как личный черновик. Данные проекта сразу станут доступны участникам с правом чтения.</p>
      {rows.map(({file,path,text,shared,saved},i)=><div className="ide-import-row" key={i}>
        <span>{file.name} · {file.size.toLocaleString('ru-RU')} Б</span>
        {saved?<strong>В данных проекта · {saved}</strong>:<>
          <input aria-label={'Путь для '+file.name} disabled={busy} value={path}
            onChange={e=>setRows(rows.map((r,j)=>i===j?{...r,path:e.target.value}:r))}/>
          <select aria-label={'Куда добавить '+file.name} disabled={busy||text===undefined||!canUpload} value={shared?'data':'text'}
            onChange={e=>setRows(rows.map((r,j)=>i===j?{...r,shared:e.target.value==='data'}:r))}>
            <option value="text">Файлы IDE</option><option value="data">Данные проекта</option>
          </select>
        </>}
      </div>)}
      {(issue||error)&&<p role="alert">{issue||error}</p>}
      <button disabled={busy} onClick={()=>dialog.current?.close()}>Закрыть</button>
      <button disabled={!rows.length||busy||disabled||!!issue} onClick={()=>void accept()}>{busy?'Загрузка…':'Добавить в проект'}</button>
    </dialog>
  </>;
  return {drop,upload,modal,download};
}
