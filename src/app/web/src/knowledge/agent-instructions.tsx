import {useState,type ReactNode} from 'react';
import ChevronDown from 'lucide-react/icons/chevron-down';
import Copy from 'lucide-react/icons/copy';
import Eye from 'lucide-react/icons/eye';
import EyeOff from 'lucide-react/icons/eye-off';
import Plug from 'lucide-react/icons/plug';
import Check from 'lucide-react/icons/check';
import {MenuButton} from '../menu-button.tsx';
import {diagnosticText} from '../presentation.ts';
import {checkRoute,claudeCommand,desktopSettings,firstPrompt,type Client} from './mcp.ts';

export type Settings={url:string;oauth?:{client_id:string;redirect_uri:string}|null};
export type Connection={id:string;name?:string;agent_id:Client;scopes:string[];project_id:string;
  created:number;expires:number;last_used?:number;revoked:number;connected_at?:number;context_at?:number;context_trace_id?:string;oauth?:boolean};
export const date=(seconds:number)=>new Date(seconds*1000).toLocaleString('ru-RU');

export function More({title,children}:{title:string;children:ReactNode}){
  return <details><summary><ChevronDown size={16} aria-hidden="true"/>{title}</summary>{children}</details>;
}

export function CopyValue({label,value,show=false,secret=false,primary=false}:{
  label:string;value:string;show?:boolean;secret?:boolean;primary?:boolean;
}){
  const [visible,reveal]=useState(show),[message,report]=useState('');
  async function copy(){
    try{await navigator.clipboard.writeText(value);report('Скопировано.');}
    catch{
      reveal(true);
      report(diagnosticText('1955_UI_CLIPBOARD_DENIED: Выделите текст в поле и скопируйте вручную.'));
    }
  }
  return <div className="mcp-copy">
    {(visible||show)&&<textarea readOnly wrap="off" autoComplete="off" rows={Math.min(5,value.split('\n').length)}
      aria-label={label} value={value} onFocus={e=>e.target.select()}/>}
    <div className="mcp-buttons">
      <MenuButton icon={Copy} className={primary?'mcp-primary':''} label={'Скопировать '+label} onClick={()=>void copy()}/>
      {!show&&<MenuButton compact icon={visible?EyeOff:Eye} label={(visible?'Скрыть ':'Показать ')+label}
        onClick={()=>{reveal(!visible);report('');}}/>}
      {secret&&visible&&<small>Содержит личный ключ.</small>}
    </div>
    {message&&<small role="status">{message}</small>}
  </div>;
}

export function Events({row}:{row:Connection}){
  return <>
    {row.connected_at&&<small><Check size={14} aria-hidden="true"/>Клиент подключён · {date(row.connected_at)}</small>}
    {row.context_at&&<small><Check size={14} aria-hidden="true"/>Получен вызов get_context · {date(row.context_at)}
      {row.context_trace_id&&<> · <code>{row.context_trace_id}</code></>}</small>}
  </>;
}

export function Instructions({client,terminal,settings,token,shared,current}:{
  client:Client;terminal:string;settings:Settings;token?:string;shared:boolean;current?:Connection;
}){
  const [status,report]=useState(''),[busy,checking]=useState(false);
  const {url,oauth}=settings;
  const {header,config}=desktopSettings(token??'',url);
  const address=<CopyValue label="адрес" value={url} show/>;
  const key=token&&<CopyValue label="ключ" value={token} secret/>;
  const bearer=token&&<CopyValue label="заголовок" value={header} secret/>;
  async function check(){
    checking(true);report('');
    try{await checkRoute(url);report('Сервер доступен из браузера.');}
    catch(e){report(e instanceof TypeError?'Проверьте сеть и сертификат сервера APS.':String(e));}
    finally{checking(false);}
  }
  return <>
    <h3>3. Настройте клиент</h3>
    {client==='codex-desktop'?<>
      <p>В Codex откройте Settings / MCP servers / Add server. Укажите имя <b>aps</b>, выберите Streamable HTTP и вставьте URL.</p>
      {address}
      <p>В HTTP Headers добавьте <code>Authorization</code> и значение вместе с Bearer. Нажмите Save, затем Restart.</p>
      {bearer}
      <p>В локальном чате проверьте <b>aps</b> командой <code>/mcp</code>.</p>
      <More title="Вариант с личным config.toml">
        <p>Достаточно одного способа настройки. В <code>~/.codex/config.toml</code> добавьте блок или замените существующий <code>[mcp_servers.aps]</code>. Ключ хранится в файле открытым текстом. Затем нажмите Restart.</p>
        {token&&<CopyValue label="настройку" value={config} secret/>}
      </More>
    </>:client==='claude-code'?<>
      <p>Запустите команду в рабочей папке на своём компьютере. На запрос «Токен APS» вставьте ключ. Ввод скрыт.</p>
      <CopyValue label="команду" value={claudeCommand(url,terminal)} primary/>
      {key}
      <p>В открывшейся сессии Claude Code введите <code>/mcp</code> и найдите <b>aps</b>. Ранее открытая сессия сохраняет прежнюю настройку.</p>
      <More title="Адрес сервера">{address}</More>
    </>:client==='open-webui'?<>
      <p>Администратор Open WebUI открывает Settings / Integrations / Tools и добавляет <b>aps</b> типа MCP (Streamable HTTP). Используйте адрес APS, доступный с сервера Open WebUI.</p>
      {address}
      {['localhost','127.0.0.1','[::1]','aps.localhost'].includes(new URL(url).hostname)&&
        <p>Этот адрес локальный. Для другого узла или контейнера откройте APS по доступному ему сетевому адресу.</p>}
      {shared?oauth?<>
        <p>Задайте публичный WebUI URL в Settings / General. Укажите ID подключения <b>aps</b> и выберите OAuth 2.1 (Static). Введите Client ID и Client Secret от администратора APS. Оставьте OAuth Server URL пустым. Сверьте адрес возврата.</p>
        <CopyValue label="Client ID" value={oauth.client_id} show/>
        <CopyValue label="адрес возврата" value={oauth.redirect_uri} show/>
        <p>Если видите Check OAuth Discovery, выполните проверку. Нажмите Register Client, затем Save. Сохраните прежний ID. Каждый пользователь входит в APS и разрешает свои действия отдельно.</p>
      </>:<p>Для общего сервера администратор должен настроить персональный OAuth 2.1 в APS. Личный ключ для общей интеграции не подходит.</p>:<>
        <p>В личной установке выберите Bearer. В поле API Key или Key вставьте только ключ, без слова Bearer. Нажмите Verify Connection и Save.</p>
        {key}
      </>}
      {(!shared||oauth)&&<p>В чате выберите модель Ollama с вызовом инструментов. В меню «+ / Tools» включите aps. При запросе войдите в APS и вернитесь в чат.</p>}
    </>:<>
      <p>Клиент должен поддерживать удалённый MCP. В его настройках добавьте сервер.</p>
      <CopyValue label="имя" value="aps" show/>
      {address}
      <CopyValue label="транспорт" value="Streamable HTTP" show/>
      <p>Авторизация Bearer. Для поля Authorization скопируйте значение с Bearer. Для поля токена нужен только ключ.</p>
      {bearer}{key}
      {oauth&&<p>Если администратор зарегистрировал этот клиент через OAuth, пройдите персональный вход в APS.</p>}
      <p>Обновите список инструментов и включите aps. Для отключения отзовите доступ в APS и удалите запись в клиенте.</p>
    </>}
    <h3>4. Проверьте подключение</h3>
    {(!shared||oauth)&&<>
      <p>У сервера <b>aps</b> должно быть 11 команд. Отправьте первый запрос во внешнем чате. Сверьте проекты, права и выбранную ветвь с APS.</p>
      <CopyValue label="первый запрос" value={firstPrompt}/>
    </>}
    {current&&<div aria-live="polite">
      <Events row={current}/>
      {!current.context_at&&<small>Ожидаем вызов get_context от этого подключения.</small>}
    </div>}
    <More title="Диагностика">
      <MenuButton icon={Plug} label="Проверить адрес MCP" onClick={()=>void check()} disabled={busy}/>
      {status&&<p role="status">{status}</p>}
      <p>Проверка из браузера подтверждает только доступность адреса. Сеть и сертификат проверьте с компьютера клиента{client==='open-webui'?' или контейнера Open WebUI':''}.</p>
      <p>401 — {shared?'снова войдите в APS из Open WebUI':'создайте новый ключ, замените настройку и перезапустите подключение'}. При 403 проверьте членство, проект и разрешённые действия.</p>
      <p>Если проектов нет, сверьте учётную запись, приглашения и фильтр проектов. Если видны старые команды, удалите запись aps и подключите её заново.</p>
      <p>Если ветвь изменилась, сохраните свои правки и сравните их с текущим состоянием. Если модель ответила без данных, проверьте событие get_context и поддержку инструментов моделью.</p>
    </More>
  </>;
}
