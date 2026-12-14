import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { basicSetup, EditorView } from 'codemirror';
import { EditorState } from '@codemirror/state';
import { python } from '@codemirror/lang-python';
import { ApiError, projectUrl, request, type Branch } from '../api.ts';
import { requestId } from '../request-id.ts';
import Runs, {configuration} from './editor/runs.tsx';
import History from './editor/history.tsx';
import {inputFilename} from '../presentation.ts';
import Merge from './editor/merge.tsx';
import {useBoard} from './editor/preview.ts';
import './browser-editor.css';

export type Workspace = {
  id: string; version: number; base_revision: string; head_commit: string; graph_name: string;
  files: Record<string, unknown>; project_manifest:string|null;
};
type Files = Record<string, string|null>;
type Validated = { entity: { name: string }; bindings: Record<string,string> };
type Mutation = { operation: 'files' | 'apply'; body: object; key: string };

type Point = {line:number;character:number};
type Selection = {workspace_id:string;file:string;code_commit:string;range:{start:Point;end:Point}};
function PythonFile({path,initial,edit,editor,selection,line}:{
  path:string;initial:string;edit:(text:string)=>void;editor:{current:EditorView|null};selection?:Selection;line?:number;
}) {
  const parent = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const nonce = document.querySelector<HTMLMetaElement>('meta[name="aps-style-nonce"]')?.content;
    const view = new EditorView({
      parent: parent.current!, doc: initial,
      extensions: [
        ...(nonce ? [EditorView.cspNonce.of(nonce)] : []),
        basicSetup, ...(path.endsWith('.py')?[python()]:[]),
        EditorState.lineSeparator.of(initial.includes('\r\n') ? '\r\n' : '\n'),
        EditorView.contentAttributes.of({'aria-label':path}),
        EditorView.updateListener.of(update => { if (update.docChanged) edit(update.state.sliceDoc()); }),
      ],
    });
    editor.current=view;
    if(line!==undefined)view.dispatch({selection:{anchor:view.state.doc.line(Math.min(line+1,view.state.doc.lines)).from},scrollIntoView:true});
    return () => {editor.current=null;view.destroy();};
  }, []); // Remount only for a different file or Git commit. Keep the selection during edits.
  useLayoutEffect(()=>{
    const view=editor.current;
    if(!view||!selection||selection.file!==path)return;
    const offset=(point:Point)=>view.state.doc.line(point.line+1).from+point.character;
    view.dispatch({selection:{anchor:offset(selection.range.start),head:offset(selection.range.end)},scrollIntoView:true});
    view.focus();
  },[selection]);
  return <div ref={parent} className="browser-editor" />;
}

export default function BrowserEditor({ project, branch, initial, onClose }: {
  project: string; branch: Branch; initial: Workspace; onClose: () => void;
}) {
  const queries = useQueryClient();
  const base = projectUrl(project) + '/workspaces/' + initial.id;
  const draftKey = ['editor-draft', base];
  const [restored] = useState(() => queries.getQueryData<{workspace:Workspace; changes:Files}>(draftKey));
  const [workspace,setWorkspace] = useState(restored?.workspace ?? initial);
  const [changes,setChanges] = useState<Files>(restored?.changes ?? {});
  const {version, base_revision, graph_name, head_commit} = workspace;
  const paths = Object.keys({...workspace.files,...changes}).filter(p=>changes[p]!==null);
  const editor=useRef<EditorView|null>(null);
  const [selection,select]=useState<Selection>();
  const [history,setHistory]=useState(false);
  const [panel,setPanel]=useState(false);
  const [ignored,ignore]=useState(0);
  const [path,setPath] = useState(paths.find(p=>p in changes) ?? (paths.includes('main.py') ? 'main.py' : paths[0]));
  const [busy,setBusy] = useState(false), [error,setError] = useState(''), [status,setStatus] = useState('');
  const [validated,setValidated] = useState<Validated|null>(null);
  const [pending,setPending] = useState<Mutation|null>(null);
  const dirty = Object.keys(changes).length > 0;
  const stale = base_revision !== branch.revision;
  const editable = branch.access.capabilities.includes('edit');
  const file = useQuery({queryKey:['editor-file',base,head_commit,path], enabled:!!path && path in workspace.files, gcTime:0,
    staleTime:Infinity, queryFn:()=>request<{text:string;sha256:string}>(base+'/file?'+new URLSearchParams({path,revision:head_commit}))});

  useEffect(() => {
    if (!dirty) { queries.removeQueries({queryKey:draftKey}); return; }
    // Keep unsaved edits within this session when visiting the constructor or documentation.
    queries.setQueryData(draftKey,{workspace,changes});
    const warn = (event:BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = true; };
    window.addEventListener('beforeunload',warn);
    return () => window.removeEventListener('beforeunload',warn);
  },[workspace,changes]);

  const [client] = useState(requestId), seq = useRef(0), previewed = useRef(false);
  const board=useBoard(base,workspace,client,!stale&&editable);
  const proposal=board && ignored!==board.cursor ? board.files : undefined;
  const incoming=proposal && Object.keys(proposal);
  const showBoard=proposal?.[path]!==undefined && !(path in changes);
  const [manifest,setManifest]=useState<string[]>([]);
  useEffect(()=>{
    setManifest([]);
    if(!workspace.project_manifest)return;
    let active=true;
    void configuration(base,workspace,workspace.project_manifest).then(data=>{
      const declared=JSON.stringify(data);
      if(active)setManifest(Object.keys(workspace.files).filter(p=>p.endsWith('.py')&&declared.includes(p)));
    }).catch(()=>{});
    return ()=>{active=false;};
  },[workspace]);
  useEffect(() => {
    const edits=Object.fromEntries(Object.entries(changes).filter(([p,v])=>v!==null&&(manifest.includes(p)||p==='workflow.py')));
    const publish=Object.keys(edits).length>0;
    if (!graph_name || stale || !editable || !publish && !previewed.current) return;
    let active = true;
    const timer = setTimeout(() => {
      previewed.current = publish;
      void request<{status:string}>(base+'/live-preview',{
        graph_name, base_revision, head_commit, side:'editor', client_id:client, seq:++seq.current,
        ...(publish ? {files:edits} : {clear:true}),
      }).then(reply => {
        if (active && reply.status==='incomplete') setStatus('Завершите ввод для предпросмотра на доске.');
      }).catch(() => { if (active) setStatus('Предпросмотр недоступен. Проверьте код перед применением.'); });
    },220);
    return () => { active=false; clearTimeout(timer); };
  },[changes,workspace,stale,editable,manifest]);
  useEffect(() => () => {
    if (!previewed.current) return;
    previewed.current=false;
    void request(base+'/live-preview',{graph_name, base_revision, head_commit, side:'editor',
      client_id:client, seq:++seq.current, clear:true}).catch(()=>{});
  },[workspace]);

  useEffect(()=>{
    function sketch(event:Event){
      if((event as CustomEvent).detail!==workspace.id)return;
      if(dirty||busy){setError('Сохраните изменения и перечитайте файлы эскиза.');return;}
      void refresh().then(()=>setPath('sketch/world.py')).catch(reason=>setError(String(reason)));
    }
    function show(event:Event){
      const value=(event as CustomEvent<Selection>).detail;
      if(value.workspace_id!==workspace.id)return;
      if(value.code_commit!==head_commit||value.file in changes||proposal?.[value.file]){
        setError('Сверьте файл с сохранённым кодом перед переходом.');return;
      }
      setPath(value.file);select(value);
    }
    window.addEventListener('aps-sketch',sketch);window.addEventListener('aps-selection',show);
    return ()=>{window.removeEventListener('aps-sketch',sketch);window.removeEventListener('aps-selection',show);};
  });
  async function share(){
    const view=editor.current;
    const span=view?.state.selection.main;
    if(!view||!span||span.empty){setError('Выделите фрагмент кода.');return;}
    const point=(pos:number)=>{
      const line=view.state.doc.lineAt(pos);
      return {line:line.number-1,character:pos-line.from};
    };
    try{
      await request(base+'/selection',{version,base_revision,path,sha256:file.data!.sha256,
        range:{start:point(span.from),end:point(span.to)}},requestId());
      setStatus('Выделение доступно помощнику проекта.');setError('');
    }catch(reason){setError(String(reason));}
  }
  function draft(next:Files) {
    select(undefined);setChanges(next);setStatus('');setValidated(null);setError('');
  }
  function create(name:string,content:string) {
    if(name in workspace.files||name in changes) {
      let i=2;
      while(paths.includes(name.replace('.py',String(i)+'.py'))) i++;
      name=name.replace('.py',String(i)+'.py');
    }
    draft({...changes,[name]:content});setPath(name);
  }
  function newFile(){
    const name=window.prompt('Имя файла в проекте','script.py')?.trim();
    if(!name)return;
    if(name in workspace.files||name in changes||name.split('/').some(part=>['','.','..','.aps','.git'].includes(part))){
      setError('Выберите свободное имя в папке проекта.');return;
    }
    create(name,'');
  }
  function remove(){
    if(!window.confirm('Удалить '+path+' при следующем сохранении?'))return;
    const next={...changes};
    if(path in workspace.files)next[path]=null;else delete next[path];
    draft(next);setPath(paths.find(p=>p!==path)!);
  }
  async function refresh(){
    const latest=await request<Workspace>(base);
    select(undefined);setWorkspace(latest);setValidated(null);setStatus('');
    if(!(path in latest.files))setPath(Object.keys(latest.files)[0]);
    await queries.invalidateQueries({queryKey:['branch',project,branch.branch_id]});
  }
  useEffect(()=>{
    function save(event:KeyboardEvent){
      if(!(event.ctrlKey||event.metaKey)||event.key.toLowerCase()!=='s')return;
      event.preventDefault();
      if(dirty&&!busy&&editable&&!pending)void run('files');
    }
    window.addEventListener('keydown',save);
    return ()=>window.removeEventListener('keydown',save);
  });
  function edit(text:string) {
    select(undefined);
    if(showBoard)ignore(board!.cursor);
    setChanges(previous => {
      const updated = {...previous};
      if (text===file.data?.text) delete updated[path];
      else updated[path]=text;
      return updated;
    });
    setValidated(null); setStatus(''); setError('');
  }
  async function run(operation:'files'|'validate'|'apply') {
    if (busy) return;
    setBusy(true); setError(''); setStatus('');
    try {
      if (operation==='validate') {
        const validation = await request<Validated>(base+'/validate',{version,base_revision,bindings:workspace.project_manifest?{}:await configuration(base,workspace,'bindings.json')});
        setValidated(validation);
        setStatus('Проверка пройдена. Можно применить вычисления.');
        return;
      }
      const action = pending ?? {operation, key:requestId(), body:operation==='files' ? {version,changes} :
        {version,base_revision,graph_name:validated!.entity.name,bindings:validated!.bindings}};
      setPending(action);
      await request(base+'/'+action.operation,action.body,action.key);
      const latest = await request<Workspace>(base);
      select(undefined);setWorkspace(latest); setPending(null); setValidated(null); setChanges({});
      if (operation==='apply') {
        await queries.invalidateQueries({queryKey:['branch',project,branch.branch_id]});
        setStatus('Изменения применены. Можно запустить расчёт.');
      } else setStatus('Файлы сохранены в личном Git. Проверьте код и примените вычисления.');
    } catch (reason) {
      if (reason instanceof ApiError && reason.status<500) setPending(null);
      setError(reason instanceof ApiError && reason.status===409
        ? 'Файлы или проект изменились в другом окне. Скопируйте свои правки и откройте редактор заново.'
        : reason instanceof Error ? reason.message : String(reason));
    } finally { setBusy(false); }
  }
  function close() {
    if (dirty && !window.confirm('Перечитать файлы и отбросить несохранённые изменения?')) return;
    queries.removeQueries({queryKey:draftKey});
    onClose();
  }
  return <>
    <div className="hosted-ide-toolbar">
      <strong>Python</strong>
      <select aria-label="Файл Python" value={path} disabled={busy} onChange={event=>setPath(event.target.value)}>
        {paths.map(name=><option key={name} value={name}>{inputFilename(name)}{name in changes?' *':''}</option>)}
      </select>
      <button disabled={busy||!!pending} onClick={newFile}>Новый файл</button>
      <button disabled={busy||!!pending||paths.length<2} onClick={remove}>Удалить файл</button>
      {pending ? <button disabled={busy} onClick={()=>void run(pending.operation)}>Повторить запрос</button> : <>
        <button disabled={busy||!editable||!dirty} onClick={()=>void run('files')}>Сохранить файлы</button>
        <button disabled={busy||dirty||stale} onClick={()=>void run('validate')}>Проверить код</button>
        <button disabled={busy||!editable||!validated||dirty||stale} onClick={()=>void run('apply')}>Применить вычисления</button>
      </>}
      <button disabled={busy||!!pending} aria-pressed={panel} onClick={()=>setPanel(!panel)}>Расчёты и анализ</button>
      <button disabled={busy||!!pending} onClick={close}>Перечитать файлы</button>
    </div>
    <div className="editor-secondary">
      <button disabled={busy||dirty||!!pending} aria-pressed={history} onClick={()=>setHistory(!history)}>История Git</button>
      <button disabled={busy||dirty||!file.data||showBoard||stale} onClick={()=>void share()}>Передать выделение</button>
      <a href={base+'/archive'}>Скачать проект</a>
    </div>
    {history && !dirty && <History key={head_commit} base={base} head={head_commit} restore={(p,text)=>{
      setHistory(false);setPath(p);draft({[p]:text});
    }}/>}
    <div role="status">{busy?'Запрос к серверу…':status||(dirty?'Есть несохранённые изменения. Запишите их в личный Git.':'Ctrl+S сохраняет файлы в личном Git.')}</div>
    {stale && <Merge key={version+branch.revision} base={base} version={version} target={branch.revision}
      graph={branch.active_workflow??graph_name} refresh={refresh} disabled={busy||dirty||!!pending}/>}
    {(error||file.error) && <p role="alert">{error||file.error?.message}</p>}
    {board?.message && <p>{board.message}</p>}
    {incoming && incoming.length>0 && <div className="editor-proposal">Предпросмотр из конструктора
      {incoming.map(p=><button key={p} onClick={()=>setPath(p)}>{p}</button>)}
      <button disabled={busy||incoming.some(p=>p in changes)} onClick={()=>{draft({...changes,...proposal});ignore(board!.cursor);}}>Принять с доски</button>
      <button onClick={()=>ignore(board!.cursor)}>Скрыть</button>
      {incoming.some(p=>p in changes)&&'Сохраните местные изменения перед объединением.'}</div>}
    <div className={'editor-layout'+(panel?' with-runs':'')} inert={busy||!!pending||!editable}>
      <div>{(file.data||path in changes) && <PythonFile key={head_commit+path+(showBoard?board!.cursor:'')} path={path}
        editor={editor} selection={selection} line={showBoard?board?.line_changes?.[path]?.[0]?.[2]:undefined}
        initial={showBoard?proposal![path]:changes[path]??file.data?.text??''} edit={edit} />}</div>
      {panel && <Runs base={base} workspace={workspace} project={project} path={path}
        blocked={dirty||stale||!branch.access.capabilities.includes('run')} lock={setBusy} refresh={refresh} create={create}/>}
    </div>
  </>;
}
