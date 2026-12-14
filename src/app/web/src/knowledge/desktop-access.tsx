import { useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import Copy from 'lucide-react/icons/copy';
import Eye from 'lucide-react/icons/eye';
import EyeOff from 'lucide-react/icons/eye-off';
import KeyRound from 'lucide-react/icons/key-round';
import Monitor from 'lucide-react/icons/monitor';
import Plug from 'lucide-react/icons/plug';
import Unplug from 'lucide-react/icons/unplug';
import X from 'lucide-react/icons/x';
import { request } from '../api.ts';
import { MenuButton } from '../menu-button.tsx';
import { copyText, desktopSettings, rights, scopeNames, verifyDesktop } from './mcp.ts';
import './agent-access.css';

type Connection = { id: string; created: number; last_used: number | null; expires: number; revoked: number; scopes: string[] };
const prompt = 'Через MCP aps вызови list_projects и покажи доступные проекты по названиям. ' +
  'Уточни, какой выбрать для этого чата. Ничего не меняй и не запускай.';
const date = (seconds: number) => new Date(seconds * 1000).toLocaleString('ru-RU');

export function DesktopButton({ user }: { user: string }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [opened, open] = useState(false);
  return <>
    <MenuButton icon={Monitor} label="Codex Desktop" onClick={()=>{open(true); dialog.current?.showModal();}}/>
    <dialog className="agent-access desktop-dialog" ref={dialog} onClose={()=>open(false)} aria-labelledby="desktop-title">
      <div className="desktop-title"><h2 id="desktop-title">Codex Desktop</h2>
        <MenuButton compact icon={X} label="Закрыть" onClick={()=>dialog.current?.close()}/></div>
      {opened && <DesktopAccess user={user}/>}
    </dialog>
  </>;
}

export function DesktopAccess({ user }: { user: string }) {
  const listing = useQuery({queryKey: ['desktop-credentials', user], refetchInterval: 30000,
    queryFn: () => request<Connection[]>('/api/v1/tokens?audience=aps-desktop-v1')});
  const [issued, setIssued] = useState<{id:string; token:string} | null>(null);
  const [busy, setBusy] = useState(false), [adding, add] = useState(false);
  const [message, report] = useState(''), [show, reveal] = useState(false);
  const [preset, choose] = useState('read'), [custom, change] = useState(['read']);
  const available = Object.keys(scopeNames);
  const scopes = preset==='all' ? available : preset==='custom' ? custom : ['read'];
  const active = listing.data?.filter(item=>!item.revoked && item.expires>Date.now()/1000) ?? [];
  const visible = issued && active.some(item=>item.id===issued.id) ? issued : null;
  const settings = visible && desktopSettings(visible.token);
  const copy = (text:string) => () => void copyText(text,'Скопировано.',report);
  async function perform(action:()=>Promise<void>) {
    setBusy(true); report('');
    try { await action(); }
    catch (error) { report(error instanceof Error ? error.message : String(error)); }
    finally { await listing.refetch(); setBusy(false); }
  }
  function issue() {
    void perform(async ()=>{
      const grant = await request<Connection & {token:string}>('/api/v1/tokens/desktop',{scopes});
      setIssued(grant); add(false); reveal(false);
    });
  }
  function revoke(id: string) {
    void perform(async ()=>{
      await request('/api/v1/tokens/'+encodeURIComponent(id),undefined,undefined,'DELETE');
      if (issued?.id===id) { setIssued(null); reveal(false); }
      report('Доступ отозван.');
    });
  }
  return <section className="mcp-setup desktop-access">
    <p>Подключите APS один раз. В любом чате Codex выберите проект по названию.</p>
    <p>Доступ действует во всех ваших проектах в пределах ваших прав. После 90 дней без обращений он отключится.</p>
    {listing.error && <p role="alert">{String(listing.error)}</p>}
    {!listing.data && !listing.error && <p>Проверяем подключения…</p>}
    {listing.data && (active.length===0 || adding) && <>
      <label>Права Codex<select value={preset} disabled={busy} onChange={event=>choose(event.target.value)}>
        <option value="read">Только чтение</option>
        <option value="all">Все доступные действия</option>
        <option value="custom">Выбрать действия</option>
      </select></label>
      {preset==='custom' && <div className="mcp-options">{available.map(scope=>
        <label key={scope}><input type="checkbox" checked={custom.includes(scope)} disabled={busy||scope==='read'}
          onChange={event=>change(event.target.checked ? [...custom,scope] : custom.filter(item=>item!==scope))}/>
          {scopeNames[scope]}</label>)}</div>}
      {preset==='all' && <p>Codex сможет {rights(scopes)}.</p>}
      <small>Ключ сохранится на вашем компьютере в открытом виде.
        {window.location.protocol==='http:' && ' HTTP не шифрует ключ и данные. Используйте доверенную сеть.'}</small>
      <div className="mcp-buttons">
        <MenuButton icon={KeyRound} className="mcp-primary" label="Создать подключение" disabled={busy} onClick={issue}/>
        {adding && <MenuButton icon={X} label="Отмена" disabled={busy} onClick={()=>add(false)}/>}
      </div>
    </>}
    {visible && settings && <>
      <ol>
        <li>В настройках Codex откройте <code>~/.codex/config.toml</code>. Вставьте в конец файла скопированный блок и сохраните.
          Если раздел <code>[mcp_servers.aps]</code> уже есть, замените его.
          <div className="mcp-buttons">
            <MenuButton className="mcp-primary" icon={Copy} label="Скопировать настройку" onClick={copy(settings.config)}/>
            <MenuButton icon={show?EyeOff:Eye} compact label={show?'Скрыть настройку':'Показать настройку'} onClick={()=>reveal(!show)}/>
          </div>
          {show && <textarea aria-label="Настройка с ключом" readOnly rows={5} value={settings.config} onFocus={e=>e.target.select()}/>}
        </li>
        <li>В <b>Settings</b> откройте <b>MCP servers</b> и нажмите <b>Restart</b>. В чате введите <code>/mcp</code> и найдите <b>aps</b>.</li>
      </ol>
      <small>Скопированная настройка содержит личный ключ. Не вставляйте её в чат или файлы проекта. Скопируйте её до закрытия панели.</small>
      <details>
        <summary>Настроить через Add server</summary>
        <p>В разделе <b>MCP servers</b> нажмите <b>Add server</b>. Введите имя <b>aps</b>, выберите <b>Streamable HTTP</b>.</p>
        <p>URL <code>{settings.url}</code></p>
        <p>В <b>HTTP Headers</b> добавьте <code>Authorization</code>. Вставьте значение вместе с Bearer. Нажмите <b>Save</b>, затем <b>Restart</b>.</p>
        <div className="mcp-buttons">
          <MenuButton icon={Copy} label="Скопировать адрес" onClick={copy(settings.url)}/>
          <MenuButton icon={Copy} label="Скопировать заголовок" onClick={copy(settings.header)}/>
        </div>
      </details>
    </>}
    {active.length>0 && !adding && <>
      <div className="mcp-buttons">
        {visible && <MenuButton icon={Plug} label="Проверить доступ к MCP" disabled={busy} onClick={()=>void perform(async ()=>{
          await verifyDesktop(visible.token);
          report('Браузер получил список проектов. В Codex проверьте подключение командой /mcp.');
        })}/>}
        <MenuButton icon={Copy} label="Скопировать первый запрос" onClick={copy(prompt)}/>
      </div>
      <details><summary>Показать запрос</summary><p>{prompt}</p></details>
    </>}
    {message && <p role="status">{message}</p>}
    {active.length>0 && <>
      <h3>Подключения Codex Desktop</h3>
      <ul>{active.map(row=><li key={row.id}><div>
        <b>Создано {date(row.created)}</b>
        <small>{rights(row.scopes)}</small>
        <small>{row.last_used ? 'Последний запрос '+date(row.last_used) : 'Обращений пока нет'}</small>
      </div><MenuButton compact icon={Unplug} label="Отозвать доступ" disabled={busy} onClick={()=>revoke(row.id)}/></li>)}</ul>
      {!adding && <MenuButton icon={Monitor} label="Добавить компьютер" disabled={busy} onClick={()=>{
        choose('read'); change(['read']); setIssued(null); report(''); add(true);
      }}/>}
    </>}
  </section>;
}
