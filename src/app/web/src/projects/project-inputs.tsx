import { useRef, useState } from 'react';
import { useInfiniteQuery } from '@tanstack/react-query';
import { projectUrl, request } from '../api.ts';
import { useProjectEvents } from './project-events.ts';
import { fileChoices, inputFilename, readableName } from '../presentation.ts';

export type FileRef = { sha256: string; size_bytes: number; role?: string; [key: string]: unknown };
type Input = { filename: string; reference: FileRef };
type Page = { inputs: Input[]; next_after: string | null; can_upload: boolean };

export function useProjectInputs(project: string) {
  const root = projectUrl(project) + '/inputs';
  const files = useInfiniteQuery({ queryKey: ['project-inputs', project], initialPageParam: '', gcTime: 0,
    queryFn: ({ pageParam }) => request<Page>(root + '?after=' + encodeURIComponent(pageParam)),
    getNextPageParam: page => page.next_after,
    select: ({pages}) => ({
      canUpload: pages[0].can_upload,
      choices: fileChoices(pages.flatMap(page => page.inputs)),
    }) });
  return {root, files, choices: files.error ? [] : files.data?.choices ?? []};
}

export default function ProjectInputs({ project, csrf, onBack }: { project: string; csrf: string; onBack: () => void }) {
  useProjectEvents(project);
  const {root, files, choices} = useProjectInputs(project);
  const chooser = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null), [filename, setFilename] = useState('');
  const [selected, setSelected] = useState<Input>(), [error, setError] = useState(''), [busy, setBusy] = useState(false);
  async function upload() {
    if (!file || !filename.trim() || busy) return;
    setBusy(true); setError('');
    try {
      const query = new URLSearchParams({ filename, size_bytes: String(file.size) });
      const response = await fetch(root + '?' + query, { credentials: 'same-origin',
        method: 'POST', body: file, headers: { 'X-CSRF-Token': csrf, 'Content-Type': file.type || 'application/octet-stream' } });
      const value = await response.json();
      if (!response.ok) throw Error(readableName(value.message ?? value.code, 'Не удалось загрузить файл'));
      const stored = response.headers.get('X-APS-Input-Name');
      setSelected({ filename: stored ? decodeURIComponent(stored) : filename, reference: value });
      await files.refetch();
    } catch (reason) { setError(String(reason)); } finally { setBusy(false); }
  }
  return <main className="projects project-history"><header><h1>Входные файлы проекта</h1><button onClick={onBack}>К проектам</button></header>
    {files.error ? <p role="alert">{String(files.error)}</p> : files.data && <>
      {files.data.canUpload && <form onSubmit={e => { e.preventDefault(); void upload(); }}>
        <input ref={chooser} type="file" aria-label="Научный файл" hidden onChange={e => {
          const next = e.target.files?.[0] ?? null;
          setFile(next); setFilename(next ? inputFilename(next.name) : '');
        }} />
        <button type="button" disabled={busy} onClick={() => chooser.current?.click()}>Выбрать научный файл</button>
        {file && <label>Имя файла в проекте<input required value={filename} onChange={e => setFilename(e.target.value)} /></label>}
        <button disabled={busy || !file || !filename.trim()}>{busy ? 'Загрузка…' : 'Загрузить файл'}</button></form>}
      <ul>{choices.map(v => <li key={v.reference.sha256}>
        <button onClick={() => setSelected(v)}>{v.title}</button>, {v.reference.size_bytes} байт</li>)}</ul>
      {files.hasNextPage && <button onClick={() => void files.fetchNextPage()}>Ещё файлы</button>}
      {selected && <section data-file-hash={selected.reference.sha256}><h2>{choices.find(v => v.reference.sha256 === selected.reference.sha256)?.title ?? inputFilename(selected.filename)}</h2><p>{selected.reference.size_bytes} байт</p>
        {inputFilename(selected.filename) === selected.filename &&
          <button onClick={async () => {
            try { await navigator.clipboard.writeText(selected.filename); setError(''); }
            catch { setError('Выделите имя файла и скопируйте его.'); }
          }}>Скопировать имя для Python</button>}
      </section>}
      {error && <p role="alert">{error}</p>}
    </>}
  </main>;
}
