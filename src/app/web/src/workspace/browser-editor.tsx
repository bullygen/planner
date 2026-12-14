import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { basicSetup, EditorView } from 'codemirror';
import { EditorState } from '@codemirror/state';
import { python } from '@codemirror/lang-python';
import { ApiError, projectUrl, request, type Branch } from '../api.ts';
import { requestId } from '../request-id.ts';
import './browser-editor.css';

export type Workspace = {
  id: string; version: number; base_revision: string; head_commit: string; graph_name: string;
  files: Record<string, unknown>; runtime: { state: string };
};
type Files = Record<string, string>;
type Validated = { entity: { name: string }; bindings: Record<string,string> };
type Mutation = { operation: 'files' | 'apply'; body: object; key: string };

function PythonFile({ path, initial, edit }: { path: string; initial: string; edit: (text: string) => void }) {
  const parent = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const nonce = document.querySelector<HTMLMetaElement>('meta[name="aps-style-nonce"]')?.content;
    const view = new EditorView({
      parent: parent.current!, doc: initial,
      extensions: [
        ...(nonce ? [EditorView.cspNonce.of(nonce)] : []),
        basicSetup, python(),
        EditorState.lineSeparator.of(initial.includes('\r\n') ? '\r\n' : '\n'),
        EditorView.contentAttributes.of({'aria-label':path}),
        EditorView.updateListener.of(update => { if (update.docChanged) edit(update.state.sliceDoc()); }),
      ],
    });
    return () => view.destroy();
  }, []); // Remount only for a different file or Git commit. Keep the selection during edits.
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
  const paths = Object.keys(workspace.files).filter(file => file.endsWith('.py'));
  const [path,setPath] = useState(Object.keys(changes)[0] ?? (paths.includes('main.py') ? 'main.py' : paths[0]));
  const [busy,setBusy] = useState(false), [error,setError] = useState(''), [status,setStatus] = useState('');
  const [validated,setValidated] = useState<Validated|null>(null);
  const [pending,setPending] = useState<Mutation|null>(null);
  const dirty = Object.keys(changes).length > 0;
  const stale = base_revision !== branch.revision;
  const editable = branch.access.capabilities.includes('edit');
  const file = useQuery({queryKey:['editor-file',base,head_commit,path], enabled:!!path, gcTime:0,
    staleTime:Infinity, queryFn:()=>request<{text:string}>(base+'/file?'+new URLSearchParams({path,revision:head_commit}))});

  useEffect(() => {
    if (!dirty) { queries.removeQueries({queryKey:draftKey}); return; }
    // Keep unsaved edits within this session when visiting the constructor or documentation.
    queries.setQueryData(draftKey,{workspace,changes});
    const warn = (event:BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = true; };
    window.addEventListener('beforeunload',warn);
    return () => window.removeEventListener('beforeunload',warn);
  },[workspace,changes]);

  const [client] = useState(requestId), seq = useRef(0), previewed = useRef(false);
  useEffect(() => {
    if (!graph_name || stale || !editable || !dirty && !previewed.current) return;
    let active = true;
    const timer = setTimeout(() => {
      previewed.current = dirty;
      void request<{status:string}>(base+'/live-preview',{
        graph_name, base_revision, head_commit, side:'editor', client_id:client, seq:++seq.current,
        ...(dirty ? {files:changes} : {clear:true}),
      }).then(reply => {
        if (active && reply.status==='incomplete') setStatus('Завершите ввод для предпросмотра на доске.');
      }).catch(() => { if (active) setStatus('Предпросмотр недоступен. Проверьте код перед применением.'); });
    },220);
    return () => { active=false; clearTimeout(timer); };
  },[changes,workspace,stale,editable]);
  useEffect(() => () => {
    if (!previewed.current) return;
    previewed.current=false;
    void request(base+'/live-preview',{graph_name, base_revision, head_commit, side:'editor',
      client_id:client, seq:++seq.current, clear:true}).catch(()=>{});
  },[workspace]);

  function edit(text:string) {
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
        const validation = await request<Validated>(base+'/validate',{version,base_revision,bindings:{}});
        setValidated(validation);
        setStatus('Проверка пройдена. Можно применить вычисления.');
        return;
      }
      const action = pending ?? {operation, key:requestId(), body:operation==='files' ? {version,changes} :
        {version,base_revision,graph_name:validated!.entity.name,bindings:validated!.bindings}};
      setPending(action);
      await request(base+'/'+action.operation,action.body,action.key);
      const latest = await request<Workspace>(base);
      setWorkspace(latest); setPending(null); setValidated(null); setChanges({});
      if (operation==='apply') {
        await queries.invalidateQueries({queryKey:['branch',project,branch.branch_id]});
        setStatus('Изменения применены. Откройте конструктор для расчёта.');
      } else setStatus('Файлы сохранены в личном Git. Проверьте код и примените вычисления.');
    } catch (reason) {
      if (reason instanceof ApiError && reason.status<500) setPending(null);
      setError(reason instanceof ApiError && reason.status===409
        ? 'Файлы или проект изменились в другом окне. Скопируйте свои правки и откройте редактор заново.'
        : reason instanceof Error ? reason.message : String(reason));
    } finally { setBusy(false); }
  }
  function close() {
    if (dirty && !window.confirm('Закрыть редактор и отбросить несохранённые изменения?')) return;
    queries.removeQueries({queryKey:draftKey});
    onClose();
  }
  return <>
    <div className="hosted-ide-toolbar">
      <strong>Python</strong>
      <select aria-label="Файл Python" value={path} disabled={busy} onChange={event=>setPath(event.target.value)}>
        {paths.map(name=><option key={name} value={name}>{name}{name in changes?' *':''}</option>)}
      </select>
      {pending ? <button disabled={busy} onClick={()=>void run(pending.operation)}>Повторить запрос</button> : <>
        <button disabled={busy||!editable||!dirty} onClick={()=>void run('files')}>Сохранить файлы</button>
        <button disabled={busy||dirty||stale} onClick={()=>void run('validate')}>Проверить код</button>
        <button disabled={busy||!editable||!validated||dirty||stale} onClick={()=>void run('apply')}>Применить вычисления</button>
      </>}
      <button disabled={busy} onClick={close}>Закрыть панель IDE</button>
    </div>
    <div role="status">{busy?'Запрос к серверу…':status||(dirty?'Есть несохранённые изменения. Запишите их в личный Git.':'Редактор Python без терминала. Выполняйте расчёты в конструкторе.')}</div>
    {stale && <p role="alert">Проект изменился. Перед применением согласуйте личный код с текущей ветвью.</p>}
    {(error||file.error) && <p role="alert">{error||file.error?.message}</p>}
    <div inert={busy||!!pending||!editable}>
      {file.data && <PythonFile key={head_commit+path} path={path} initial={changes[path]??file.data.text} edit={edit} />}
    </div>
  </>;
}
