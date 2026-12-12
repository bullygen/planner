import { readableName, when } from '../presentation.ts';
import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { projectUrl, request } from '../api.ts';

type Version = { commit: string; author: string; created_at: number; sync_status: string | null };
export type HistoricalArticle = { path: string; commit: string; markdown: string; sha256: string; subject: { id: string } | null };
const status: Record<string, string> = { SYNCED: 'Доставлена', PENDING: 'Ожидает синхронизации',
  ERROR: 'Ошибка доставки', CONFLICT: 'Конфликт с remote' };

export default function ArticleHistory({ project, path, head, canEdit, onRestore }: {
  project: string; path: string; head: string; canEdit: boolean;
  onRestore: (article: HistoricalArticle, baseCommit: string) => void;
}) {
  const [anchor, setAnchor] = useState<string | null>(null);
  const [offset, setOffset] = useState(0), [commit, setCommit] = useState('');
  const base = projectUrl(project), limit = 10;
  const history = useQuery({ queryKey: ['docs', project, 'history', path, anchor, offset],
    enabled: !!anchor, queryFn: () => request<{ versions: Version[]; next_offset: number | null }>(base + '/doc-history?' +
      new URLSearchParams({ path, revision: anchor!, offset: String(offset), limit: String(limit) })) });
  const selected = useQuery({ queryKey: ['docs', project, 'historical-article', path, commit], enabled: !!anchor && !!commit,
    queryFn: () => request<HistoricalArticle>(base + '/docs/' + path + '?' + new URLSearchParams({ revision: commit })) });
  function selectPage(n: number) { setOffset(n); setCommit(''); }
  return <details onToggle={event => {
    if (event.currentTarget.open) setAnchor(head);
    else { setAnchor(null); selectPage(0); }
  }}><summary>История статьи</summary>
    {anchor && <>
      {anchor !== head && <button onClick={() => { setAnchor(head); selectPage(0); }}>Показать последние изменения</button>}
      {history.isPending && <p role="status">Загрузка истории…</p>}
      {history.error && <p role="alert">{String(history.error)}</p>}
      <ul>{history.data?.versions.map(row => <li key={row.commit}>
        <button data-commit={row.commit} aria-pressed={commit === row.commit} aria-label={'Сохранено ' + when(row.created_at) + ', ' + readableName(row.author, 'Участник проекта')} onClick={() => setCommit(row.commit)}>
          {when(row.created_at)}</button>
        <small>{readableName(row.author, 'Участник проекта')}, {status[row.sync_status ?? ''] ?? 'Доставка не подтверждена'}</small>
      </li>)}</ul>
      {offset > 0 && <button onClick={() => selectPage(Math.max(0, offset - limit))}>К предыдущей странице</button>}
      {history.data?.next_offset != null && <button onClick={() => selectPage(history.data!.next_offset!)}>Ранее сохранённые изменения</button>}
      {commit && selected.data && !selected.error && <section>
        <label>Сохранённый текст Markdown<textarea readOnly value={selected.data.markdown} rows={7} /></label>
        <small>Операция {readableName(selected.data.subject?.id,'не указана')}</small>
        {canEdit && <button onClick={() => onRestore(selected.data!, anchor)}>Открыть этот текст в черновике</button>}
      </section>}
      {selected.error && <p role="alert">{String(selected.error)}</p>}
    </>}
  </details>;
}
