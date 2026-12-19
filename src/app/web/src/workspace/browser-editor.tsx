import {GitHistory} from '../projects/git-history.ts';
import { useContext, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { basicSetup, EditorView } from 'codemirror';
import { EditorState } from '@codemirror/state';
import FoldVertical from 'lucide-react/icons/fold-vertical';
import { foldAll, foldCode, unfoldAll, unfoldCode } from '@codemirror/language';
import { fileLanguage, foldLevel } from './editor/folding.ts';
import { ApiError, projectUrl, request, type Branch } from '../api.ts';
import { requestId } from '../request-id.ts';
import {useRuns,configuration} from './editor/runs.tsx';
import History from './editor/history.tsx';
import {Save, FileCheck2, GitPullRequestArrow, Archive, History as HistoryIcon, TextSelect, FilePlus2,
  RefreshCw, X, Database, ChevronRight, ChevronDown, Circle, Check, RotateCw, PanelLeft} from './editor/icons.ts';
import Tree from './editor/explorer/tree.tsx';
import {useTransfers} from './editor/explorer/transfers.tsx';
import Inputs from './editor/inputs.tsx';
import {example, inputCall, type Input} from './editor/analysis.ts';
import {linkFile,setLinks,insertion,serialize,type Links} from './editor/links.ts';
import {Tool,FileIcon} from './editor/actions.tsx';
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
type Buffers=Map<string,{state:EditorState;top:number;left:number}>;
function PythonFile({path,initial,edit,editor,selection,line,buffers}:{
  buffers:Buffers;
  path:string;initial:string;edit:(text:string)=>void;editor:{current:EditorView|null};selection?:Selection;line?:number;
}) {
  const parent = useRef<HTMLDivElement>(null);
  const onEdit=useRef(edit);
  onEdit.current=edit;
  useLayoutEffect(() => {
    const nonce = document.querySelector<HTMLMetaElement>('meta[name="aps-style-nonce"]')?.content;
    const previous=buffers.get(path);
    const saved=previous?.state.sliceDoc()===initial ? previous : undefined;
    const view = new EditorView({
      state:saved?.state,
      dispatchTransactions(transactions, target){
        target.update(transactions);
        if(transactions.some(t=>t.docChanged))onEdit.current(target.state.sliceDoc());
      },
      parent: parent.current!, doc: initial,
      extensions: [
        ...(nonce ? [EditorView.cspNonce.of(nonce)] : []),
        basicSetup, fileLanguage(path),
        EditorState.lineSeparator.of(initial.includes('\r\n') ? '\r\n' : '\n'),
        EditorView.contentAttributes.of({'aria-label':path}),
      ],
    });
    editor.current=view;
    if(saved)view.scrollDOM.scrollTo(saved.left,saved.top);
    if(line!==undefined)view.dispatch({selection:{anchor:view.state.doc.line(Math.min(line+1,view.state.doc.lines)).from},scrollIntoView:true});
    return () => {
      if(line===undefined)buffers.set(path,{state:view.state,top:view.scrollDOM.scrollTop,left:view.scrollDOM.scrollLeft});
      editor.current=null;view.destroy();
    };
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

const folds = [
  ['Свернуть блок', 'Ctrl+Shift+[', foldCode], ['Развернуть блок', 'Ctrl+Shift+]', unfoldCode],
  ['Свернуть с таким отступом', 'Ctrl+Alt+,', foldLevel],
  ['Свернуть всё', 'Ctrl+Alt+[', foldAll], ['Развернуть всё', 'Ctrl+Alt+]', unfoldAll],
] as const;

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
  const paths = Object.keys({...workspace.files,...changes}).filter(p=>p!==linkFile&&changes[p]!==null);
  const editor=useRef<EditorView|null>(null);
  const buffers=useRef<Buffers>(new Map());
  const [selection,select]=useState<Selection>();
  const [history,setHistory]=useContext(GitHistory);
  const [data,setData]=useState(true), [sidebar,setSidebar]=useState(true);
  const [ignored,ignore]=useState(0);
  const [path,activate] = useState(paths.find(p=>p in changes) ?? (paths.includes('main.py') ? 'main.py' : paths[0]??''));
  const [tabs,setTabs]=useState(path?[path]:[]);
  function setPath(name:string){
    activate(name);select(undefined);
    setTabs(list=>list.includes(name)?list:[...list,name]);
  }
  function closeTab(name:string){
    const keep=tabs.filter(p=>p!==name);
    setTabs(keep);

    if(name===path)activate(keep.at(-1)??'');
  }
  useEffect(()=>{
    for(const name of buffers.current.keys())if(!tabs.includes(name))buffers.current.delete(name);
  },[tabs]);
  const tabBar=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    tabBar.current?.querySelector('[aria-selected=true]')?.scrollIntoView({block:'nearest',inline:'nearest'});
  },[path]);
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
    // A transfer can finish while the lazy editor bundle is loading.
    const saved=sessionStorage.getItem('sketch-edit:'+project+':'+branch.branch_id);
    const lease=saved && JSON.parse(saved);
    if(lease?.id===workspace.id && lease.version>version)openSketch();
  },[]);
  function openSketch(){
    if(dirty||busy){setError('Сохраните изменения и перечитайте файлы эскиза.');return;}
    void refresh().then(()=>setPath('sketch/world.py')).catch(reason=>setError(String(reason)));
  }
  useEffect(()=>{
    function sketch(event:Event){
      if((event as CustomEvent).detail===workspace.id)openSketch();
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
  const catalogue=useQuery({queryKey:['editor-links',base,head_commit],enabled:linkFile in workspace.files,
    queryFn:async()=>await configuration(base,workspace,linkFile) as Links,staleTime:Infinity});
  const links:Links=linkFile in changes ? JSON.parse(changes[linkFile]??'{}') : catalogue.data??{};
  const selected=links[path]?.chosen??{};
  const loading=catalogue.isLoading||!!catalogue.error;
  const disabled=busy||!editable||!!pending;
  const source=showBoard?proposal![path]:changes[path]??file.data?.text;
  const runs=useRuns({base,workspace,project,branch:branch.branch_id,path,source:disabled||loading?undefined:source,
    blocked:disabled||loading||dirty||stale||!branch.access.capabilities.includes('run'),
    chosen:selected,bytes:links[path]?.bytes??0,refresh,lock:setBusy});
  function bind(chosen:Record<string,Input>,bytes:number){
    const value=setLinks(links,path,chosen,bytes);
    const next:Files={...changes,[linkFile]:value};
    if(value===null && !(linkFile in workspace.files))delete next[linkFile];
    draft(next);
  }
  function insert(alias:string,input:Input){
    const view=editor.current;
    if(!view)return;
    const {state}=view, {from,to}=state.selection.main;
    const edit=insertion(state.doc.toString(),alias,inputCall(alias,input),from,to);
    const text=edit.imports??'';
    const edits=text?[{from:edit.position!,insert:text},edit]:[edit];
    view.dispatch({changes:edits,selection:{anchor:edit.from+text.length+edit.insert.length},scrollIntoView:true});
    view.focus();
  }
  function newAnalysis(){
    let name='analysis.py', i=2;
    while(name in workspace.files || name in changes)name='analysis'+(i++)+'.py';
    draft({...changes,[name]:example({})});
    setPath(name);setData(true);
  }
  async function manage(op:'create'|'rename'|'copy'|'delete',from:string,to:string){
    if(loading||disabled)throw Error('Дождитесь загрузки файлов.');
    const deleting=op==='delete', moving=op==='rename'||deleting;
    if(!deleting && (!to || to in Object.prototype || to===linkFile || paths.includes(to) ||
        to.split('/').some(part=>['','.','..','.aps','.git','.aps-editor'].includes(part)) ||
        paths.some(p=>p.startsWith(to+'/')||to.startsWith(p+'/'))))
      throw Error('Укажите свободное имя в папке проекта.');
    if(deleting&&paths.length===1)throw Error('Оставьте в проекте хотя бы один файл.');
    const next={...changes}, bindings={...links};
    if(op==='create')next[to]='';
    else if(!deleting){
      if(from in changes)next[to]=changes[from];
      else{
        setBusy(true);
        try {
        const data=await request<{text:string}>(base+'/file?'+new URLSearchParams({path:from,revision:head_commit}));
        next[to]=data.text;
        } finally {setBusy(false);}
      }
      if(links[from])bindings[to]=links[from];
    }
    if(moving){
      if(from in workspace.files)next[from]=null;else delete next[from];
      delete bindings[from];
      buffers.current.delete(from);
      setTabs(list=>list.filter(p=>p!==from));
    }
    if(links[from]){
      next[linkFile]=serialize(bindings);
      if(!next[linkFile] && !(linkFile in workspace.files))delete next[linkFile];
    }
    draft(next);
    if(!deleting)setPath(to);
    else if(from===path)setPath(paths.find(p=>p!==from)!);
  }
  async function refresh(){
    const latest=await request<Workspace>(base);
    select(undefined);setWorkspace(latest);setValidated(null);setStatus('');
    if(!(path in latest.files))setPath(Object.keys(latest.files).find(name=>name!==linkFile)??'');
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
      const draftBeforeSave=queries.getQueryData(draftKey);
      await request(base+'/'+action.operation,action.body,action.key);
      if(action.operation==='files' && queries.getQueryData(draftKey)===draftBeforeSave)
        queries.removeQueries({queryKey:draftKey});
      const latest = await request<Workspace>(base);
      select(undefined);setWorkspace(latest); setPending(null); setValidated(null); setChanges({});
      if (operation==='apply') {
        await queries.invalidateQueries({queryKey:['branch',project,branch.branch_id]});
        setStatus('Изменения применены. Можно запустить расчёт.');
      } else setStatus('Файлы сохранены в личном Git.');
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
  const transfer=useTransfers({project,base,head:head_commit,files:workspace.files,changes,notify:setStatus,
    disabled:disabled||loading,canUpload:editable&&branch.access.write_paths.includes(''),
    add:texts=>{
      const first=Object.keys(texts)[0];
      if(first){draft({...changes,...texts});setPath(first);}
      setSidebar(true);setData(true);
    }});
  const linked=Object.keys(selected).length;
  return <div className={'ide-layout'+(sidebar?'':' hide-tree')} {...transfer.drop}>
    {transfer.modal}
    {sidebar && <aside className="ide-side">
      <Tree upload={transfer.upload} download={transfer.download} paths={paths} path={path} dirty={Object.keys(changes)} open={setPath} change={manage} disabled={disabled||loading}/>
      <div className="ide-data-heading">
        <button aria-expanded={data} onClick={()=>setData(!data)}>{data?<ChevronDown size={15}/>:<ChevronRight size={15}/>}<Database size={15}/>Данные</button>
        <Tool icon={RefreshCw} label="Обновить результаты" onClick={runs.update}/>
        <Tool icon={FilePlus2} label="Создать скрипт анализа" disabled={disabled} onClick={newAnalysis}/>
      </div>
      {data && <div className="ide-data-body">
        <Inputs disabled={disabled||loading||!path.endsWith('.py')||!!showBoard||!editor.current&&!file.data&&!(path in changes)} key={path} base={base} project={project} selected={selected} change={bind} insert={insert}/>
      </div>}
    </aside>}
    <section className="ide-main">
      <div className="ide-commandbar">
        <Tool label={sidebar?'Скрыть проводник':'Открыть проводник'} icon={PanelLeft} onClick={()=>setSidebar(!sidebar)}/>
        <div className="ide-tabs" role="tablist" aria-label="Открытые файлы" ref={tabBar}>
          {tabs.filter(name=>paths.includes(name)).map(name=><div key={name} className={'ide-tab'+(name===path?' current':'')}>
            <button role="tab" aria-selected={path===name} title={inputFilename(name)} onClick={()=>setPath(name)}>
              <FileIcon path={name}/>{inputFilename(name).split('/').pop()}{name in changes && <Circle size={7} fill="currentColor"/>}
            </button>
            <Tool icon={X} label={'Закрыть '+inputFilename(name)} onClick={()=>closeTab(name)}/>
          </div>)}
        </div>
        <div className="ide-tools" role="toolbar" aria-label="Файлы проекта">
          {pending?<Tool icon={RotateCw} label="Повторить запрос" disabled={busy} onClick={()=>void run(pending.operation)}/>:
            <Tool icon={Save} label="Сохранить файлы" shortcut="Ctrl+S" disabled={disabled||!dirty} onClick={()=>void run('files')}/>}
          {/\.(py|json)$/.test(path) && <details className="ide-fold"
            onBlur={e=>{if(!e.currentTarget.contains(e.relatedTarget))e.currentTarget.open=false;}}
            onKeyDown={e=>{if(e.key==='Escape'){e.currentTarget.open=false;editor.current?.focus();}}}>
            <summary className="ide-icon" title="Сворачивание кода" aria-label="Сворачивание кода"><FoldVertical size={17}/></summary>
            <div>{folds.map(([name,shortcut,command])=><button key={name} onClick={()=>{
              const view=editor.current;
              if(view){command(view);view.focus();}
            }}>{name}<kbd>{shortcut}</kbd></button>)}</div>
          </details>}
          <Tool icon={HistoryIcon} label="История Git" aria-pressed={history} disabled={disabled||dirty} onClick={()=>setHistory(!history)}/>
          <Tool icon={RefreshCw} label="Перечитать файлы" title="Загрузить сохранённые файлы заново" disabled={busy||!!pending} onClick={close}/>
          <a className="ide-icon" aria-label="Скачать проект" title="Скачать проект" href={base+'/archive'}><Archive size={16}/></a>
          <Tool icon={TextSelect} label="Передать выбранные строки помощнику" disabled={disabled||dirty||!file.data||showBoard||stale} onClick={()=>void share()}/>
        </div>
        <div className="ide-tools" role="toolbar" aria-label="Вычисления">
          <Tool icon={FileCheck2} label="Проверить код" disabled={disabled||dirty||stale} onClick={()=>void run('validate')}/>
          <Tool icon={GitPullRequestArrow} label="Применить вычисления" title="Применить вычисления · обновить проект из проверенного кода" disabled={disabled||!validated||dirty||stale} onClick={()=>void run('apply')}/>
          {runs.actions}
        </div>
      </div>
    {history && dirty && <p role="status">Сохраните файлы, чтобы открыть историю Git.</p>}
    {history && !dirty && <History key={head_commit} base={base} head={head_commit} restore={(p,text)=>{
      setHistory(false);setPath(p);draft({[p]:text});
    }}/>}
    {stale && <Merge key={version+branch.revision} base={base} version={version} target={branch.revision}
      graph={branch.active_workflow??graph_name} refresh={refresh} disabled={busy||dirty||!!pending}/>}
    {(error||file.error) && <p role="alert">{error||file.error?.message}</p>}
    {board?.message && <p>{board.message}</p>}
    {incoming && incoming.length>0 && <div className="editor-proposal">Предпросмотр из конструктора
      {incoming.map(p=><button key={p} onClick={()=>setPath(p)}>{p}</button>)}
      <button title="Принять с доски" disabled={busy||incoming.some(p=>p in changes)} onClick={()=>{draft({...changes,...proposal});ignore(board!.cursor);}}><Check size={15} aria-hidden="true"/>Принять с доски</button>
      <button title="Скрыть" onClick={()=>ignore(board!.cursor)}><X size={15} aria-hidden="true"/>Скрыть</button>
      {incoming.some(p=>p in changes)&&'Сохраните местные изменения перед объединением.'}</div>}
    {catalogue.error && <p role="alert">{catalogue.error.message}</p>}
    <div className="ide-document" inert={disabled}>
      {!path ? <button className="blank-editor" onClick={newAnalysis}><FilePlus2 size={18}/>Создать скрипт анализа</button> :
        (file.data||path in changes) && <PythonFile key={head_commit+path+(showBoard?board!.cursor:'')} path={path}
          editor={editor} buffers={buffers.current} selection={selection} line={showBoard?board?.line_changes?.[path]?.[0]?.[2]:undefined}
          initial={source??''} edit={edit} />}
    </div>
    {runs.panel}
    <div className="ide-status" role="status">
      {dirty?<Circle size={8} fill="currentColor"/>:<Check size={14}/>}
      {busy?'Запрос к серверу…':status||(dirty?'Есть изменения · Ctrl+S для сохранения':'Сохранено в Git')}
      <span>{linked>0?'Входы скрипта · '+linked+'   ':''}{path.endsWith('.py')?'Python':path.endsWith('.json')?'JSON':''}</span>
    </div>
    </section>
  </div>;
}
