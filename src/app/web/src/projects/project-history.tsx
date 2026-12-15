import {MenuButton} from '../menu-button.tsx';
import FileChartColumn from 'lucide-react/icons/file-chart-column';
import Folders from 'lucide-react/icons/folders';
import GitBranch from 'lucide-react/icons/git-branch';
import GitFork from 'lucide-react/icons/git-fork';
import RemoveResult from './result-removal.tsx';
import { runTitle, when, readableName, shownJson, technicalField } from '../presentation.ts';
import { useState } from 'react';
import X from 'lucide-react/icons/x';
import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { branchUrl, projectUrl, request } from '../api.ts';
import type { Branch } from '../api.ts';
import { useProjectEvents } from './project-events.ts';
import { SoapTables, ForkForm, PublicationSettings, SnapshotSource } from './project-publication.tsx';
import ProjectReviews from './project-reviews.tsx';
import SavedResult from '../workflow/saved-result.tsx';

export const branchPattern = /^[A-Za-z0-9][A-Za-z0-9_\-]{0,79}$/;
type BranchInfo = { id: string; head_revision: string; owner_name: string | null; owner: string; protected: boolean };
type Revision = { id: string; parent_id: string | null; author: string; author_name: string | null; created_at: string };
type Preview = { text: string; truncated: boolean };
type Change = { path: string; kind: string; before: Preview | null; after: Preview | null };
const runStatus:Record<string,string> = {
  COMPLETE:'Готово', FAILED:'Ошибка', CANCELLED:'Отменено', PAUSED:'Приостановлено',
  RUNNING:'Выполняется', WAITING_RESOURCE:'Ожидание ресурсов', QUEUED:'В очереди',
  UNKNOWN_EXTERNAL_OUTCOME:'Нужно проверить результат на установке',
};
type Run = { can_delete: boolean; revision:string; created_at: string; object_name: string; id: string; operation: string; status: string; code_commit: string | null };

function RevisionRuns({ project, branch, revision }: { project: string; branch: string; revision?: string }) {
  const [job, setJob] = useState('');
  const listing = useInfiniteQuery({ queryKey: ['history-runs', project, branch, revision], initialPageParam: 0,
    queryFn: ({ pageParam }) => request<{ runs: Run[] }>(branchUrl(project, branch) + '/runs?' + new URLSearchParams({
      ...(revision ? { revision } : {}), offset: String(pageParam), limit: '20' })),
    getNextPageParam: (page, _, offset) => page.runs.length === 20 ? offset + 20 : undefined });
  const result = useQuery({ queryKey: ['history-job', project, revision, job], enabled: !!job && !!listing.data?.pages.some(page=>page.runs.some(row=>row.id===job)),
    queryFn: () => request<{ revision: string; result: unknown }>(projectUrl(project) + '/jobs/' + job + '/result') });
  const runs = listing.data?.pages.flatMap(page => page.runs) ?? [];
  if (listing.error) return <p role="alert">{String(listing.error)}</p>;
  const selected = runs.find(row=>row.id === job);
  return <section aria-label={revision ? 'Запуски состояния проекта' : 'Расчёты ветви'}>
    {revision && <h3>Запуски этого состояния проекта</h3>}
    {listing.isPending ? <p>Загрузка…</p> : !runs.length && <p>Заданий нет.</p>}
    {runs.map(run => <p key={run.id} data-run={run.id}>{runTitle(run)} · {when(run.created_at)} · {runStatus[run.status] ?? run.status}{' '}
      {run.status === 'COMPLETE' && <MenuButton icon={FileChartColumn} label="Открыть результат" onClick={() => setJob(job === run.id ? '' : run.id)}/>}
      {run.can_delete && <RemoveResult project={project} job={run.id} revision={run.revision} title={runTitle(run)+' · '+when(run.created_at)}/>}</p>)}
    {listing.hasNextPage && <button onClick={() => void listing.fetchNextPage()}>Ещё задания</button>}
    {selected && (result.error ? <p role="alert">{String(result.error)}</p> : result.data?.revision === selected.revision &&
      <SavedResult result={result.data.result} />)}
  </section>;
}

function Difference({ project, before, after }: { project: string; before: string; after: string }) {
  const comparison = useInfiniteQuery({ queryKey: ['history-diff', project, before, after], initialPageParam: 0,
    queryFn: ({ pageParam }) => request<{ changes: Change[]; next_offset: number | null }>(projectUrl(project) + '/compare?' +
      new URLSearchParams({ before, after, offset: String(pageParam) })), getNextPageParam: page => page.next_offset });
  if (comparison.error) return <p role="alert">{String(comparison.error)}</p>;
  if (!comparison.data) return <p>Загрузка изменений…</p>;
  const changes = comparison.data.pages.flatMap(page => page.changes)
    .filter(change=>!change.path.split('/').some(technicalField) || /^\/model_inputs\/soap\/[^/]+\/sha256$/.test(change.path));
  const preview = (value: Preview | null) => {
    if (!value) return '—';
    try { return shownJson(JSON.parse(value.text)); }
    catch { return readableName(value.text, 'Изменено') + (value.truncated ? '…' : ''); }
  };
  return <section aria-label="Изменённые поля">{changes.length ? <table>
    <thead><tr><th>Поле</th><th>Было</th><th>Стало</th></tr></thead><tbody>
      {changes.map(row => {
        const table = row.path.startsWith('/model_inputs/soap/') ? row.path.split('/')[3].replaceAll('~0', '~') : null;
        const changedBytes = table && row.path.endsWith('/sha256');
        return <tr key={row.path}><th scope="row">{table ? 'Таблица SOAP, ' + table : <code>{readableName(row.path)}</code>}</th>
          {changedBytes ? <td colSpan={2}>Изменилось содержимое файла</td> : <>
            <td><code>{preview(row.before)}</code></td><td><code>{preview(row.after)}</code></td></>}
        </tr>;
      })}
    </tbody></table> : <p>Доступные поля совпадают.</p>}
    {comparison.hasNextPage && <button onClick={() => void comparison.fetchNextPage()}>Ещё изменения</button>}
  </section>;
}

function BranchHistory({ project, branch, branches, canPublish, user, onOpen, onCopy }: {
  project: string; branch: BranchInfo; branches: BranchInfo[]; canPublish: boolean; user: string; onOpen: (branch: string) => void; onCopy: (id: string, branch: string) => void }) {
  const [chosen, setChosen] = useState(''), [base, setBase] = useState('');
  const [anchor, setAnchor] = useState(branch.head_revision);
  const [name, setName] = useState(''), [busy, setBusy] = useState(false), [error, setError] = useState('');
  const [showRuns, setShowRuns] = useState(false);
  const [showReviews, setShowReviews] = useState(false);
  const history = useInfiniteQuery({ queryKey: ['project-history', project, anchor],
    initialPageParam: anchor, queryFn: ({ pageParam }) =>
      request<{ revisions: Revision[]; next_revision: string | null }>(projectUrl(project) + '/revisions/' + pageParam + '/history'),
    getNextPageParam: page => page.next_revision });
  const rows = history.data?.pages.flatMap(page => page.revisions) ?? [];
  const revision = chosen || anchor, current = rows.find(row => row.id === revision);
  const snapshot = useQuery({ queryKey: ['history-snapshot', project, branch.id, revision],
    queryFn: () => request<Branch>(branchUrl(project, branch.id) + '?revision=' + encodeURIComponent(revision)) });
  if (history.error || snapshot.error) return <p role="alert">{String(history.error ?? snapshot.error)}</p>;
  if (!current || !snapshot.data) return <p>Загрузка истории…</p>;
  const compareTo = base || current.parent_id;
  const candidates = new Map(rows.map(row => [row.id, when(row.created_at)]));
  for (const b of branches) candidates.set(b.head_revision, 'Сейчас, ' + readableName(b.id));
  if (current.parent_id && !candidates.has(current.parent_id)) candidates.set(current.parent_id, 'До изменения');
  async function fork() {
    setBusy(true); setError('');
    try {
      await request(projectUrl(project) + '/branches', { revision, branch_id: name }, 'history-' + revision + '-' + name);
      onOpen(name);
    } catch (reason) { setError(String(reason)); } finally { setBusy(false); }
  }
  return <section>
    {anchor !== branch.head_revision && <button onClick={() => { setAnchor(branch.head_revision); setChosen(''); setBase(''); }}>Показать последние изменения</button>}
    <label>Состояние проекта<select value={revision} onChange={e => { setChosen(e.target.value); setBase(''); }}>
      {rows.map(row => <option key={row.id} value={row.id}>{when(row.created_at)}, {readableName(row.author_name, 'Участник проекта')}</option>)}
    </select></label>
    {history.hasNextPage && <button onClick={() => void history.fetchNextPage()}>Ранее сохранённые изменения</button>}
    <p>Сохранено {when(current.created_at)}, {readableName(current.author_name, 'Участник проекта')}</p>

    <details><summary>Снимок конфигурации</summary><pre>{shownJson(snapshot.data.project)}</pre></details>
    <SoapTables tables={snapshot.data.soap_tables} />
    {snapshot.data.access.read_paths.includes('') && snapshot.data.active_workflow && <SnapshotSource key={revision}
      url={branchUrl(project, branch.id) + '/workflow?' + new URLSearchParams({ revision, object_name: snapshot.data.active_workflow })} />}
    <label>Сравнить с состоянием<select value={compareTo ?? ''} onChange={e => setBase(e.target.value)}>
      {!current.parent_id && <option value="">Выберите состояние</option>}
      {Array.from(candidates, ([id, label]) => id !== revision && <option key={id} value={id}>{label}</option>)}
    </select></label>
    {compareTo && <Difference project={project} before={compareTo} after={revision} />}
    {snapshot.data.access.read_paths.includes('') && <details open={showRuns} onToggle={e => setShowRuns(e.currentTarget.open)}>
      <summary>Вычисления</summary>{showRuns && <RevisionRuns key={revision} project={project} branch={branch.id} revision={revision} />}
    </details>}
    {snapshot.data.access.capabilities.includes('fork') && <form onSubmit={e => { e.preventDefault(); void fork(); }}>
      <label>Имя новой ветви<input value={name} required maxLength={80} pattern={branchPattern.source} onChange={e => setName(e.target.value)} /></label>
      <MenuButton icon={GitFork} label="Создать ветвь из этого состояния" disabled={busy}/></form>}
    {error && <p role="alert">{error}</p>}
    {snapshot.data.access.read_paths.includes('') && snapshot.data.access.capabilities.includes('fork.project') &&
      <ForkForm key={revision} project={project} revision={revision} user={user} onCopy={onCopy} />}
    {canPublish && <PublicationSettings project={project} revision={revision} />}
    <details open={showReviews} onToggle={e => setShowReviews(e.currentTarget.open)}><summary>Совместные изменения</summary>
      {showReviews && <ProjectReviews key={revision} project={project} branch={branch.id} revision={revision} user={user} owner={canPublish}
        canPropose={branch.owner === user && !branch.protected && revision === branch.head_revision && snapshot.data.access.capabilities.includes('edit')}
        difference={(before, after) => <Difference project={project} before={before} after={after} />} />}</details>
  </section>;
}

type HistoryProps = {
  project: string; title: string; canPublish: boolean; user: string; onBack: () => void;
  onOpen: (branch: string) => void; onCopy: (id: string, branch: string) => void;
};

export default function ProjectHistory(props: HistoryProps) {
  useProjectEvents(props.project);
  return <HistoryPanel {...props}/>;
}

export function HistoryPanel({ project, title, canPublish, user, onBack, onOpen, onCopy, active, openGit }: HistoryProps & {
  active?: Branch; openGit?: () => void;
}) {
  const [branch, setBranch] = useState(active?.branch_id ?? 'main');
  const [runs, showRuns] = useState(false);
  const listing = useInfiniteQuery({ queryKey: ['history-branches', project], initialPageParam: '',
    queryFn: ({ pageParam }) => request<{ branches: BranchInfo[]; next_after: string | null }>(projectUrl(project) +
      '/branches?after=' + encodeURIComponent(pageParam)), getNextPageParam: page => page.next_after });
  const all = listing.data?.pages.flatMap(page => page.branches) ?? [];
  // The current branch may be beyond the first page.
  if (active && !all.some(row => row.id === active.branch_id)) all.unshift({
    id: active.branch_id, head_revision: active.head_revision, protected: active.protected,
    owner: active.is_branch_owner ? user : '', owner_name: active.is_branch_owner ? 'Вы' : null,
  });
  const selected = all.find(row => row.id === branch) ?? all[0];
  return <section className="projects project-history"><header><h1>{title}, История</h1>
    <MenuButton icon={active ? X : Folders} label={active ? "Закрыть историю" : "К проектам"} onClick={onBack}/></header>
    {openGit && <div className="git-context">
      <button onClick={openGit}>История Git в IDE</button>
      <span>Ctrl+S сохраняет файлы в личном Git. «Применить вычисления» переносит изменения в ветвь проекта.</span>
    </div>}
    {listing.error ? <p role="alert">{String(listing.error)}</p> : selected && <>
      <label>Ветвь проекта<select value={selected.id} onChange={e => setBranch(e.target.value)}>
        {all.map(row => <option key={row.id} value={row.id}>{row.id} · {row.protected ? 'защищена' : row.owner === user ? 'моя' : readableName(row.owner_name ?? row.owner,'Участник')}</option>)}
      </select></label>
      {listing.hasNextPage && <button onClick={() => void listing.fetchNextPage()}>Ещё ветви</button>}
      <MenuButton icon={GitBranch} label="Открыть ветвь" onClick={() => onOpen(selected.id)}/>
      {(!active || active.access.read_paths.includes('')) && <details open={runs} onToggle={e=>showRuns(e.currentTarget.open)}>
        <summary>Результаты ветви</summary>
        {runs && <RevisionRuns key={selected.id} project={project} branch={selected.id}/>}
      </details>}
      <BranchHistory key={selected.id} project={project} branch={selected} branches={all} canPublish={canPublish} user={user} onOpen={onOpen} onCopy={onCopy} />
    </>}
  </section>;
}
