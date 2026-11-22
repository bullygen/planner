import { useState } from 'react';
import { useInfiniteQuery } from '@tanstack/react-query';
import { projectUrl, request } from './api.ts';
import { useProjectEvents } from './project-events.ts';

type Input = { filename: string; reference: { sha256: string; size_bytes: number; [key: string]: unknown } };
export default function ProjectInputs({ project, csrf, onBack }: { project: string; csrf: string; onBack: () => void }) {
  useProjectEvents(project);
  const root = projectUrl(project) + '/inputs';
  const files = useInfiniteQuery({ queryKey: ['project-inputs', project], initialPageParam: '', gcTime: 0,
    queryFn: ({ pageParam }) => request<{ inputs: Input[]; next_after: string | null; can_upload: boolean }>(root + '?after=' + encodeURIComponent(pageParam)),
    getNextPageParam: page => page.next_after });
  const [file, setFile] = useState<File | null>(null), [checksum, setChecksum] = useState('');
  const [selected, setSelected] = useState<Input>(), [error, setError] = useState(''), [busy, setBusy] = useState(false);
  async function upload() {
    if (!file || busy) return;
    setBusy(true); setError('');
    try {
      const query = new URLSearchParams({ filename: file.name, size_bytes: String(file.size) });
      const response = await fetch(root + (checksum ? '/' + checksum : '') + '?' + query, { credentials: 'same-origin',
        method: checksum ? 'PUT' : 'POST', body: file, headers: { 'X-CSRF-Token': csrf, 'Content-Type': file.type || 'application/octet-stream' } });
      const value = await response.json();
      if (!response.ok) throw Error(value.message ?? value.code);
      setSelected({ filename: file.name, reference: value }); await files.refetch();
    } catch (reason) { setError(String(reason)); } finally { setBusy(false); }
  }
  return <main className="projects project-history"><header><h1>Входные файлы проекта</h1><button onClick={onBack}>К проектам</button></header>
    {files.error ? <p role="alert">{String(files.error)}</p> : files.data && <>
      {files.data.pages[0].can_upload && <form onSubmit={e => { e.preventDefault(); void upload(); }}>
        <label>Научный файл<input type="file" required onChange={e => { setFile(e.target.files?.[0] ?? null); setChecksum(''); }} /></label>
        <label>Известный SHA-256 (необязательно)<input value={checksum} pattern="[0-9a-f]{64}" onChange={e => setChecksum(e.target.value.trim().toLowerCase())} /></label>
        <button disabled={busy || !file}>{busy ? 'Загрузка…' : 'Загрузить файл'}</button></form>}
      <ul>{files.data.pages.flatMap(p => p.inputs).map(v => <li key={v.reference.sha256}>
        <button onClick={() => setSelected(v)}>{v.filename}</button> · {v.reference.size_bytes} байт</li>)}</ul>
      {files.hasNextPage && <button onClick={() => void files.fetchNextPage()}>Ещё файлы</button>}
      {selected && <section data-file-hash={selected.reference.sha256}><h2>{selected.filename}</h2><p>{selected.reference.size_bytes} байт</p><button onClick={()=>void navigator.clipboard.writeText(JSON.stringify(selected.reference))}>Скопировать ссылку на файл</button></section>}
      {error && <p role="alert">{error}</p>}
    </>}
  </main>;
}
