import {MenuButton} from '../menu-button.tsx';
import BookOpen from 'lucide-react/icons/book-open';
import Folders from 'lucide-react/icons/folders';
import GitFork from 'lucide-react/icons/git-fork';
import Globe from 'lucide-react/icons/globe';
import Lock from 'lucide-react/icons/lock';
import { distinctTitles, readableName, shownJson } from '../presentation.ts';
import { useState } from 'react';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import type { Branch } from '../api.ts';
import { projectUrl, request } from '../api.ts';
import { keyForTitle, restoredTitle } from './project-intent.ts';

type Visibility = { revision: string | null; version: number };
type Source = { source_text: string; source_hash: string; source_path?: string; files?: Record<string, string>;
  manifest?: unknown; workspace?: { code_commit?: string } };
function snapshotText(path: string, text: string) {
  if (!/^(?:aps-project|bindings|physical_inputs|[\w-]+_inputs)\.json$/.test(path)) return text;
  try { return shownJson(JSON.parse(text)); }
  catch { return 'Не удалось прочитать данные этого файла.'; }
}
export function SoapTables({tables}: {tables: Branch['soap_tables']}) {
  if (!tables) return null;
  if (!tables.length) return <p>Для этого снимка таблицы SOAP не выбраны. Для запуска потребуются входы модели.</p>;
  return <details><summary>Таблицы SOAP ({tables.length})</summary>
    <ul>{tables.map(table => <li key={table.name}>{readableName(table.name,'Таблица SOAP')}, {table.size_bytes.toLocaleString('ru-RU')} байт</li>)}</ul>
  </details>;
}

export function SnapshotSource({ url }: { url: string }) {
  const [open, setOpen] = useState(false), [file, setFile] = useState('');
  const source = useQuery({ queryKey: ['snapshot-source', url], enabled: open, queryFn: () => request<Source>(url),
    staleTime: 0, gcTime: 0 });
  const value = source.error ? undefined : source.data;
  const files = value?.files ?? (value ? { [value.source_path ?? 'workflow.py']: value.source_text } : {});
  const selected = file || value?.source_path || Object.keys(files)[0];
  return <details onToggle={event => setOpen(event.currentTarget.open)}><summary>Код вычислений</summary>
    {open && source.isPending && <p role="status">Загрузка кода…</p>}
    {source.error && <p role="alert">{String(source.error)}</p>}
    {value && <><label>Файл<select value={selected} onChange={e => setFile(e.target.value)}>
      {Object.keys(files).map((name,i) => <option key={name} value={name}>{readableName(name,'Файл '+(i+1))}</option>)}</select></label>
      <pre>{snapshotText(selected, files[selected])}</pre>

      {value.manifest != null && <details><summary>aps-project.json</summary><pre>{shownJson(value.manifest)}</pre></details>}</>}
  </details>;
}

export function PublicationSettings({ project, revision, direct }: { project: string; revision: string; direct?: boolean }) {
  const queries = useQueryClient(), root = projectUrl(project) + '/visibility';
  const state = useQuery({ queryKey: ['visibility', project], queryFn: () => request<Visibility>(root) });
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  async function change(next: string | null) {
    if (!state.data || busy) return;
    setBusy(true); setError('');
    try {
      const result = await request<Visibility>(root, { revision: next, version: state.data.version }, undefined, 'PUT');
      queries.setQueryData(['visibility', project], result);
      await queries.invalidateQueries({ queryKey: ['public-projects'] });
    } catch (reason) { setError(String(reason)); await state.refetch(); } finally { setBusy(false); }
  }
  if (state.error) return <p role="alert">{String(state.error)}</p>;
  return <section aria-label="Публикация проекта" data-revision={state.data?.revision}>{!direct && <h3>Публикация проекта</h3>}
    <p role="status">{!state.data ? 'Проверяем доступ…' : state.data.revision ? (state.data.revision === revision ? 'Выбранный снимок опубликован' : 'Опубликован другой снимок') : 'Приватный проект'}</p>
    <p>Пользователи этой установки APS смогут открыть и скопировать выбранный снимок и код вычислений. Следующие правки останутся в ветви.</p>
    <MenuButton icon={Globe} label={direct ? state.data?.revision ? 'Обновить публикацию' : 'Сделать проект публичным' : 'Опубликовать выбранный снимок'} disabled={!revision || !state.data || busy || state.data.revision === revision} onClick={() => void change(revision)}/>
    {state.data?.revision && <MenuButton icon={Lock} label="Снять публикацию" disabled={busy} onClick={() => void change(null)}/>}
    {error && <p role="alert">{error}</p>}
  </section>;
}

export type Published = { id: string; title: string; revision: string };
export function ForkForm({ project, revision, user, onCopy, expanded }: { expanded?: boolean; project: string; revision: string; user: string; onCopy: (id: string, branch: string) => void }) {
  const slot = ['aps-copy', user, project, revision].join('/');
  const [title, setTitle] = useState(() => restoredTitle(slot)), [error, setError] = useState(''), [busy, setBusy] = useState(false);
  const queries = useQueryClient();
  async function submit() {
    if (busy) return;
    setBusy(true); setError('');
    try {
      const result = await request<{ project_id: string }>(projectUrl(project) + '/forks', { revision, title }, keyForTitle(sessionStorage, slot, title));
      const opened = await request<{branch_id:string}>(projectUrl(result.project_id) + '/personal-branch', {});
      sessionStorage.removeItem(slot);
      await queries.invalidateQueries({ queryKey: ['projects'] });
      onCopy(result.project_id, opened.branch_id);
    } catch (reason) { setError(String(reason)); } finally { setBusy(false); }
  }
  const form = <><p>Копию сможете открыть вы и приглашённые участники. Вы станете владельцем.</p>
    <form onSubmit={e => { e.preventDefault(); void submit(); }}><label>Название копии<input required maxLength={256} value={title}
      disabled={busy} onChange={e => setTitle(e.target.value)} /></label><MenuButton icon={GitFork} label="Создать независимый проект" disabled={busy}/></form>
    {error && <p role="alert">{error}</p>}</>;
  return expanded ? form : <details><summary>Форк в мой проект</summary>{form}</details>;
}
export function PublicCatalogue({ search, onOpen }: { search: string; onOpen: (project: Published) => void }) {
  const listing = useInfiniteQuery({ queryKey: ['public-projects', search], initialPageParam: '', refetchOnMount: 'always',
    queryFn: ({ pageParam }) => request<{ projects: Published[]; next_after: string | null }>(
      '/api/v1/public-projects?' + new URLSearchParams({ after: pageParam, search })), getNextPageParam: page => page.next_after });
  return <section aria-label="Публичные проекты"><h2>Публичные проекты</h2>
    {listing.error ? <p role="alert">{String(listing.error)}</p> : <>
      <ul className="project-list">{distinctTitles(listing.data?.pages.flatMap(p => p.projects) ?? []).map(row => <li key={row.id}>
        <div><strong>{row.title}</strong></div>
        <MenuButton icon={BookOpen} label="Открыть публикацию" onClick={() => onOpen(row)}/></li>)}</ul>
      {listing.data && !listing.data.pages[0].projects.length && <p>{search ? 'По этому запросу публикаций нет.' : 'Опубликованных проектов нет.'}</p>}
      {listing.hasNextPage && <button onClick={() => void listing.fetchNextPage()}>Ещё публикации</button>}
    </>}
  </section>;
}

export function PublishedProject({ info, user, onBack, onCopy }: { info: Published; user: string; onBack: () => void; onCopy: (id: string, branch: string) => void }) {
  const root = projectUrl(info.id) + '/published/' + encodeURIComponent(info.revision);
  const access = useQuery({ queryKey: ['published-access', info.id, info.revision],
    queryFn: () => request<{ scope_key: string }>(root + '/status'), refetchInterval: 4000, refetchIntervalInBackground: true, gcTime: 0 });
  const view = useQuery({ queryKey: ['published', info.id, info.revision, access.data?.scope_key], enabled: !!access.data && !access.error,
    queryFn: () => request<{ project: Branch['project']; soap_tables?: Branch['soap_tables']; title: string; revision: string;
      full_read: boolean; active_workflow: string | null }>(root), gcTime: 0 });
  return <main className="projects project-history"><header><h1>Опубликованный проект</h1><MenuButton icon={Folders} label="К проектам" onClick={onBack}/></header>
    {access.error || view.error ? <p role="alert">{String(access.error ?? view.error)}</p> : view.data && <><h2>{view.data.title}</h2>

      <details><summary>Снимок конфигурации</summary><pre>{shownJson(view.data.project)}</pre></details>
      <SoapTables tables={view.data.soap_tables} />
      {view.data.full_read && view.data.active_workflow && <SnapshotSource url={root + '?graph=' + encodeURIComponent(view.data.active_workflow)} />}
      {view.data.full_read && <ForkForm project={info.id} revision={info.revision} user={user} onCopy={onCopy} />}
    </>}
  </main>;
}
