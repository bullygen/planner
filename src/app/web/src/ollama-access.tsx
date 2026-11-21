import { useState } from 'react';
import ModelTimingRow from './model-timing.tsx';
import type { ModelTiming } from './model-timing.tsx';
import { useQuery } from '@tanstack/react-query';
import AgentChat from './agent-chat.tsx';
import type { ArticleTarget, Branch } from './api.ts';
import { projectUrl, request } from './api.ts';

type Profile = { id: string; label: string; origin: string };
type Model = { name: string; digest: string | null; quantization: string | null; parameter_size: string | null };
type Report = { status: string; reason?: string; model: Model & { ollama_version: string }; tool?: { id: string; sha256: string };
  calls: ModelTiming[]; num_ctx: number; num_predict: number };

export default function OllamaAccess({ project, user, branch, context, onArticle }: { project: string; user: string; branch: Branch; context: Record<string, unknown>; onArticle: (target: ArticleTarget) => void }) {
  const base = projectUrl(project) + '/agents/ollama';
  const [id, setId] = useState(''), [selected, select] = useState<Model | null>(null);
  const [report, setReport] = useState<Report | null>(null), [error, setError] = useState(''), [busy, setBusy] = useState(false);
  const profiles = useQuery({ queryKey: ['ollama-profiles', project], queryFn: () => request<{ profiles: Profile[] }>(base) });
  const current = profiles.data?.profiles.find(p => p.id === id);
  const models = useQuery({ queryKey: ['ollama-models', project, id], enabled: !!current, retry: false,
    queryFn: () => request<{ version: string; models: Model[] }>(base + '/' + encodeURIComponent(id) + '/models') });
  const matched = models.data?.models.find(row => row.name === selected?.name && row.digest === selected?.digest);
  function downloadReport(value: Report) {
    const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2) + '\n'], { type: 'application/json' }));
    const link = document.createElement('a'); link.href = url; link.download = 'aps-ollama-tool-check.json';
    link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  async function probe() {
    if (!matched) return;
    setBusy(true); setReport(null); setError('');
    try { setReport(await request<Report>(base + '/' + encodeURIComponent(id) + '/check', { model: matched.name, digest: matched.digest })); }
    catch (reason) { setError(String(reason)); } finally { setBusy(false); }
  }
  return <section aria-label="Подключение Ollama">
    {profiles.isPending && <p role="status">Загрузка профилей…</p>}
    {profiles.error && <p role="alert">{String(profiles.error)}</p>}
    {profiles.data && (profiles.data.profiles.length === 0 ? <p>Администратор ещё не настроил LAN-профиль Ollama.</p> : <>
      <label>Сервер Ollama<select disabled={busy} value={id} onChange={e => { setId(e.target.value); select(null); setReport(null); setError(''); }}>
        <option value="">Выберите сервер</option>{profiles.data.profiles.map(row => <option key={row.id} value={row.id}>{row.label} · {row.origin}</option>)}</select></label>
      {current && <><button disabled={busy || models.isFetching} onClick={() => { setReport(null); void models.refetch(); }}>Перечитать модели</button>
        {models.error && <p role="alert">{String(models.error)}</p>}
        {models.data && <><label>Модель Ollama<select value={matched?.name ?? ''} disabled={busy} onChange={e => {
          select(models.data.models.find(row => row.name === e.target.value) ?? null); setReport(null); setError(''); }}>
          <option value="">Выберите локальную модель</option>{models.data.models.map(row => <option key={row.name}>{row.name}</option>)}</select></label>
          <p>Ollama {models.data.version}{matched && <> · {matched.quantization ?? 'квантование неизвестно'} · {matched.digest ?? 'digest неизвестен'}</>}</p>
          {selected && !matched && <p role="alert">Модель изменилась. Выберите её версию заново.</p>}
          <p>Проверка передаёт выбранной модели задачу прочитать SHA-256 общедоступного руководства через MCP.</p>
          <button disabled={!matched || busy || !!models.error || models.isFetching} onClick={() => void probe()}>{busy ? 'Проверка модели…' : 'Проверить вызов инструмента'}</button>
        </>}
      </>}
      {error && <p role="alert">{error}</p>}
      {report && matched && <div role="status"><p>{report.status === 'VERIFIED_TOOL_ROUNDTRIP'
        ? 'Модель вызвала MCP и вернула SHA-256 документа.' : report.reason === 'no_tool_call_observed'
        ? 'Модель ответила без вызова инструмента.' : 'Модель объявлена для текстовых ответов.'}</p>
        {report.tool && <p>{report.tool.id} · <code>{report.tool.sha256}</code></p>}
        {report.calls.map((call, i) => <ModelTimingRow key={i} call={call} index={i} />)}
        <button onClick={() => downloadReport(report)}>Скачать протокол проверки</button></div>}
    </>)}
    <AgentChat project={project} user={user} branch={branch} context={context} onArticle={onArticle} profile={id} model={models.error ? undefined : matched} />
  </section>;
}
