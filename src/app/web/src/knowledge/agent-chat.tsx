import { requestId } from '../request-id.ts';
import { diagnosticText, shownJson } from '../presentation.ts';
import { useEffect, useRef, useState } from 'react';
import ModelTimingRow from '../world/model-timing.tsx';
import type { ModelTiming } from '../world/model-timing.tsx';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiError, projectUrl, request } from '../api.ts';
import type { ArticleTarget, Branch } from '../api.ts';

type Receipt = { tool: string; status: string; receipt?: Record<string, unknown> };
type Turn = { id: string; status: string; request_key: string; prompt: string; context: Record<string, unknown>; tools: Receipt[]; usage: ModelTiming[]; answer?: string; error?: string };
type Chat = { id: string; version: number; expires: number; settings: { scopes: string[]; tool_names?: string[]; profile: { label: string }; model: { name: string } }; turns: Turn[] };
type Pending = { action: 'open' | 'ask'; chat: string; body: Record<string, unknown>; key: string };
type Local = { chat: string; prompt: string; pending?: Pending };
const states: Record<string, string> = { RUNNING: 'Модель обрабатывает вопрос', COMPLETE: 'Ответ получен',
  FAILED: 'Ошибка', CANCELLED: 'Вопрос отменён', INTERRUPTED: 'Обработка прервана' };

function ArticleReceipt({ tool, project, onArticle }: { tool: Receipt; project: string; onArticle: (target: ArticleTarget) => void }) {
  const [loading, setLoading] = useState(false), [error, setError] = useState('');
  const receipt = tool.receipt;
  if (tool.tool !== 'save_project_article' || !receipt) return null;
  if (receipt.status !== 'SAVED') return <p>Статья сохранена в личном черновике ({String(receipt.status)})</p>;
  const { path, commit } = receipt;
  if (typeof commit !== 'string') return null;
  async function open(sha: string) {
    if (typeof path === 'string') { onArticle({ path, commit: sha }); return; }
    setLoading(true); setError('');
    try {
      // Older tool receipts record the author's private draft ID and Git commit.
      const draft = await request<{ path: string }>(projectUrl(project) + '/doc-drafts/' + encodeURIComponent(String(receipt?.draft_id)));
      onArticle({ path: draft.path, commit: sha });
    } catch (reason) { setError(String(reason)); }
    finally { setLoading(false); }
  }
  return <div className="article-receipt" data-commit={commit}><strong>Сохранено в Git проекта</strong>
    <p>Доставка в момент квитанции: {receipt.sync_status === 'SYNCED' ? 'подтверждена' : 'без подтверждения'}</p>
    {(typeof path === 'string' || typeof receipt.draft_id === 'string') &&
      <button disabled={loading} onClick={() => void open(commit)}>Открыть {typeof path === 'string' ? path : 'статью'} в разделе «Документация»</button>}
    {error && <p role="alert">{error}</p>}
  </div>;
}

export default function AgentChat({ project, user, branch, context, profile, model, onArticle, compact = false }: { compact?: boolean; project: string; user: string; branch: Branch;
  context: Record<string, unknown>; onArticle: (target: ArticleTarget) => void; profile: string; model?: { name: string; digest: string | null } }) {
  const storage = 'aps-chat:' + user + ':' + project + ':' + branch.branch_id;
  const [local, setLocal] = useState<Local>(() => {
    try {
      const saved = JSON.parse(sessionStorage.getItem(storage) ?? 'null');
      if (typeof saved?.chat === 'string' && /^([0-9a-f]{32})?$/.test(saved.chat) && typeof saved.prompt === 'string'
          && (!saved.pending || ['open', 'ask'].includes(saved.pending.action) && /^([0-9a-f]{32})?$/.test(saved.pending.chat))) return saved;
    } catch { /* A damaged tab draft never submits a question. */ }
    return { chat: '', prompt: '' };
  });
  const live = useRef(local), mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const [scopes, setScopes] = useState(['read']), [busy, setBusy] = useState(false), [error, setError] = useState('');
  const [toolsMode, setToolsMode] = useState<'all' | 'selected' | 'text'>('all');
  const [chosenTools, setChosenTools] = useState<string[]>([]);
  const root = projectUrl(project) + '/agents/chats', queries = useQueryClient();
  const policy = JSON.stringify(branch.access);
  const listing = useQuery({ queryKey: ['personal-chats', user, project, branch.branch_id, policy],
    queryFn: () => request<{ chats: { id: string; model: string; profile: string; expires: number }[]; tool_scopes: Record<string, string[]> }>(root + '?' + new URLSearchParams({ branch_id: branch.branch_id })) });
  const canGrant = (scope: string) => branch.access.capabilities.includes(scope) &&
    (scope !== 'docs.edit' || branch.access.read_paths.includes(''));
  const granted = scopes.filter(canGrant);
  const availableTools = granted.flatMap(scope => listing.data?.tool_scopes?.[scope] ?? []).sort();
  const toolsForSession = toolsMode === 'selected' ? chosenTools.filter(name => availableTools.includes(name)) : [];
  const key = (id: string) => ['personal-chat', user, project, id, policy];
  const current = useQuery({ queryKey: key(local.chat), enabled: !!local.chat,
    queryFn: () => request<Chat>(root + '/' + local.chat), refetchInterval: q => busy || q.state.data?.turns.at(-1)?.status === 'RUNNING' ? 1000 : false });
  const chat = current.error ? undefined : current.data, last = chat?.turns.at(-1), expired = !!chat && chat.expires * 1000 <= Date.now();
  function retain(value: Local, required = false) {
    if (!mounted.current) return;
    live.current = value; setLocal(value);
    try { sessionStorage.setItem(storage, JSON.stringify(value)); }
    catch {
      const message = diagnosticText('1954_UI_CHAT_DRAFT_NOT_SAVED: Не удалось сохранить черновик вкладки. Освободите место перед отправкой.');
      if (required) throw new Error(message);
      setError(message);
    }
  }
  function accept(reply: Chat) {
    queries.setQueryData<Chat>(key(reply.id), previous => previous && previous.version > reply.version ? previous : reply);
  }
  async function submit(value: Pending) {
    if (busy) return;
    setBusy(true); setError('');
    try {
      const pending = live.current.pending ?? value;
      retain({ ...live.current, pending }, true);
      const reply = await request<Chat>(pending.action === 'open' ? root : root + '/' + pending.chat + '/turns', pending.body, pending.key);
      if (!mounted.current) return;
      accept(reply);
      retain({ ...live.current, chat: reply.id, pending: undefined,
        prompt: pending.action === 'ask' && live.current.prompt === pending.body.prompt ? '' : live.current.prompt });
      await listing.refetch();
    } catch (reason) {
      if (!mounted.current) return;
      if (reason instanceof ApiError && reason.status >= 400 && reason.status < 500) {
        retain({ ...live.current, pending: undefined }); if (local.chat) await current.refetch();
      }
      setError(String(reason));
    } finally { setBusy(false); }
  }
  async function control(path: string) {
    try { const value = await request<Chat>(root + '/' + local.chat + path, {});
      accept(value); await listing.refetch(); }
    catch (reason) { setError(String(reason)); }
  }
  return <section className="agent-chat" aria-label="Диалог с моделью">
    {model && <details><summary>Новый диалог</summary><fieldset disabled={busy || !!local.pending}>
      <legend>Новый разговор</legend><details open={compact ? undefined : true}><summary>Права инструментов</summary>{[['read', 'Чтение'], ['fork', 'Создание ветви'], ['fork.project', 'Копирование проекта'],
        ['edit', 'Редактирование'], ['run', 'Запуск заданий'], ['docs.edit', 'Правка статей']].filter(
        ([scope]) => canGrant(scope)).map(([scope, name]) =>
        <label key={scope}><input type="checkbox" disabled={scope === 'read'} checked={scopes.includes(scope)}
          onChange={e => setScopes(previous => e.target.checked ? [...previous, scope] : previous.filter(s => s !== scope))} /> {name}</label>)}
      <label>Инструменты диалога<select aria-label="Инструменты диалога" value={toolsMode} onChange={event => setToolsMode(event.target.value as typeof toolsMode)}>
        <option value="all">Все разрешённые</option><option value="selected">Выбрать инструменты</option><option value="text">Только текст</option>
      </select></label>
      {toolsMode === 'selected' && <fieldset><legend>Передавать модели</legend>{availableTools.map(name =>
        <label key={name}><input type="checkbox" checked={toolsForSession.includes(name)}
          onChange={event => setChosenTools(current => event.target.checked ? [...current, name] : current.filter(tool => tool !== name))} /> {name}</label>)}</fieldset>}
      <p>Один час, до 16 вопросов. На вопрос — 45 с и до четырёх вызовов MCP.</p></details>
      <button disabled={toolsMode === 'selected' && !toolsForSession.length} onClick={() => void submit({ action: 'open', chat: '', key: requestId(), body: { branch_id: branch.branch_id,
        profile, model: model.name, digest: model.digest, scopes: toolsMode === 'text' ? ['read'] : granted,
        ...(toolsMode === 'all' ? {} : { tool_names: toolsForSession }) } })}>Начать диалог</button>
    </fieldset></details>}
    {!!listing.data?.chats.length && <label>Личный диалог<select value={local.chat} disabled={busy || !!local.pending} onChange={e => {
      retain({ ...live.current, chat: e.target.value }); setError('');
    }}><option value="">Выберите диалог</option>{listing.data.chats.map(row => <option key={row.id} value={row.id}>{row.model}, {new Date(row.expires * 1000).toLocaleString()}</option>)}</select></label>}
    {chat && <><p>{chat.settings.model.name}{!compact && ', ' + chat.settings.scopes.join(', ')}, {expired ? 'закрыт' : 'до ' + new Date(chat.expires * 1000).toLocaleTimeString()}</p>
      {chat.settings.tool_names && <details><summary>Инструменты диалога ({chat.settings.tool_names.length})</summary>
        <p>{chat.settings.tool_names.join(', ') || 'Только текст'}</p></details>}
      {chat.turns.map(turn => <article key={turn.id}><p><strong>Вы</strong> {turn.prompt}</p>
        <small>{states[turn.status] ?? turn.status}{turn.error ? ', ' + turn.error : ''}</small>
        {turn.answer && <p className="chat-reply">{turn.answer}</p>}
        {turn.tools.map((tool, i) => <ArticleReceipt key={i} project={project} tool={tool} onArticle={onArticle} />)}
        <details><summary>Контекст и вызовы ({turn.tools.length})</summary>
          {turn.usage.map((call, i) => <ModelTimingRow key={i} call={call} index={i} />)}<pre>{shownJson(turn.context)}</pre>
          {turn.tools.map((tool, i) => <p key={i}>{tool.tool}, {tool.status} {tool.receipt && <><small> Квитанция MCP </small><code>{shownJson(tool.receipt)}</code></>}</p>)}</details>
      </article>)}
      {!expired && <><label>Вопрос модели<textarea value={local.prompt} onChange={e => retain({ ...live.current, prompt: e.target.value })} /></label>
        <button disabled={busy || !!local.pending || !local.prompt.trim() || last?.status === 'RUNNING'} onClick={() => void submit({ action: 'ask',
          chat: chat.id, key: requestId(), body: { version: chat.version, context, prompt: local.prompt } })}>{compact ? 'Отправить' : 'Отправить вопрос с контекстом'}</button>
        {last?.status === 'RUNNING' && <button onClick={() => void control('/turns/' + last.id + '/cancel')}>Отменить обработку вопроса</button>}
        <button onClick={() => void control('/close')}>Закрыть диалог</button></>}
    </>}
    {local.pending && !busy && <button onClick={() => void submit(local.pending!)}>Повторить неподтверждённый запрос</button>}
    {(error || current.error || listing.error) && <p role="alert">{error || String(current.error ?? listing.error)}</p>}
  </section>;
}
