import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import rehypeKatex from 'rehype-katex';
import 'katex/dist/katex.min.css';
import { ApiError, projectUrl, request } from './api.ts';
import type { Catalogue } from './api.ts';
import type { Branch } from './api.ts';
import { ReferenceNavigation, ReferenceReader } from './reference.tsx';
import type { ReferenceTarget } from './reference.tsx';
import type { WorkingGraph } from './project-context-view.tsx';

const MarkdownEditor = lazy(() => import('./markdown-editor.tsx'));
const ProjectContextView = lazy(() => import('./project-context-view.tsx'));
type Contract = { id: string; description: string; role: string; input_types: string[]; result_types: string[];
  provider_id: string; provider_version: string; contract_version: string; parameters_schema: unknown };
type Index = { head: string | null; pages: string[]; can_edit: boolean; sync_status: string; sync_error: string | null;
  remote: { branch: string; synced_head: string | null } | null };
type Article = { path: string; commit: string; markdown: string; subject: { id: string } | null;
  generated_contract: Contract | null; review_required: boolean };
type Conflict = { draft_id: string; base: string; current: string; proposed: string; current_commit: string; path: string };

const groups = ['Объекты и приборы', 'Действия и время', 'Условия и ограничения', 'Данные и доставка', 'Научные оценки', 'Поиск и обучение'];
const roleGroups: Record<string, string> = { inspection: groups[0], configuration: groups[0], simulation: groups[1],
  scheduling: groups[1], constraints: groups[2], project: groups[3], export: groups[3], science: groups[4],
  observation: groups[4], optimization: groups[5], training: groups[5] };
const syncNames: Record<string, string> = { NOT_CONFIGURED: 'Remote не подключён', PENDING: 'Ожидает синхронизации',
  SYNCED: 'Синхронизировано с Git', ERROR: 'Ошибка синхронизации — локальная версия сохранена', CONFLICT: 'Внешняя ветвь изменилась' };

export default function Knowledge({ project, branch, graph, catalogue, user, initialSubject, onAdd }: {
  project: string; branch: Branch; graph: WorkingGraph; catalogue: Catalogue; user: string; initialSubject?: string; onAdd: (operation: string) => void;
}) {
  const base = projectUrl(project);
  const draftKey = `aps-doc-draft:${user}:${project}`;
  const restored = useMemo(() => {
    try { return JSON.parse(sessionStorage.getItem(draftKey) ?? 'null') as {
      path: string; markdown: string; baseCommit: string | null; subject: string } | null; }
    catch { return null; }
  }, [draftKey]);
  const [search, setSearch] = useState('');
  const [reference, setReference] = useState<ReferenceTarget | null>(null);
  const [contextOpen, setContextOpen] = useState(false);
  const [docSearch, setDocSearch] = useState('');
  useEffect(() => { const timer = setTimeout(() => setDocSearch(search), 250); return () => clearTimeout(timer); }, [search]);
  const index = useQuery({ queryKey: ['docs', project, docSearch], queryFn: () => request<Index>(base + '/docs?query=' + encodeURIComponent(docSearch)), refetchInterval: 4000 });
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
  const pending = useRef<{ body: string; key: string } | null>(null);
  useEffect(() => {
    if (editing) sessionStorage.setItem(draftKey, JSON.stringify({ path, markdown, baseCommit, subject }));
  }, [editing, draftKey, path, markdown, baseCommit, subject]);
  const contracts = Object.values(catalogue.public_operations) as Contract[];
  const contract = article?.subject?.id === subject ? article.generated_contract : contracts.find(item => item.id === subject);
  const matches = contracts.filter(item => (!group || (roleGroups[item.role] ?? groups[1]) === group)
    && JSON.stringify(item).toLowerCase().includes(search.toLowerCase()));
  useEffect(() => {
    if (editing || !article || !index.data?.head || article.commit === index.data.head) return;
    let stopped = false;
    void request<Article>(base + '/docs/' + article.path).then(value => {
      if (!stopped) { setArticle(value); setMarkdown(value.markdown); }
    }).catch(error => { if (!stopped) setMessage(String(error)); });
    return () => { stopped = true; };
  }, [base, editing, article?.path, article?.commit, index.data?.head]);

  async function open(name: string) {
    setReference(null);
    setContextOpen(false);
    setMessage('');
    try {
      const value = await request<Article>(base + '/docs/' + name);
      setArticle(value); setPath(name); setMarkdown(value.markdown); setSubject(value.subject?.id ?? '');
      setEditing(false); setConflict(null);
    } catch (error) { setMessage(String(error)); }
  }
  function edit(fresh: boolean) {
    setReference(null);
    setContextOpen(false);
    const value = fresh ? '# Новая статья\n\n' : article?.markdown ?? '';
    setMarkdown(value); setInitial(value); setEditorVersion(version => version + 1);
    setBaseCommit(fresh ? index.data?.head ?? null : article?.commit ?? null); setEditing(true); setConflict(null); setMessage('');
    if (fresh) { setArticle(null); setPath('notes.md'); }
  }
  async function save() {
    const body = { base_commit: baseCommit, markdown, subject: subject || null };
    const encoded = JSON.stringify({ path, ...body });
    if (pending.current?.body !== encoded) pending.current = { body: encoded, key: crypto.randomUUID() };
    setBusy(true); setMessage('');
    try {
      const receipt = await request<{ commit: string; sync_status: string }>(base + '/docs/' + path, body, pending.current.key);
      pending.current = null; setBaseCommit(receipt.commit); setEditing(false);
      sessionStorage.removeItem(draftKey);
      await index.refetch(); await open(path); setMessage('Статья сохранена в Git. Синхронизация выполняется отдельно.');
    } catch (error) {
      setMessage(String(error));
      if (error instanceof ApiError && error.body.draft_id && error.body.status === 'CONFLICT') {
        const draft = await request<Conflict>(base + '/doc-drafts/' + error.body.draft_id);
        setConflict(draft); setMessage('Версия изменилась. Ваш текст сохранён в личном черновике.');
      } else if (error instanceof ApiError && error.body.draft_id) {
        setMessage('Текст сохранён в личном черновике, но Git не подтвердил сохранение. Повторите отправку после восстановления службы.');
      }
    } finally { setBusy(false); }
  }
  return <main className="knowledge">
    <aside className="knowledge-navigation"><h2>Знания</h2>
      <button aria-pressed={contextOpen && !reference} onClick={() => { setContextOpen(true); setReference(null); }}>Текущий проект</button>
      <label>Поиск по справке<input value={search} onChange={event => setSearch(event.target.value)} /></label>
      <ReferenceNavigation project={project} query={docSearch} onSelect={setReference} />
      <div className="knowledge-groups">{groups.map(name => <button key={name} aria-pressed={group === name}
        onClick={() => setGroup(current => current === name ? null : name)}>{name}</button>)}</div>
      {(group || search) && <ul>{matches.map(item => <li key={item.id}><button onClick={() => { setContextOpen(false); setReference(null); setSubject(item.id); setArticle(null); }}>
        {item.id}</button></li>)}</ul>}
      <h3>Статьи проекта</h3><small>Общие для ветвей этого проекта</small>
      {index.error && <p role="alert">{String(index.error)}</p>}
      <ul>{index.data?.pages.map(name => <li key={name}><button disabled={editing} onClick={() => void open(name)}>{name}</button></li>)}</ul>
      <button disabled={!index.data?.can_edit || editing} onClick={() => edit(true)}>Новая статья</button>
      <p role="status">{syncNames[index.data?.sync_status ?? ''] ?? 'Проверка состояния Git…'}</p>
      {index.data?.remote && <small>Ветка: {index.data.remote.branch}</small>}
    </aside>
    <section className="knowledge-article" hidden={reference !== null || contextOpen}>
      <h1>{editing ? 'Редактирование статьи' : article?.path ?? contract?.id ?? 'От описания к действию'}</h1>
      {!article && !contract && !editing && <p>Выберите предметную группу или найдите операцию. Контракт берётся из установленного окружения;
        статьи проекта объясняют его применение и сохраняют авторские уточнения.</p>}
      {message && <p role="status">{message}</p>}
      {editing ? <>
        <label>Путь статьи<input value={path} onChange={event => setPath(event.target.value)} disabled={!!article} /></label>
        <label htmlFor="article-subject">Связать с операцией</label><select id="article-subject" value={subject} onChange={event => setSubject(event.target.value)}>
          <option value="">Общая статья</option>{contracts.map(item => <option key={item.id}>{item.id}</option>)}</select>
        <Suspense fallback={<p>Загрузка редактора…</p>}><MarkdownEditor key={editorVersion} initial={initial} onChange={setMarkdown} /></Suspense>
        <details><summary>Исходный Markdown</summary><label htmlFor="article-markdown">Markdown</label><textarea id="article-markdown" rows={10} value={markdown} onChange={event => setMarkdown(event.target.value)} />
          <button onClick={() => { setInitial(markdown); setEditorVersion(version => version + 1); }}>Применить к редактору</button></details>
        <h3>Предпросмотр</h3><div className="markdown-preview"><Markdown skipHtml remarkPlugins={[remarkGfm, remarkMath]}
          rehypePlugins={[[rehypeKatex, { output: 'mathml' }]]}>{markdown}</Markdown></div>
        {conflict && <section className="doc-conflict"><h3>Сравнение правок</h3>
          <div className="three-way">{[['Исходный текст', conflict.base], ['Принятая версия', conflict.current], ['Ваш текст', conflict.proposed]].map(([title, text], index) =>
            <div key={title}><label htmlFor={'doc-conflict-' + index}>{title}</label><textarea id={'doc-conflict-' + index} rows={8} value={text} readOnly /></div>)}</div>
          <p>Подготовьте итоговый текст в редакторе. Принятая версия будет заменена только после следующего сохранения.</p>
          <button onClick={() => { setBaseCommit(conflict.current_commit); setConflict(null); pending.current = null;
            setMessage('Исходная версия обновлена. Проверьте итоговый текст и сохраните его.'); }}>Использовать текущую версию как основу</button>
        </section>}
        <button disabled={busy || !!conflict} onClick={() => void save()}>Сохранить статью</button>
      </> : article && <>
        {article.review_required && <p role="alert">Контракт изменился. Объяснение требует проверки для текущей версии.</p>}
        <div className="markdown-preview"><Markdown skipHtml remarkPlugins={[remarkGfm, remarkMath]}
          rehypePlugins={[[rehypeKatex, { output: 'mathml' }]]}>{article.markdown}</Markdown></div>
        <small>Git commit: {article.commit}</small><button disabled={!index.data?.can_edit} onClick={() => edit(false)}>Редактировать статью</button>
      </>}
      {contract && <section className="generated-contract"><h2>Контракт операции</h2><p>{contract.description || 'Описание области применимости в контракте не задано.'}</p>
        <dl><dt>Поставщик</dt><dd>{contract.provider_id} {contract.provider_version}</dd><dt>Версия контракта</dt><dd>{contract.contract_version}</dd>
          <dt>Входы</dt><dd>{contract.input_types.join(', ')}</dd><dt>Результаты</dt><dd>{contract.result_types.join(', ')}</dd></dl>
        <p>Контракт установлен. Научная проверка и готовность входных данных здесь не подтверждаются.</p>
        <details><summary>Параметры из контракта</summary><pre>{JSON.stringify(contract.parameters_schema, null, 2)}</pre></details>
        <button onClick={() => onAdd(contract.id)}>Добавить операцию в граф</button>
      </section>}
    </section>
    {reference && <ReferenceReader project={project} target={reference} onSelect={setReference} onClose={() => setReference(null)} />}
    {contextOpen && !reference && <Suspense fallback={<p>Загрузка контекста проекта…</p>}><ProjectContextView
      project={project} branch={branch} graph={graph} onGuide={setReference} /></Suspense>}
  </main>;
}
