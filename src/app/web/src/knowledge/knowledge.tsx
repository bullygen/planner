import FolderOpen from 'lucide-react/icons/folder-open';
import FilePlus from 'lucide-react/icons/file-plus';
import Pencil from 'lucide-react/icons/pencil';
import Save from 'lucide-react/icons/save';
import Plus from 'lucide-react/icons/plus';
import Boxes from 'lucide-react/icons/boxes';
import Clock from 'lucide-react/icons/clock';
import ListChecks from 'lucide-react/icons/list-checks';
import Database from 'lucide-react/icons/database';
import ChartLine from 'lucide-react/icons/chart-line';
import GraduationCap from 'lucide-react/icons/graduation-cap';
import { requestId } from '../request-id.ts';
import {diagnosticText,readableName, shownJson} from '../presentation.ts';
import { lazy, Suspense, useContext, useEffect, useMemo, useRef, useState } from 'react';
import {Display} from './display.ts';
import { useQuery } from '@tanstack/react-query';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import rehypeKatex from 'rehype-katex';
import 'katex/dist/katex.min.css';
import { ApiError, projectUrl, request } from '../api.ts';
import type { Catalogue } from '../api.ts';
import type { ArticleTarget, Branch } from '../api.ts';
import type { CreatedExample } from '../projects/example-picker.tsx';
import { ReferenceNavigation, ReferenceReader } from './reference.tsx';
import type { ReferenceTarget } from './reference.tsx';
import ArticleHistory from './article-history.tsx';
import type { HistoricalArticle } from './article-history.tsx';
import type { WorkingGraph } from '../projects/project-context-view.tsx';

const MarkdownEditor = lazy(() => import('./markdown-editor.tsx'));
const ProjectContextView = lazy(() => import('../projects/project-context-view.tsx'));
type Contract = { id: string; description: string; role: string; input_types: string[]; result_types: string[];
  provider_id: string; provider_version: string; contract_version: string; parameters_schema: unknown };
type Index = { head: string | null; pages: string[]; can_edit: boolean; sync_status: string; sync_error: string | null;
  remote: { branch: string; synced_head: string | null } | null };
type Article = HistoricalArticle & {
  generated_contract: Contract | null; review_required: boolean };
type Conflict = { draft_id: string; base: string; current: string; proposed: string; current_commit: string; path: string };

type SaveBody = { base_commit: string | null; markdown: string; subject: string | null };
type Pending = { path: string; body: SaveBody; key: string };
type Draft = { path: string; markdown: string; baseCommit: string | null; subject: string; pending?: Pending | null };

const groups = ['Объекты и приборы', 'Действия и время', 'Условия и ограничения', 'Данные и доставка', 'Научные оценки', 'Поиск и обучение'];
const groupIcons = [Boxes, Clock, ListChecks, Database, ChartLine, GraduationCap];
const roleGroups: Record<string, string> = { inspection: groups[0], configuration: groups[0], simulation: groups[1],
  scheduling: groups[1], constraints: groups[2], project: groups[3], export: groups[3], science: groups[4],
  observation: groups[4], optimization: groups[5], training: groups[5] };
const syncNames: Record<string, string> = { NOT_CONFIGURED: 'Remote не подключён', PENDING: 'Ожидает синхронизации',
  SYNCED: 'Синхронизировано с Git', ERROR: 'Ошибка синхронизации — текст сохранён локально', CONFLICT: 'Внешняя ветвь изменилась' };

export default function Knowledge({ project, branch, onOpenModel, graph, catalogue, user, initialSubject, onAdd, onContext, target, onCloseTarget }: {
  onOpenModel: (project: CreatedExample) => void;
  project: string; branch: Branch; graph: WorkingGraph; catalogue: Catalogue; user: string; initialSubject?: string; onAdd: (operation: string) => void; onContext: (selection: Record<string, unknown>) => void; target: ArticleTarget | null; onCloseTarget: () => void;
}) {
  const base = projectUrl(project);
  const draftKey = `aps-doc-draft:${user}:${project}`;
  const restored = useMemo(() => {
    if (!branch.access.read_paths.includes('')) return null;
    try {
      const saved: Draft | null = JSON.parse(sessionStorage.getItem(draftKey) ?? 'null');
      if (!saved || typeof saved.path !== 'string' || typeof saved.markdown !== 'string' || typeof saved.subject !== 'string'
          || !(saved.baseCommit === null || typeof saved.baseCommit === 'string')) return null;
      const sent = saved.pending;
      if (sent && (typeof sent.path !== 'string' || typeof sent.key !== 'string' || typeof sent.body?.markdown !== 'string'
          || !(sent.body.subject === null || typeof sent.body.subject === 'string')
          || !(sent.body.base_commit === null || typeof sent.body.base_commit === 'string'))) return { ...saved, pending: null };
      return saved;
    }
    catch { return null; }
  }, [draftKey, branch.access.read_paths]);
  const [search, setSearch] = useState('');
  const link=useContext(Display);
  const [reference, setReference] = useState<ReferenceTarget | null>(link?.document_id?{id:link.document_id}:null);
  const [contextOpen, setContextOpen] = useState(false);
  const [docSearch, setDocSearch] = useState('');
  useEffect(() => { const timer = setTimeout(() => setDocSearch(search), 250); return () => clearTimeout(timer); }, [search]);
  const fullRead = branch.access.read_paths.includes('');
  const index = useQuery({ queryKey: ['docs', project, docSearch, branch.access], enabled: fullRead, queryFn: () => request<Index>(base + '/docs?query=' + encodeURIComponent(docSearch)), refetchInterval: 4000 });
  const readable = fullRead && !(index.error instanceof ApiError && [401, 403, 404].includes(index.error.status));
  const writable = readable && branch.access.capabilities.includes('docs.edit') && !!index.data?.can_edit;
  const pinned = useQuery({ queryKey: ['docs', project, 'pinned-article', target?.path, target?.commit, branch.access],
    enabled: !!target && readable, queryFn: () => request<Article>(base + '/docs/' + target!.path + '?' + new URLSearchParams({ revision: target!.commit })) });
  const [group, setGroup] = useState<string | null>(null);
  const [subject, setSubject] = useState(restored?.subject ?? initialSubject ?? '');
  const [article, setArticle] = useState<Article | null>(null);
  const [editing, setEditing] = useState(!!restored);
  const [path, setPath] = useState(restored?.path ?? 'notes.md');
  const [markdown, setMarkdown] = useState(restored?.markdown ?? '');
  const [initial, setInitial] = useState(restored?.markdown ?? '');
  const [editorVersion, setEditorVersion] = useState(0);
  const [baseCommit, setBaseCommit] = useState<string | null>(restored?.baseCommit ?? null);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [conflict, setConflict] = useState<Conflict | null>(null);
  useEffect(() => {
    if (target && readable) onContext({ article: target.path, commit: target.commit });
    else if (reference) onContext({ document_id: reference.id, fragment: reference.fragment });
    else if (contextOpen) onContext({ view: 'project' });
    else if (readable && editing) onContext({ article: path, base_commit: baseCommit, draft: true });
    else if (readable && article) onContext({ article: article.path, commit: article.commit });
    else onContext(subject ? { operation: subject } : {});
  }, [target, reference, contextOpen, editing, path, baseCommit, article, subject, readable, onContext]);
  const pending = useRef<Pending | null>(restored?.pending ?? null);
  const live = useRef({ path, markdown, subject, baseCommit });
  live.current = { path, markdown, subject, baseCommit };
  const mounted = useRef(true), view = useRef(0);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => {
    if (editing && readable) {
      try { sessionStorage.setItem(draftKey, JSON.stringify({ ...live.current, pending: pending.current })); }
      catch { setMessage(diagnosticText('1944_UI_ARTICLE_STORAGE_UNAVAILABLE: Черновик остался в памяти. Хранилище вкладки недоступно.')); }
    }
  }, [editing, readable, draftKey, path, markdown, baseCommit, subject]);
  const contracts = Object.values(catalogue.public_operations) as Contract[];
  const contract = article?.subject?.id === subject ? article.generated_contract : contracts.find(item => item.id === subject);
  const matches = contracts.filter(item => (!group || (roleGroups[item.role] ?? groups[1]) === group)
    && (readableName(item.id) + JSON.stringify(item)).toLowerCase().includes(search.toLowerCase()));
  useEffect(() => {
    if (!readable || editing || !article || !index.data?.head || article.commit === index.data.head) return;
    let stopped = false;
    const selection = view.current;
    void request<Article>(base + '/docs/' + article.path).then(value => {
      if (!stopped && view.current === selection) { setArticle(value); setMarkdown(value.markdown); setSubject(value.subject?.id ?? ''); }
    }).catch(error => { if (!stopped) setMessage(String(error)); });
    return () => { stopped = true; };
  }, [base, editing, readable, article?.path, article?.commit, index.data?.head]);

  async function open(name: string) {
    onCloseTarget();
    const selection = ++view.current;
    setReference(null);
    setContextOpen(false);
    setMessage('');
    try {
      const value = await request<Article>(base + '/docs/' + name);
      if (!mounted.current || view.current !== selection) return;
      setArticle(value); setPath(name); setMarkdown(value.markdown); setSubject(value.subject?.id ?? '');
      setEditing(false); setConflict(null);
    } catch (error) { if (mounted.current && view.current === selection) setMessage(String(error)); }
  }
  function edit(fresh: boolean) {
    view.current++; onCloseTarget();
    setReference(null);
    setContextOpen(false);
    const value = fresh ? '# Новая статья\n\n' : article?.markdown ?? '';
    setMarkdown(value); setInitial(value); setEditorVersion(version => version + 1);
    setBaseCommit(fresh ? index.data?.head ?? null : article?.commit ?? null); setEditing(true); setConflict(null); setMessage('');
    if (fresh) { setArticle(null); setPath('notes.md'); }
  }
  function updateMarkdown(value: string) {
    live.current.markdown = value;
    setMarkdown(value);
  }
  async function save() {
    if (!writable || busy) return;
    const sent = pending.current ?? { path, key: requestId(),
      body: { base_commit: baseCommit, markdown: live.current.markdown, subject: subject || null } };
    if (!/^[a-z0-9][a-z0-9/_-]{0,180}\.md$/.test(sent.path) || sent.path.includes('//')) {
      setMessage(diagnosticText('0308_DOC_PATH_INVALID: Введите путь статьи вида instruments/antenna.md.')); return;
    }
    pending.current = sent; setBusy(true); setMessage('');
    try {
      sessionStorage.setItem(draftKey, JSON.stringify({ ...live.current, pending: sent }));
      const receipt = await request<{ commit: string; sync_status: string }>(base + '/docs/' + sent.path, sent.body, sent.key);
      if (!mounted.current) return;
      pending.current = null;
      const current = live.current;
      if (current.path !== sent.path || current.markdown !== sent.body.markdown || (current.subject || null) !== sent.body.subject) {
        setBaseCommit(receipt.commit);
        sessionStorage.setItem(draftKey, JSON.stringify({ ...current, baseCommit: receipt.commit, pending: null }));
        setMessage('Предыдущая правка сохранена в Git. Новый текст остался в редакторе.');
        await index.refetch(); return;
      }
      setBaseCommit(receipt.commit); setEditing(false);
      sessionStorage.removeItem(draftKey);
      await index.refetch();
      if (mounted.current) { await open(sent.path); setMessage('Статья сохранена в Git. Синхронизация выполняется отдельно.'); }
    } catch (error) {
      if (!mounted.current) return;
      setMessage(String(error));
      if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
        pending.current = null;
        try { sessionStorage.setItem(draftKey, JSON.stringify({ ...live.current, pending: null })); } catch {}
      }
      if (error instanceof ApiError && error.body.draft_id && error.body.status === 'CONFLICT') {
        try {
          const draft = await request<Conflict>(base + '/doc-drafts/' + error.body.draft_id);
          if (mounted.current) { setConflict(draft); setMessage(diagnosticText('Статья изменилась. Ваш текст сохранён в личном черновике.', error)); }
        } catch (lookupError) { if (mounted.current) setMessage('Не удалось прочитать сравнение. ' + String(lookupError)); }
      } else if (error instanceof ApiError && error.body.draft_id) {
        setMessage(diagnosticText('1943_UI_ARTICLE_SAVE_UNCONFIRMED: Текст сохранён в личном черновике, но Git не подтвердил сохранение. Повторите отправку после восстановления службы.', error));
      }
    } finally { if (mounted.current) setBusy(false); }
  }
  return <main className="knowledge">
    <aside className="knowledge-navigation"><h2>Документация</h2>
      <button title="Текущий проект" aria-pressed={contextOpen && !reference} onClick={() => { view.current++; onCloseTarget(); setContextOpen(true); setReference(null); }}><FolderOpen aria-hidden="true"/>Текущий проект</button>
      <label>Поиск по справке<input value={search} onChange={event => setSearch(event.target.value)} /></label>
      <ReferenceNavigation project={project} query={docSearch} current={reference?.id} onSelect={target => { view.current++; onCloseTarget(); setContextOpen(false); setReference(target); }} />
      <h3>Операции</h3>
      <div className="knowledge-groups">{groups.map((name,i) => {
        const Icon=groupIcons[i];
        return <button key={name} title={name} aria-pressed={group === name}
          onClick={() => setGroup(current => current === name ? null : name)}><Icon aria-hidden="true"/>{name}</button>;
      })}</div>
      {(group || search) && <ul>{matches.map(item => <li key={item.id}><button disabled={editing || busy} onClick={() => { view.current++; onCloseTarget(); setContextOpen(false); setReference(null); setSubject(item.id); setArticle(null); }}>
        {readableName(item.id,'Операция')}</button></li>)}</ul>}
      <h3>Статьи проекта</h3><small>Общие для ветвей этого проекта</small>
      {!fullRead && <p>Для общих статей нужно чтение всего проекта.</p>}
      {index.error && <p role="alert">{String(index.error)}</p>}
      <ul>{readable && index.data?.pages.map(name => <li key={name}><button disabled={editing || busy} onClick={() => void open(name)}>{name}</button></li>)}</ul>
      <button disabled={!writable || editing || busy} onClick={() => edit(true)} title="Новая статья"><FilePlus aria-hidden="true"/>Новая статья</button>
      <p role="status">{readable && (syncNames[index.data?.sync_status ?? ''] ?? 'Проверка состояния Git…')}</p>
      {readable && index.data?.remote && <small>Ветка: {index.data.remote.branch}</small>}
    </aside>
    <section className="knowledge-article" data-commit={article?.commit} hidden={!!target || reference !== null || contextOpen || (!readable && (!!article || editing))}>
      <h1>{editing ? 'Редактирование статьи' : article?.path ?? readableName(contract?.id, 'От описания к действию')}</h1>
      {!article && !contract && !editing && <p>Откройте папку слева и выберите страницу. Для поиска по операциям выберите группу или введите запрос. Собственные инструкции можно сохранить в статьях проекта.</p>}
      {message && <p role="status">{message}</p>}
      {editing && readable ? <>
        <label>Путь статьи<input value={path} onChange={event => setPath(event.target.value)} disabled={!!article} /></label>
        <label htmlFor="article-subject">Связать с операцией</label><select id="article-subject" value={subject} onChange={event => setSubject(event.target.value)}>
          <option value="">Общая статья</option>{contracts.map(item => <option key={item.id} value={item.id}>{readableName(item.id,'Операция')}</option>)}</select>
        <Suspense fallback={<p>Загрузка редактора…</p>}><MarkdownEditor key={editorVersion} initial={initial} onChange={updateMarkdown} /></Suspense>
        <details><summary>Исходный Markdown</summary><label htmlFor="article-markdown">Markdown</label><textarea id="article-markdown" rows={10} value={markdown} onChange={event => updateMarkdown(event.target.value)} />
          <button onClick={() => { setInitial(markdown); setEditorVersion(version => version + 1); }}>Применить к редактору</button></details>
        <h3>Предпросмотр</h3><div className="markdown-preview"><Markdown skipHtml remarkPlugins={[remarkGfm, remarkMath]}
          rehypePlugins={[[rehypeKatex, { output: 'mathml' }]]}>{markdown}</Markdown></div>
        {conflict && <section className="doc-conflict"><h3>Сравнение правок</h3>
          <div className="three-way">{[['Исходный текст', conflict.base], ['Принятый текст', conflict.current], ['Ваш текст', conflict.proposed]].map(([title, text], index) =>
            <div key={title}><label htmlFor={'doc-conflict-' + index}>{title}</label><textarea id={'doc-conflict-' + index} rows={8} value={text} readOnly /></div>)}</div>
          <p>Подготовьте итоговый текст в редакторе. Следующее сохранение заменит принятый текст.</p>
          <button onClick={() => { setBaseCommit(conflict.current_commit); setConflict(null); pending.current = null;
            setMessage('Исходный текст обновлён. Проверьте итоговый текст и сохраните его.'); }}>Взять за основу текущий текст</button>
        </section>}
        <button disabled={busy || !!conflict || !writable} className="doc-action" title="Сохранить статью" onClick={() => void save()}><Save aria-hidden="true"/>{pending.current && !busy ? 'Повторить отправку статьи' : 'Сохранить статью'}</button>
      </> : readable && article && <>
        {article.review_required && <p role="alert">Контракт изменился. Проверьте описание.</p>}
        <div className="markdown-preview"><Markdown skipHtml remarkPlugins={[remarkGfm, remarkMath]}
          rehypePlugins={[[rehypeKatex, { output: 'mathml' }]]}>{article.markdown}</Markdown></div>
        <button disabled={!writable || busy} onClick={() => edit(false)} className="doc-action" title="Редактировать статью"><Pencil aria-hidden="true"/>Редактировать статью</button>
        <ArticleHistory key={article.path} project={project} path={article.path} head={article.commit} canEdit={writable && !busy}
          onRestore={(previous, anchor) => {
            view.current++; setPath(previous.path); setSubject(previous.subject?.id ?? ''); setMarkdown(previous.markdown);
            setInitial(previous.markdown); setEditorVersion(v => v + 1); setBaseCommit(anchor); setConflict(null); setEditing(true);
            setMessage('Текст открыт в черновике. Проверьте и сохраните его.');
          }} />
      </>}
      {contract && <section className="generated-contract"><h2>Контракт операции</h2><p>{contract.description || 'Описание области применимости в контракте не задано.'}</p>
        <dl><dt>Поставщик</dt><dd>{contract.provider_id}</dd>
          <dt>Входы</dt><dd>{contract.input_types.join(', ')}</dd><dt>Результаты</dt><dd>{contract.result_types.join(', ')}</dd></dl>
        <p>Контракт установлен. Научная проверка и готовность входных данных здесь не подтверждаются.</p>
        <details><summary>Параметры из контракта</summary><pre>{shownJson(contract.parameters_schema)}</pre></details>
        <button onClick={() => onAdd(contract.id)} className="doc-action" title="Добавить в вычисления"><Plus aria-hidden="true"/>Добавить в вычисления</button>
      </section>}
    </section>
    {target && <section className="knowledge-article" data-commit={pinned.data?.commit} aria-label="Статья на момент запуска">
      <button onClick={onCloseTarget}>Закрыть статью</button>
      {!readable ? <p role="alert">{diagnosticText('0302_DOC_FULL_READ_REQUIRED: Для статьи нужно полное чтение проекта.')}</p> : pinned.error ? <p role="alert">{String(pinned.error)}</p>
        : pinned.data ? <>
          <h1>{pinned.data.path}</h1>
          <div className="markdown-preview"><Markdown skipHtml remarkPlugins={[remarkGfm, remarkMath]}
            rehypePlugins={[[rehypeKatex, { output: 'mathml' }]]}>{pinned.data.markdown}</Markdown></div>

          {!editing && <button onClick={() => void open(target.path)}>Открыть текущую статью</button>}
        </> : <p role="status">Чтение сохранённой статьи…</p>}
    </section>}
    {!target && reference && <ReferenceReader onOpenModel={onOpenModel} project={project} branch={branch}
      graph={branch.project.items?.[graph.definition.name]?.type==='PipelineDefinition' ? graph.definition.name : ''}
      target={reference} onSelect={setReference} onClose={() => setReference(null)} />}
    {!target && contextOpen && !reference && <Suspense fallback={<p>Загрузка контекста проекта…</p>}><ProjectContextView
      project={project} branch={branch} graph={graph} onGuide={setReference} /></Suspense>}
  </main>;
}
