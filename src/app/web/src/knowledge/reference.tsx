import {diagnosticText} from '../../../ide_extension/presentation.cjs';
import BookOpen from 'lucide-react/icons/book-open';
import BookMarked from 'lucide-react/icons/book-marked';
import FileCode from 'lucide-react/icons/file-code';
import Files from 'lucide-react/icons/files';
import Download from 'lucide-react/icons/download';
import Copy from 'lucide-react/icons/copy';
import type { CreatedExample } from '../projects/example-picker.tsx';
import ManualTree from './manual-tree.tsx';
import { requestId } from '../request-id.ts';
import { useEffect, useRef, useState } from 'react';
import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import rehypeKatex from 'rehype-katex';
import rehypeSlug from 'rehype-slug';
import { ApiError, projectUrl, request, type Branch } from '../api.ts';

export type ReferenceTarget = { id: string; fragment?: string };
type ReferenceEntry = { id: string; title: string; kind: string; book: string; sha256: string; size_bytes: number };
type ReferenceLink = { kind: 'reference' | 'external' | 'unavailable'; id?: string; fragment?: string; href?: string };
type ReferenceDocument = ReferenceEntry & { content: string; project_entry_file?: string; project_root?: string; project_files?: string[]; description: string; imports: string[];
  snapshot: string; source_commit: string | null; planner_version: string; execution_status: string; links: Record<string, ReferenceLink> };

export function ReferenceNavigation({ project, query, current, onSelect }: {
  project: string; query: string; current?: string; onSelect: (target: ReferenceTarget) => void;
}) {
  const result = useInfiniteQuery({
    queryKey: ['reference-search', project, query], enabled: query.length >= 2, initialPageParam: 0,
    queryFn: ({ pageParam }) => request<{ entries: ReferenceEntry[]; total: number; offset: number }>(
      projectUrl(project) + '/reference?' + new URLSearchParams({ limit: '30', offset: String(pageParam), query })),
    getNextPageParam: page => {
      const next = page.offset + page.entries.length;
      return next < page.total && page.entries.length ? next : undefined;
    },
  });
  return <section className="reference-navigation"><h3>Руководства и примеры</h3>
    <button onClick={() => onSelect({ id: 'docs/planner/README.md' })} title="Руководство planner"><BookOpen aria-hidden="true"/>Руководство planner</button>
    <button onClick={() => onSelect({ id: 'docs/planner/TUTORIALS.md' })} title="Туториалы planner"><FileCode aria-hidden="true"/>Туториалы planner</button>
    <button onClick={() => onSelect({ id: 'docs/app/README.md' })} title="Руководство приложения"><BookMarked aria-hidden="true"/>Руководство приложения</button>
    {query.length < 2 ? <ManualTree project={project} current={current} onSelect={onSelect}/> : <>
      {result.error && <p role="alert">{String(result.error)}</p>}
      {result.data && <small>В руководствах и исходниках: {result.data.pages[0].total}</small>}
      <ul>{result.data?.pages.flatMap(page => page.entries).map(row => <li key={row.id}><button onClick={() => onSelect({ id: row.id })}>
        {row.title}<small>{row.book}, {row.id}</small></button></li>)}</ul>
      {result.hasNextPage && <button disabled={result.isFetching} onClick={() => void result.fetchNextPage()}>Показать ещё</button>}
    </>}
  </section>;
}

function TutorialCopy({project, branch, graph, tutorial}: {
  project:string; branch:Branch; graph:string; tutorial:ReferenceDocument;
}) {
  const example = tutorial.project_root?.split('/').at(-1);
  const [path, setPath] = useState(example ? graph ? example : '' : tutorial.project_entry_file ?? tutorial.id);
  const [busy, setBusy] = useState(false), [message, setMessage] = useState(''), [error, setError] = useState('');
  async function copy() {
    if (busy) return;
    setBusy(true); setMessage(''); setError('');
    try {
      const base = projectUrl(project)+'/workspaces';
      const ws = await request<{id:string; version:number; head_commit:string; empty_program:boolean; files:Record<string,unknown>}>(base, {
        branch_id:branch.branch_id, revision:branch.revision, graph_name:graph,
      });
      const workspace = base+'/'+ws.id;
      if (example) {
        await request(workspace+'/tutorial', {version:ws.version, directory:path, identifier:tutorial.id,
          snapshot:tutorial.snapshot}, requestId());
        setMessage('В IDE сохранён проект '+example+(path ? ' в папке '+path : ' в корне рабочей области')+'.');
      } else if (Object.hasOwn(ws.files, path) && !(ws.empty_program && path === tutorial.project_entry_file)) {
        const saved = await request<{sha256:string}>(workspace+'/file?'+new URLSearchParams({path, revision:ws.head_commit}));
        if (saved.sha256 !== tutorial.sha256) throw Error(diagnosticText('1655_WORKSPACE_PATH_EXISTS: В рабочей области уже есть файл с этим именем. Выберите другое имя копии.'));
        setMessage('Файл уже сохранён в IDE под именем '+path+'.');
      } else {
        await request(workspace+'/files', {version:ws.version, changes:{[path]:tutorial.content},
          message:'Копия туториала '+tutorial.id.split('/').at(-1)}, requestId());
        setMessage('В IDE сохранён файл '+path+'.');
      }
    } catch (reason) {
      if (reason instanceof ApiError && reason.body.code === '1655_WORKSPACE_PATH_EXISTS')
        setError(diagnosticText('1655_WORKSPACE_PATH_EXISTS: В этой папке уже есть файлы с другими правками. Выберите другую папку.'));
      else setError(reason instanceof ApiError && reason.status===409
        ? diagnosticText('1645_WORKSPACE_CONFLICT: Рабочая область изменилась. Повторите копирование.', reason.body.code) : String(reason));
    } finally { setBusy(false); }
  }
  return <div className="reference-toolbar">
    <label>{example ? 'Папка проекта в IDE' : 'Путь копии в рабочей области'}<input value={path} disabled={busy}
      placeholder={example ? 'Корень рабочей области' : undefined}
      onChange={e=>{setPath(e.target.value); setMessage(''); setError('');}} /></label>
    <button disabled={busy || (!example && !path.trim())} onClick={()=>void copy()} title="Копировать в IDE"><Copy aria-hidden="true"/>Копировать в IDE</button>
    {message && <span role="status">{message}</span>}{error && <span role="alert">{error}</span>}
  </div>;
}

function referenceLink(links: ReferenceDocument['links'], href: string) {
  // Markdown encodes Cyrillic headings. The manifest keeps the author's original address.
  if (Object.hasOwn(links, href)) return links[href];
  try { return links[decodeURI(href)]; }
  catch { return undefined; }
}

function TutorialProject({ tutorial, onSelect, onOpen }: {
  tutorial: ReferenceDocument; onSelect: (target: ReferenceTarget) => void; onOpen: (project: CreatedExample) => void;
}) {
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  async function create() {
    setBusy(true); setError('');
    try {
      const example = tutorial.project_root?.split('/').at(-1);
      onOpen(await request<CreatedExample>('/api/v1/projects', {example}));
    } catch (reason) { setError(String(reason)); }
    finally { setBusy(false); }
  }
  return <div className="reference-toolbar">
    <label>Файл проекта<select value={tutorial.id.split('/').at(-1)} disabled={busy}
      onChange={event => onSelect({id:tutorial.project_root+'/'+event.target.value})}>
      {tutorial.project_files?.map(name => <option key={name}>{name}</option>)}
    </select></label>
    <button disabled={busy} onClick={() => void create()} title="Создать личную копию со входными данными">
      <Files aria-hidden="true"/>Открыть как проект</button>
    {error && <span role="alert">{error}</span>}
  </div>;
}

export function ReferenceReader({ project, branch, graph, target, onSelect, onClose, onOpenModel }: {
  onOpenModel: (project: CreatedExample) => void;
  project: string; branch:Branch; graph:string; target: ReferenceTarget; onSelect: (target: ReferenceTarget) => void; onClose: () => void;
}) {
  const root = useRef<HTMLElement>(null);
  const document = useQuery({ queryKey: ['reference-document', project, target.id],
    queryFn: () => request<ReferenceDocument>(projectUrl(project) + '/reference/document?id=' + encodeURIComponent(target.id)) });
  useEffect(() => {
    if (!document.data) return;
    const timer = setTimeout(() => {
      if (!target.fragment) { root.current?.scrollTo({ top: 0 }); return; }
      const element = window.document.getElementById('reference-' + target.fragment);
      if (element && root.current?.contains(element)) element.scrollIntoView();
    }, 0);
    return () => clearTimeout(timer);
  }, [document.data, target]);
  if (document.error) return <section className="knowledge-article"><button onClick={onClose} title="К статьям проекта"><Files aria-hidden="true"/>К статьям проекта</button>
    <p role="alert">{String(document.error)}</p></section>;
  if (!document.data) return <section className="knowledge-article"><p role="status">Загрузка руководства…</p></section>;
  const value = document.data;
  const download = projectUrl(project) + '/reference/download?id=' + encodeURIComponent(value.id) + '&snapshot=' + value.snapshot;
  return <section className="knowledge-article reference-reader" ref={root} aria-label="Руководство библиотеки">
    <div className="reference-toolbar"><button onClick={onClose} title="К статьям проекта"><Files aria-hidden="true"/>К статьям проекта</button>
      <a href={download} title="Скачать исходник"><Download aria-hidden="true"/>Скачать исходник</a>
      {value.project_root && <a href={download+'&project=true'} title="Скачать проект целиком в ZIP">
        <Download aria-hidden="true"/>Скачать проект</a>}</div>
    <p className="subtle">{value.id}</p>
    {value.kind === 'markdown' ? <div className="markdown-preview"><Markdown skipHtml
      remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[[rehypeSlug, { prefix: 'reference-' }], [rehypeKatex, { output: 'mathml' }]]}
      components={{ a: ({ href, children, ...props }) => {
        const link = href ? referenceLink(value.links, href) : undefined;
        if (link?.kind === 'reference' && link.id) return <a {...props} href={'#' + (link.fragment ?? '')}
          onClick={event => { event.preventDefault(); onSelect({ id: link.id!, fragment: link.fragment }); }}>{children}</a>;
        if (link?.kind === 'unavailable' && !link.id && !link.href) return <span>{children}</span>;
        if (link?.kind === 'unavailable') return <span className="unbundled-reference" title={'Источник вне этой поставки: ' + (link.id ?? link.href)}>{children}</span>;
        if (href?.startsWith('#')) return <a {...props} href={'#reference-' + href.slice(1)}>{children}</a>;
        return <a {...props} href={href} target="_blank" rel="noopener noreferrer">{children}</a>;
      } }}>{value.content}</Markdown></div> : <>
      <h1>{value.title}</h1>
      {value.project_root && <TutorialProject tutorial={value} onSelect={onSelect} onOpen={onOpenModel}/>}
      {(value.kind === 'tutorial' || value.project_root) && <>{branch.access.capabilities.includes('edit') && branch.access.read_paths.includes('') &&
        <TutorialCopy key={JSON.stringify([project, branch.branch_id, value.project_root ?? value.id, value.snapshot])} project={project} branch={branch} graph={graph} tutorial={value}/>}
        {value.kind === 'tutorial' && <details><summary>Зависимости, указанные в исходнике</summary><p>{value.imports.join(', ')}</p>
          <p>Наличие пакетов, внешних данных и научная готовность проверяются для выбранного окружения запуска.</p></details>}</>}
      <pre className="reference-code" data-testid="reference-code"><code>{value.content}</code></pre>
    </>}

  </section>;
}
