import {MenuButton} from '../menu-button.tsx';
import FileChartColumn from 'lucide-react/icons/file-chart-column';
import Folders from 'lucide-react/icons/folders';
import GitBranch from 'lucide-react/icons/git-branch';
import GitFork from 'lucide-react/icons/git-fork';
import RemoveResult from './result-removal.tsx';
import { runTitle, when, readableName, shownJson, technicalField } from '../presentation.ts';
import { useState } from 'react';
import History from 'lucide-react/icons/history';
import FileDiff from 'lucide-react/icons/file-diff';
import FileCode from 'lucide-react/icons/file-code';
import GitPullRequest from 'lucide-react/icons/git-pull-request';
import Globe from 'lucide-react/icons/globe';
import GitBranchPlus from 'lucide-react/icons/git-branch-plus';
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
  const runs = uniqueRows(listing.data?.pages.flatMap(page => page.runs) ?? []);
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

function uniqueRows<T extends {id:string}>(rows:T[]) {
  return [...new Map(rows.map(row=>[row.id,row])).values()];
}

function useBranches(project:string) {
  const listing = useInfiniteQuery({ queryKey: ['history-branches', project], initialPageParam: '',
    queryFn: ({ pageParam }) => request<{ branches: BranchInfo[]; next_after: string | null }>(projectUrl(project) +
      '/branches?after=' + encodeURIComponent(pageParam)), getNextPageParam: page => page.next_after });
  const all=uniqueRows(listing.data?.pages.flatMap(page => page.branches) ?? []);
  const more=listing.hasNextPage && <button disabled={listing.isFetching} onClick={() => void listing.fetchNextPage()}>Ещё ветви</button>;
  return {all,more,error:listing.error};
}

function useRevisions(project:string,anchor:string) {
  const history = useInfiniteQuery({ queryKey: ['project-history', project, anchor],
    initialPageParam: anchor, enabled:!!anchor, queryFn: ({ pageParam }) =>
      request<{ revisions: Revision[]; next_revision: string | null }>(projectUrl(project) + '/revisions/' + pageParam + '/history'),
    getNextPageParam: page => page.next_revision });
  const rows=uniqueRows(history.data?.pages.flatMap(page => page.revisions) ?? []);
  const options=rows.map((row,i)=><option key={row.id} value={row.id}>{i+1}. {when(row.created_at)}, {readableName(row.author_name,'Участник проекта')}</option>);
  const more=history.hasNextPage && <button disabled={history.isFetching} onClick={()=>void history.fetchNextPage()}>Ранее сохранённые изменения</button>;
  return {rows,options,more,error:history.error};
}

export function PublicationAccess({project}:{project:string}) {
  const [branch,setBranch]=useState('work'),[revision,setRevision]=useState('');
  const listing=useBranches(project);
  const selected=listing.all.find(b=>b.id===branch) ?? listing.all[0];
  const history=useRevisions(project,selected?.head_revision ?? '');
  const target=history.rows.find(row=>row.id===revision) ?? history.rows[0];
  return <section className="project-visibility"><h2>Публичный доступ</h2>
    {listing.error || history.error ? <p role="alert">{String(listing.error ?? history.error)}</p> :
      <div className="git-row">
        <label>Ветвь для публикации<select value={selected?.id ?? ''} onChange={e=>{setBranch(e.target.value);setRevision('');}}>
          {listing.all.map(b=><option key={b.id} value={b.id}>{b.id}</option>)}
        </select></label>{listing.more}
        <label>Снимок для публикации<select value={target?.id ?? ''} onChange={e=>setRevision(e.target.value)}>
          {history.options}
        </select></label>{history.more}
      </div>}
    <PublicationSettings direct project={project} revision={listing.error || history.error ? '' : target?.id ?? ''}/>
  </section>;
}

type HistoryProps = {
  project: string; title: string; canPublish: boolean; user: string; onBack: () => void;
  onOpen: (branch: string) => void; onCopy: (id: string, branch: string) => void;
  active?: Branch; openGit?: () => void;
};

const commands={
  branch:[GitBranchPlus,'Новая ветвь'],copy:[GitFork,'Форк в мой проект'],compare:[FileDiff,'Сравнить'],
  snapshot:[FileCode,'Снимок конфигурации'],runs:[FileChartColumn,'Вычисления'],
  reviews:[GitPullRequest,'Совместные изменения'],publish:[Globe,'Публикация проекта'],
} as const;
type Command = keyof typeof commands;

function BranchHistory({ project, branch, branches, canPublish, user, onOpen, onCopy, active }: HistoryProps & {
  branch: BranchInfo; branches: BranchInfo[];
}) {
  const [chosen, setChosen] = useState(''), [base, setBase] = useState('');
  const [anchor, setAnchor] = useState(branch.head_revision);
  const [name, setName] = useState(''), [busy, setBusy] = useState(false), [error, setError] = useState('');
  const [tool,setTool]=useState<Command | null>(active ? null : 'compare');
  const history=useRevisions(project,anchor);
  const revision = chosen || anchor, current = history.rows.find(row => row.id === revision);
  // Access to project fields is shared by branches. Only fetch the large
  // revision when inspecting its data, or on the standalone history page.
  const snapshot = useQuery({ queryKey: ['history-snapshot', project, branch.id, revision],enabled:!active || tool==='snapshot',
    queryFn: () => request<Branch>(branchUrl(project, branch.id) + '?revision=' + encodeURIComponent(revision)) });
  if (history.error) return <p role="alert">{String(history.error)}</p>;
  if (!current) return <p>Загрузка истории…</p>;
  const access=active?.access ?? snapshot.data?.access;
  const full=access?.read_paths.includes('');
  const compareTo = base || current.parent_id;
  const candidates = new Map(history.rows.map((row,i) => [row.id, (i+1)+'. '+when(row.created_at)]));
  for (const b of branches) candidates.set(b.head_revision, 'Сейчас, ' + readableName(b.id));
  if (current.parent_id && !candidates.has(current.parent_id)) candidates.set(current.parent_id, 'До изменения');
  async function fork() {
    setBusy(true); setError('');
    try {
      await request(projectUrl(project) + '/branches', { revision, branch_id: name }, 'history-' + revision + '-' + name);
      onOpen(name);
    } catch (reason) { setError(String(reason)); } finally { setBusy(false); }
  }
  function command(id:Command) {
    const [icon,label]=commands[id];
    return <MenuButton compact={!!active} icon={icon} label={label} aria-pressed={tool===id} disabled={busy} onClick={()=>setTool(tool===id?null:id)}/>;
  }
  return <section>
    {anchor !== branch.head_revision && <button onClick={() => { setAnchor(branch.head_revision); setChosen(''); setBase(''); }}>Показать последние изменения</button>}
    <label>Состояние проекта<select value={revision} disabled={busy} onChange={e => { setChosen(e.target.value); setBase(''); setError(''); }}>
      {history.options}
    </select></label>{history.more}
    <div className="git-tools" role="group" aria-label="Действия с выбранным состоянием">
      {access?.capabilities.includes('fork') && command('branch')}
      {full && access?.capabilities.includes('fork.project') && command('copy')}
      {command('compare')}
      {command('snapshot')}
      {full && command('runs')}
      {command('reviews')}
      {canPublish && command('publish')}
    </div>
    {active && tool && tool!=='runs' && tool!=='publish' && <h3>{commands[tool][1]}</h3>}
    {snapshot.error && <p role="alert">{String(snapshot.error)}</p>}
    {tool==='snapshot' && !snapshot.error && (snapshot.data ? <>
      <pre>{shownJson(snapshot.data.project)}</pre>
      <SoapTables tables={snapshot.data.soap_tables} />
      {full && snapshot.data.active_workflow && <SnapshotSource key={revision}
        url={branchUrl(project, branch.id) + '/workflow?' + new URLSearchParams({ revision, object_name: snapshot.data.active_workflow })} />}
    </> : <p role="status">Загрузка снимка…</p>)}
    {tool==='compare' && <>
      <label>Сравнить с состоянием<select value={compareTo ?? ''} onChange={e => setBase(e.target.value)}>
        {!current.parent_id && <option value="">Выберите состояние</option>}
        {Array.from(candidates, ([id, label]) => id !== revision && <option key={id} value={id}>{label}</option>)}
      </select></label>
      {compareTo && <Difference project={project} before={compareTo} after={revision} />}
    </>}
    {tool==='runs' && full && <RevisionRuns key={revision} project={project} branch={branch.id} revision={revision}/>}
    {tool==='branch' && access?.capabilities.includes('fork') && <form onSubmit={e=>{e.preventDefault();void fork();}}>
      <label>Имя новой ветви<input value={name} required maxLength={80} pattern={branchPattern.source} onChange={e=>setName(e.target.value)}/></label>
      <MenuButton icon={GitBranchPlus} label="Создать ветвь из этого состояния" disabled={busy}/></form>}
    {error && <p role="alert">{error}</p>}
    {tool==='copy' && full && access?.capabilities.includes('fork.project') &&
      <ForkForm expanded key={revision} project={project} revision={revision} user={user} onCopy={onCopy}/>}
    {tool==='publish' && canPublish && <PublicationSettings project={project} revision={revision}/>}
    {tool==='reviews' && access && <ProjectReviews key={revision} project={project} branch={branch.id} revision={revision} user={user} owner={canPublish}
      canPropose={branch.owner === user && !branch.protected && revision === branch.head_revision && access.capabilities.includes('edit')}
      difference={(before, after) => <Difference project={project} before={before} after={after} />}/>}
  </section>;
}

export default function ProjectHistory(props: HistoryProps) {
  useProjectEvents(props.project);
  return <HistoryPanel {...props}/>;
}

export function HistoryPanel(props: HistoryProps) {
  const {project,title,user,onBack,onOpen,active,openGit}=props;
  const [branch, setBranch] = useState(active?.branch_id ?? 'main');
  const [runs, showRuns] = useState(false);
  const {all,error,more}=useBranches(project);
  // The current branch may be beyond the first page.
  if (active && !all.some(row => row.id === active.branch_id)) all.unshift({
    id: active.branch_id, head_revision: active.head_revision, protected: active.protected,
    owner: active.is_branch_owner ? user : '', owner_name: active.is_branch_owner ? 'Вы' : null,
  });
  const selected = all.find(row => row.id === branch) ?? all[0];
  return <section className="projects project-history">
    {!active && <header><h1>{title}, История</h1><MenuButton icon={Folders} label="К проектам" onClick={onBack}/></header>}
    {error ? <p role="alert">{String(error)}</p> : selected && <>
      <div className="git-row">
        <label>Ветвь проекта<select value={selected.id} onChange={e => setBranch(e.target.value)}>
          {all.map(row => <option key={row.id} value={row.id}>{row.id} ({row.protected ? 'защищена' : row.owner === user ? 'моя' : readableName(row.owner_name ?? row.owner,'Участник')})</option>)}
        </select></label>{more}
        <MenuButton icon={GitBranch} label="Открыть ветвь" onClick={() => onOpen(selected.id)}/>
        {(!active || active.access.read_paths.includes('')) && <MenuButton compact={!!active} icon={FileChartColumn} label="Результаты ветви"
          aria-pressed={runs} onClick={()=>showRuns(!runs)}/>}
        {openGit && <MenuButton compact icon={History} label="История Git в IDE" onClick={openGit}/>}
      </div>
      {runs && <RevisionRuns key={selected.id} project={project} branch={selected.id}/>}
      <BranchHistory {...props} key={selected.id} branch={selected} branches={all}/>
    </>}
  </section>;
}
