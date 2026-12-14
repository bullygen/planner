import { shownJson } from '../presentation.ts';
import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { projectUrl, request } from '../api.ts';
import OllamaAccess from './ollama-access.tsx';
import type { ArticleTarget, Branch } from '../api.ts';

import Copy from 'lucide-react/icons/copy';
import KeyRound from 'lucide-react/icons/key-round';
import Eye from 'lucide-react/icons/eye';
import EyeOff from 'lucide-react/icons/eye-off';
import Unplug from 'lucide-react/icons/unplug';
import Plug from 'lucide-react/icons/plug';
import Terminal from 'lucide-react/icons/terminal';
import { MenuButton } from '../menu-button.tsx';
import { clientSettings, copyText, verifyAccess, type Client } from './mcp.ts';
import './agent-access.css';

type Credential = { id: string; project_id: string; audience: string; agent_id: string; scopes: string[]; expires: number; revoked?: number };
type Issued = Credential & { token: string };
const scopeNames: Record<string, string> = { read: 'Читать', fork: 'Создавать ветви', 'fork.project': 'Копировать в отдельный проект',
  edit: 'Редактировать', run: 'Запускать задания', 'docs.edit': 'Редактировать статьи' };

type PanelProps = {
  project: string; user: string; branch: Branch; space: string; selection?: Record<string, unknown>; onArticle: (target: ArticleTarget) => void };

export default function AgentAccess(props: PanelProps) {
  const compact = props.space === 'code';
  const [mode, setMode] = useState('external');
  const { project, branch, space, selection } = props;
  const [copyStatus, setCopyStatus] = useState('');
  const workspaceId = space === 'code' && selection?.view === 'editor' && typeof selection.workspace_id === 'string'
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
    <option value="external">Внешний клиент MCP</option><option value="ollama">Чат в APS</option></select></label>
    {mode === 'ollama' ? <OllamaAccess project={project} user={props.user} branch={branch} context={context} compact={compact} onArticle={props.onArticle} />
      : <ExternalAccess key={JSON.stringify([props.user, project, branch.branch_id])} {...props} />}
    <details><summary>Контекст проекта</summary>
      {workspaceId && <p>{ide.error ? 'Выделение недоступно.' : ide.data?.selection && !ide.data.current
        ? 'Файл или ветвь изменились. Передайте выделение из IDE повторно.' : !ide.data?.selection
        ? 'Выделите фрагмент кода в IDE и передайте его агенту.' : 'Выделение из сохранённого файла IDE.'}</p>}
      <pre>{shownJson(context)}</pre>
      <MenuButton icon={Copy} label="Скопировать контекст" onClick={()=>void copyText(JSON.stringify(context,null,2),'Контекст скопирован.', setCopyStatus)}/>
      {copyStatus && <p>{copyStatus}</p>}</details>
  </div>;
}

const rights = (scopes: string[]) => scopes.map(s => scopeNames[s]).filter(Boolean).join(', ').toLowerCase();

function ExternalAccess({ project, branch }: PanelProps) {
  const [client, choose] = useState<Client>('Codex'), [ttl, setTTL] = useState(3600);
  const [terminal,setTerminal] = useState(navigator.platform.startsWith('Win') ? 'powershell' : 'bash');
  const [preset,setPreset] = useState('read'), [custom,setCustom] = useState(['read']);
  const [credential, setCredential] = useState<Issued | null>(null);
  const [message, setMessage] = useState(''), [busy, setBusy] = useState(false), [reveal,setReveal] = useState(false);
  const available = Object.keys(scopeNames).filter(scope => branch.access.capabilities.includes(scope) &&
    (scope !== 'docs.edit' || branch.access.read_paths.includes('')));
  const scopes = preset === 'all' ? available : preset === 'custom' ? available.filter(scope => custom.includes(scope)) : ['read'];
  const listing = useQuery({ queryKey: ['agent-credentials', project],
    queryFn: () => request<Credential[]>('/api/v1/tokens?' + new URLSearchParams({ project_id: project, audience: 'aps-mcp-v1' })),
    refetchInterval: 30000 });
  const active = listing.data?.filter(item => !item.revoked && item.expires > Date.now()/1000) ?? [];
  const visible = credential && active.some(item=>item.id===credential.id) ? credential : null;
  const { config, command, probe, url } = clientSettings(client, terminal);
  const prompt = 'Через MCP aps вызови operator_guide и inspect_project с branch_id=' + JSON.stringify(branch.branch_id) +
    '. Расскажи, какие объекты и действия доступны в этой ветви. Ничего не меняй и не запускай.';
  function reset() { setCredential(null); setReveal(false); setMessage(''); }
  const copy = (text:string,message:string) => () => void copyText(text,message,setMessage);
  async function issue() {
    reset(); setBusy(true);
    try {
      const granted = await request<Issued>('/api/v1/tokens', { project_id: project, audience: 'aps-mcp-v1',
        agent_id: client === 'Codex' ? 'codex' : 'claude-code', scopes, ttl_seconds: ttl });
      setCredential(granted);
    } catch (error) { setMessage(String(error) + '. Проверьте список выданных токенов.'); }
    finally { await listing.refetch(); setBusy(false); }
  }
  async function revoke(id: string) {
    setBusy(true); setMessage('');
    try {
      await request('/api/v1/tokens/' + encodeURIComponent(id), undefined, undefined, 'DELETE');
      if (credential?.id === id) reset();
      setMessage('Токен отозван.');
    } catch (error) { setMessage(String(error)); }
    finally { await listing.refetch(); setBusy(false); }
  }
  async function check() {
    if (!visible) return;
    setBusy(true); setMessage('');
    try {
      const granted = await verifyAccess(visible.token, project, branch.branch_id);
      setMessage('Браузер прочитал ветвь ' + branch.branch_id + '. Клиент может ' + rights(granted) + '. Проверьте клиент командой /mcp.');
    } catch (error) { setMessage('Ошибка проверки MCP. ' + (error instanceof Error ? error.message : String(error))); }
    finally { setBusy(false); }
  }
  return <section className="mcp-setup">
    <div className="mcp-row">
      <label>Внешний клиент<select value={client} disabled={busy} onChange={event => { reset(); choose(event.target.value as Client); }}>
        <option>Codex</option><option>Claude Code</option></select></label>
      <label>Терминал<select value={terminal} onChange={event=>setTerminal(event.target.value)}>
        <option value="bash">Bash</option><option value="powershell">PowerShell 7.3+</option></select></label>
    </div>
    <div className="mcp-row">
      <label>Доступ к проекту<select value={preset} disabled={busy} onChange={event => { reset(); setPreset(event.target.value); }}>
        <option value="read">Только чтение</option>
        {available.length > 1 && <><option value="all">Все доступные действия</option><option value="custom">Выбрать действия</option></>}
      </select></label>
      <label>Срок токена<select disabled={busy} value={ttl} onChange={event => { reset(); setTTL(Number(event.target.value)); }}>
        <option value={600}>10 минут</option><option value={3600}>1 час</option><option value={86400}>1 день</option></select></label>
    </div>
    {preset==='custom' && <div className="mcp-options">{available.map(scope =>
      <label key={scope}><input type="checkbox" checked={scopes.includes(scope)} disabled={busy||scope==='read'}
        onChange={event => { reset(); setCustom(event.target.checked ? [...custom,scope] : custom.filter(item=>item!==scope)); }}/>
        {scopeNames[scope]}</label>)}</div>}
    {preset==='all' && <p>Клиент сможет {rights(scopes)}.</p>}
    {window.location.protocol === 'http:' && !window.isSecureContext && <small>HTTP не шифрует токен и данные. Используйте доверенную сеть.</small>}
    {listing.error && <p role="alert">{String(listing.error)}</p>}
    {!visible ? <>
      <p>Запустите {client} из терминала на своём компьютере. Установите клиент и войдите в него заранее.</p>
      <MenuButton className="mcp-primary" icon={KeyRound} label="Создать токен клиента" disabled={busy||!listing.isSuccess} onClick={()=>void issue()}/>
    </> : <>
      <ol>
        <li>Вставьте команду в терминал на своём компьютере. Нажмите Enter.
          <MenuButton className="mcp-primary" icon={Terminal} label="Скопировать команду" onClick={copy(command,'Команда скопирована.')}/>
          <details><summary>Показать команду</summary>
            <textarea aria-label="Команда запуска" readOnly rows={4} value={command} onFocus={e=>e.target.select()}/>
          </details>
        </li>
        <li>Вставьте токен в запрос «Токен APS» и нажмите Enter. Ввод скрыт. Не отправляйте токен в чат.
          <div className="mcp-buttons">
            <MenuButton icon={KeyRound} label="Скопировать токен" onClick={copy(visible.token,'Токен скопирован.')}/>
            <MenuButton compact icon={reveal?EyeOff:Eye} label={reveal?'Скрыть токен':'Показать токен'} onClick={()=>setReveal(!reveal)}/>
          </div>
          {reveal && <input aria-label="APS_MCP_TOKEN" type="text" readOnly value={visible.token} autoComplete="off" onFocus={e=>e.target.select()}/>}
        </li>
        <li>В чате {client} проверьте подключение командой <code>/mcp</code>. Попросите агента прочитать ветвь <b>{branch.branch_id}</b>.
          <MenuButton icon={Copy} label="Скопировать первый запрос" onClick={copy(prompt,'Первый запрос скопирован.')}/>
          <details><summary>Показать запрос</summary><p>{prompt}</p></details>
        </li>
      </ol>
      <small>Настройка действует для этого запуска. Скопируйте токен до закрытия панели или изменения доступа.</small>
      <MenuButton icon={Plug} label="Проверить доступ к MCP" onClick={()=>void check()} disabled={busy}/>
    </>}
    {message && <p role="status">{message}</p>}
    <details><summary>Проверить связь с компьютера</summary>
      <p>Клиент подключается прямо к серверу APS. Браузер можно закрыть. Выполните проверку в том же терминале, где запускаете {client}.</p>
      <textarea readOnly aria-label="Проверка соединения" rows={2} value={probe} onFocus={e=>e.target.select()}/>
      <MenuButton icon={Copy} label="Скопировать проверку" onClick={copy(probe,'Команда проверки скопирована.')}/>
      <p>Без токена ожидается ответ APS 401 с кодом AUTH_REQUIRED. Если ответа нет, проверьте адрес сервера, VPN и прокси терминала.</p>
    </details>
    <details><summary>Ручная настройка</summary>
      <p>{url}</p>
      <label>{client === 'Codex' ? 'config.toml' : '.mcp.json'}<textarea readOnly value={config} rows={client==='Codex'?3:9}/></label>
      <MenuButton icon={Copy} label={'Скопировать настройку '+client} onClick={copy(config,'Настройка клиента скопирована.')}/>
      <p>Перед запуском клиента задайте переменную окружения <code>APS_MCP_TOKEN</code> с личным токеном.</p>
    </details>
    {active.length>0 && <><h3>Действующие токены</h3>
      <ul>{active.map(row=><li key={row.id}><div>
        <b>{row.agent_id==='codex'?'Codex':row.agent_id==='claude-code'?'Claude Code':'MCP'}</b> до {new Date(row.expires*1000).toLocaleString()}
        <small>{rights(row.scopes)}</small></div>
        <MenuButton compact icon={Unplug} label="Отозвать доступ" disabled={busy} onClick={()=>void revoke(row.id)}/>
      </li>)}</ul></>}
  </section>;
}
