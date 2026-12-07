import { shownJson } from './presentation.ts';
import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { projectUrl, request } from './api.ts';
import OllamaAccess from './ollama-access.tsx';
import type { ArticleTarget, Branch } from './api.ts';

type Client = 'Codex' | 'Claude Code';
type Credential = { id: string; project_id: string; audience: string; agent_id: string; scopes: string[]; expires: number; revoked?: number };
type Issued = Credential & { token: string };
const scopeNames: Record<string, string> = { read: 'Читать', fork: 'Создавать ветви', 'fork.project': 'Копировать в отдельный проект',
  edit: 'Редактировать', run: 'Запускать задания', 'docs.edit': 'Редактировать статьи' };

type PanelProps = {
  project: string; user: string; branch: Branch; space: string; selection?: Record<string, unknown>; onArticle: (target: ArticleTarget) => void };

export default function AgentAccess(props: PanelProps) {
  const compact = props.space === 'code';
  const [mode, setMode] = useState(compact ? 'ollama' : 'external');
  const { project, branch, space, selection } = props;
  const [copyStatus, setCopyStatus] = useState('');
  const workspaceId = space === 'code' && selection?.view === 'code-server' && typeof selection.workspace_id === 'string'
    ? selection.workspace_id : null;
  const ide = useQuery({ queryKey: ['agent-selection', project, workspaceId, branch.revision],
    enabled: !!workspaceId, refetchInterval: workspaceId ? 3000 : false,
    queryFn: () => request<{ current: boolean; selection: { file: string; sha256: string; version: number;
      revision: string; code_commit: string; position_encoding: string; line_base: number; range: unknown } | null }>(
      projectUrl(project) + '/workspaces/' + workspaceId + '/selection') });
  const context = { project_id: project, branch_id: branch.branch_id, revision: branch.revision, space,
    ...selection, ...(workspaceId && ide.data?.current && ide.data.selection?.revision === branch.revision
      ? { file_selection: ide.data.selection } : {}) };
  return <div className="panel-content agent-access"><label>Способ подключения<select value={mode} onChange={e => setMode(e.target.value)}>
    <option value="ollama">Чат в APS</option><option value="external">Внешний клиент</option></select></label>
    <details><summary>Контекст проекта</summary>
      {workspaceId && <p>{ide.error ? 'Выделение недоступно.' : ide.data?.selection && !ide.data.current
        ? 'Файл или ветвь изменились. Передайте выделение из IDE повторно.' : !ide.data?.selection
        ? 'В редакторе выполните «APS: Передать выделение в APS».' : 'Выделение из сохранённого файла IDE.'}</p>}
      <pre>{shownJson(context)}</pre>
      <button onClick={() => void navigator.clipboard.writeText(JSON.stringify(context, null, 2)).then(() => setCopyStatus('Контекст скопирован.'), () => setCopyStatus('Выделите и скопируйте контекст вручную.'))}>Скопировать контекст</button>{copyStatus && <p>{copyStatus}</p>}</details>
    {mode === 'ollama' ? <OllamaAccess project={project} user={props.user} branch={branch} context={context} compact={compact} onArticle={props.onArticle} /> : compact
      ? <details><summary>Настроить внешний клиент</summary><ExternalAccess {...props} /></details> : <ExternalAccess {...props} />}
  </div>;
}

function ExternalAccess({ project, branch }: PanelProps) {
  const [client, choose] = useState<Client>('Codex'), [ttl, setTTL] = useState(3600);
  const [scopes, setScopes] = useState(['read']);
  const [credential, setCredential] = useState<Issued | null>(null);
  const [message, setMessage] = useState(''), [busy, setBusy] = useState(false);
  const canGrant = (scope: string) => branch.access.capabilities.includes(scope) &&
    (scope !== 'docs.edit' || branch.access.read_paths.includes(''));
  const listing = useQuery({ queryKey: ['agent-credentials', project],
    queryFn: () => request<Credential[]>('/api/v1/tokens?' + new URLSearchParams({ project_id: project, audience: 'aps-mcp-v1' })),
    refetchInterval: 30000 });
  const endpoint = new URL('/mcp/', window.location.origin);
  if (endpoint.hostname === 'aps.localhost') endpoint.hostname = '127.0.0.1';
  const config = client === 'Codex'
    ? '[mcp_servers.aps]\nurl = ' + JSON.stringify(endpoint.href) + '\nbearer_token_env_var = "APS_MCP_TOKEN"'
    : JSON.stringify({ mcpServers: { aps: { type: 'http', url: endpoint.href, headers: { Authorization: 'Bearer ${APS_MCP_TOKEN}' } } } }, null, 2);
  async function copy(value: string, label: string) {
    try { await navigator.clipboard.writeText(value); setMessage(label); }
    catch { setMessage('Буфер обмена недоступен. Выделите значение и скопируйте его вручную.'); }
  }
  async function issue() {
    setBusy(true); setMessage('');
    try {
      const granted = await request<Issued>('/api/v1/tokens', { project_id: project, audience: 'aps-mcp-v1',
        agent_id: client === 'Codex' ? 'codex' : 'claude-code', scopes: scopes.filter(canGrant), ttl_seconds: ttl });
      setCredential(granted); setMessage('Токен создан. Передайте его клиенту через APS_MCP_TOKEN.');
    } catch (error) { setMessage(String(error) + '. Проверьте список выданных токенов.'); }
    finally { await listing.refetch(); setBusy(false); }
  }
  async function revoke(id: string) {
    setBusy(true); setMessage('');
    try {
      await request('/api/v1/tokens/' + encodeURIComponent(id), undefined, undefined, 'DELETE');
      if (credential?.id === id) setCredential(null);
      setMessage('Токен отозван.');
    } catch (error) { setMessage(String(error)); }
    finally { await listing.refetch(); setBusy(false); }
  }
  async function verifyToken() {
    if (!credential) return;
    setBusy(true); setMessage('');
    try {
      const response = await fetch('/mcp/', { method: 'POST', credentials: 'omit', redirect: 'error', headers: {
        Authorization: 'Bearer ' + credential.token, Accept: 'application/json, text/event-stream', 'Content-Type': 'application/json' },
        body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-11-25',
          capabilities: {}, clientInfo: { name: 'aps-browser-check', version: '1' } } }) });
      if (!response.ok) throw new Error('HTTP ' + response.status);
      const reply = await response.json();
      if (reply.result?.serverInfo?.name !== 'APS') throw new Error('Сервер APS не подтвердил протокол');
      setMessage('Браузер подключился к APS MCP · ' + reply.result.protocolVersion);
    } catch (error) { setMessage('Не удалось проверить подключение. ' + String(error)); } finally { setBusy(false); }
  }
  return <section>
    <label>Внешний клиент<select value={client} disabled={busy} onChange={event => { choose(event.target.value as Client); setCredential(null); setMessage(''); }}>
      <option>Codex</option><option>Claude Code</option></select></label>
    <label>{client === 'Codex' ? 'config.toml' : '.mcp.json'}<textarea readOnly value={config} rows={client === 'Codex' ? 3 : 9} /></label>
    <button onClick={() => void copy(config, 'Настройка клиента скопирована.')}>Скопировать настройку {client}</button>
    <fieldset disabled={busy || !listing.isSuccess}><legend>Доступ к проекту</legend>
      {Object.keys(scopeNames).filter(canGrant).map(scope =>
        <label key={scope}><input type="checkbox" checked={scopes.includes(scope)} disabled={scope === 'read'}
          onChange={event => setScopes(selected => event.target.checked ? [...selected, scope] : selected.filter(item => item !== scope))} /> {scopeNames[scope]}</label>)}
      <label>Срок токена<select value={ttl} onChange={event => setTTL(Number(event.target.value))}>
        <option value={600}>10 минут</option><option value={3600}>1 час</option><option value={86400}>1 день</option></select></label>
      <button onClick={() => void issue()}>Создать токен клиента</button>
    </fieldset>
    {credential && !listing.data?.some(row => row.id === credential.id && row.revoked) && <div>
      <label>APS_MCP_TOKEN<input type="password" readOnly value={credential.token} autoComplete="off" /></label>
      <button onClick={() => void copy(credential.token, 'Токен скопирован.')}>Скопировать токен</button>
      <button disabled={busy} onClick={() => void verifyToken()}>Проверить доступ к MCP</button>
    </div>}
    {listing.data?.length ? <ul>{listing.data.map(row => <li key={row.id}>{row.agent_id ?? 'MCP'} · {row.scopes.join(', ')} · {
      row.revoked ? 'отозван' : row.expires <= Date.now() / 1000 ? 'истёк' : 'до ' + new Date(row.expires * 1000).toLocaleString()}
      {!row.revoked && row.expires > Date.now() / 1000 && <button disabled={busy} onClick={() => void revoke(row.id)}>Отозвать доступ</button>}</li>)}</ul> : null}
    {listing.error && <p role="alert">{String(listing.error)}</p>}
    {message && <p role="status">{message}</p>}
  </section>;
}
