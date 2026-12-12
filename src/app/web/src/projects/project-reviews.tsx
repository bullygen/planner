import {readableName} from '../presentation.ts';
import { useState } from 'react';
import type { ReactNode } from 'react';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { projectUrl, request } from '../api.ts';
import { keyForTitle, restoredTitle } from './project-intent.ts';

type Review = { id: string; author: string; author_name?: string; reviewer_name?: string; source_branch: string; source_revision: string; base_revision: string;
  title: string; status: string; reviewer: string | null; decision_note: string | null; result_revision: string | null };
type Preview = { review: Review; target: string; additions: string[]; changed: string[]; conflicts: string[] };
const status: Record<string, string> = { OPEN: 'На рассмотрении', ACCEPTED: 'Принято', RETURNED: 'Возвращено автору' };

export default function ProjectReviews({ project, branch, revision, user, canPropose, owner, difference }: {
    project: string; branch: string; revision: string; user: string; canPropose: boolean; owner: boolean;
    difference: (before: string, after: string) => ReactNode }) {
  const root = projectUrl(project) + '/reviews', queries = useQueryClient();
  const slot = ['aps-review', user, project, branch, revision].join('/');
  const [title, setTitle] = useState(() => restoredTitle(slot)), [selected, setSelected] = useState(''), [note, setNote] = useState('');
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const list = useInfiniteQuery({ queryKey: ['reviews', project], initialPageParam: 0,
    queryFn: ({ pageParam }) => request<{ reviews: Review[]; next_offset: number | null }>(root + '?offset=' + pageParam),
    getNextPageParam: page => page.next_offset });
  const rows = list.data?.pages.flatMap(p => p.reviews) ?? [], row = rows.find(r => r.id === selected);
  const preview = useQuery({ queryKey: ['review', project, selected], enabled: !!row && row.status === 'OPEN',
    queryFn: () => request<Preview>(root + '/' + selected) });
  function choose(id: string) { setSelected(id); setNote(''); setError(''); }
  async function propose() {
    if (busy) return;
    setBusy(true); setError('');
    try {
      const result = await request<Review>(root, { title, branch, revision }, keyForTitle(sessionStorage, slot, title));
      sessionStorage.removeItem(slot);
      await list.refetch(); choose(result.id); setTitle('');
    } catch (reason) { setError(String(reason)); } finally { setBusy(false); }
  }
  async function decide(action: 'return' | 'accept') {
    if (busy || !row) return;
    setBusy(true); setError('');
    try {
      await request(root + '/' + selected + '/decision', { action, expected_target: preview.data?.target ?? row.base_revision, note });
      await Promise.all([list.refetch(), queries.invalidateQueries({ queryKey: ['history-branches', project] })]);
    } catch (reason) { setError(String(reason)); await preview.refetch(); } finally { setBusy(false); }
  }
  return <section aria-label="Предложения в main">
    {canPropose && <form onSubmit={e => { e.preventDefault(); void propose(); }}>
      <label>Название предложения<input required maxLength={256} value={title} onChange={e => setTitle(e.target.value)} /></label>
      <button disabled={busy}>Предложить в main</button></form>}
    {list.error ? <p role="alert">{String(list.error)}</p> : <>
      {!list.isPending && !rows.length && <p>Предложений нет.</p>}
      {rows.length > 0 && <label>Предложение<select aria-label="Предложение" value={selected} onChange={e => choose(e.target.value)}>
        <option value="">Выберите предложение</option>{rows.map(r => <option value={r.id} key={r.id}>{readableName(r.title, 'Предложение')}, {readableName(r.source_branch, 'Рабочая ветвь')}, {status[r.status]}</option>)}
      </select></label>}
      {list.hasNextPage && <button onClick={() => void list.fetchNextPage()}>Ещё предложения</button>}
      {row && <><p>{status[row.status]}, из {readableName(row.source_branch, 'рабочей ветви')} в main</p>
        <small>Автор, {readableName(row.author_name, 'Участник проекта')}</small>
        {row.reviewer && <small>Решение, {readableName(row.reviewer_name, 'Владелец проекта')}</small>}
        {row.decision_note && <p>{row.decision_note}</p>}
        {row.status === 'OPEN' && <>
          {preview.error ? <p role="alert">{String(preview.error)}</p> : preview.data && <>
            <p>Изменённые объекты, {preview.data.changed.map(name=>readableName(name,'Объект проекта')).join(', ')}</p>
            {!!preview.data.conflicts.length && <p role="alert">Требуется согласование, {preview.data.conflicts.map(name=>readableName(name,'Объект проекта')).join(', ')}</p>}
            <details><summary>Сравнить с исходным состоянием</summary>{difference(row.base_revision, row.source_revision)}</details>
            {preview.data.target !== row.base_revision && <details><summary>Сравнить с текущей main</summary>{difference(preview.data.target, row.source_revision)}</details>}
          </>}
          {owner && <><label>Пояснение автору<textarea value={note} maxLength={2000} onChange={e => setNote(e.target.value)} /></label>
            <button disabled={busy || !preview.data || !!preview.error || !!preview.data.conflicts.length} onClick={() => void decide('accept')}>Принять в main</button>
            <button disabled={busy} onClick={() => void decide('return')}>Вернуть автору</button></>}
        </>}
      </>}
    </>}
    {error && <p role="alert">{error}</p>}
  </section>;
}
