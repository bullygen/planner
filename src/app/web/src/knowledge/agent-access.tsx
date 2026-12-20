import {useState} from 'react';
import {useQuery} from '@tanstack/react-query';
import KeyRound from 'lucide-react/icons/key-round';
import Monitor from 'lucide-react/icons/monitor';
import Server from 'lucide-react/icons/server';
import Terminal from 'lucide-react/icons/terminal';
import Unplug from 'lucide-react/icons/unplug';
import Plug from 'lucide-react/icons/plug';
import RotateCw from 'lucide-react/icons/rotate-cw';
import {projectUrl,request,type Branch} from '../api.ts';
import {MenuButton} from '../menu-button.tsx';
import {diagnosticText} from '../presentation.ts';
import {Scope,type Grant} from './access-grant.tsx';
import {clients,rights,type Client} from './mcp.ts';
import {CopyValue,date,Events,Instructions,More,type Connection,type Settings} from './agent-instructions.tsx';
import './agent-access.css';

type Props={user:string;branch?:Branch;space?:string;selection?:Record<string,unknown>};
type Issued=Connection&{token:string};
const icons={'codex-desktop':Monitor,'claude-code':Terminal,'open-webui':Server,other:Plug};
const where={'codex-desktop':'В локальном чате на вашем компьютере','claude-code':'В новом сеансе терминала на вашем компьютере',
  'open-webui':'В чате Open WebUI с моделью на сервере Ollama',other:'Во внешнем чате с поддержкой удалённого MCP'};

function Context({branch,space,selection}:{branch:Branch;space?:string;selection?:Record<string,unknown>}){
  const workspace=space==='code'&&selection?.view==='editor'&&typeof selection.workspace_id==='string'?selection.workspace_id:null;
  const {project_id,branch_id,revision}=branch;
  const ide=useQuery({queryKey:['agent-selection',project_id,workspace,revision],enabled:!!workspace,refetchInterval:workspace?3000:false,
    queryFn:()=>request<{current:boolean;selection?:{selection_id?:string;revision:string}}>(
      projectUrl(project_id)+'/workspaces/'+workspace+'/selection')});
  const shared=ide.data?.selection?.selection_id;
  const current=!ide.error&&shared&&ide.data?.current&&ide.data.selection?.revision===revision;
  const context={project_id,branch_id,revision,space,...selection,...(current?{selection_id:shared}: {})};
  return <More title="Контекст проекта">
    {workspace&&<p>{ide.error?diagnosticText('1940_UI_AGENT_SELECTION_UNAVAILABLE: Выделение недоступно.',ide.error):
      !shared?'Для передачи строк сохраните файл и передайте выделение помощнику в IDE.':
      current?'Сохранённое выделение передано.':diagnosticText('1939_UI_AGENT_SELECTION_STALE: Файл или ветвь изменились. Передайте выделение из IDE повторно.')}</p>}
    <pre>{JSON.stringify(context,null,2)}</pre>
    <CopyValue label="контекст" value={JSON.stringify(context,null,2)}/>
  </More>;
}

function Setup({client,user,branch}:{client:Client;user:string;branch?:Branch}){
  const [terminal,setTerminal]=useState(navigator.platform.startsWith('Win')?'powershell':'bash');
  const [shared,setShared]=useState(false);
  const [grant,change]=useState<Grant>({project_id:client==='codex-desktop'?'':branch?.project_id??'',scopes:['read']});
  const [name,setName]=useState(''),[ttl,setTtl]=useState(client==='codex-desktop'?7776000:3600);
  const [issued,setIssued]=useState<Issued|null>(null),[busy,working]=useState(false),[message,report]=useState('');
  const settings=useQuery({queryKey:['mcp-settings',user],queryFn:()=>request<Settings>('/api/v1/mcp/settings')});
  const listing=useQuery({queryKey:['mcp-connections',user],refetchInterval:5000,
    queryFn:()=>request<Connection[]>('/api/v1/tokens?audience=aps-mcp-v2')});
  const active=(listing.data??[]).filter(row=>!row.revoked&&row.expires>Date.now()/1000);
  const current=active.find(row=>row.id===issued?.id);
  const visible=current&&!shared?issued?.token:undefined;
  const Icon=icons[client];
  function reset(){
    setIssued(null);report('');
  }
  async function perform(action:()=>Promise<void>){
    working(true);report('');
    try{await action();}
    catch(error){report(String(error));}
    finally{await listing.refetch();working(false);}
  }
  function issue(){
    reset();
    void perform(async()=>{
      const key=await request<Issued>('/api/v1/tokens/mcp',{...grant,agent_id:client,ttl_seconds:ttl,...(name.trim()?{name:name.trim()}:{})});
      setIssued(key);
    });
  }
  function revoke(id:string){
    void perform(async()=>{
      await request('/api/v1/tokens/'+encodeURIComponent(id),undefined,undefined,'DELETE');
      if(issued?.id===id)setIssued(null);
      report('Доступ отозван.');
    });
  }
  const scope=(row:Connection)=>row.project_id?<>Проект <code>{row.project_id}</code></>:'Текущие и будущие проекты';
  return <>
    <small className="mcp-location"><Icon size={16} aria-hidden="true"/>{where[client]}</small>
    {client==='claude-code'&&<label>Терминал<select aria-label="Терминал" value={terminal} onChange={e=>setTerminal(e.target.value)}>
      <option value="bash">Bash</option><option value="powershell">PowerShell 7.3+</option></select></label>}
    {client==='open-webui'&&<label>Установка Open WebUI<select value={shared?'shared':'personal'} disabled={busy}
      onChange={e=>{reset();setShared(e.target.value==='shared');}}>
      <option value="personal">Личная</option><option value="shared">Общая · персональный вход</option></select></label>}
    <h3>2. Выберите доступ</h3>
    {settings.error&&<p role="alert">{String(settings.error)}</p>}
    {listing.error&&<p role="alert">{String(listing.error)}</p>}
    {settings.data?.url.startsWith('http:')&&<small>HTTP передаёт ключ и данные без шифрования. Для удалённого подключения используйте HTTPS.</small>}
    {shared?<p>Для общего сервера каждый участник входит в APS по HTTPS и разрешает действия через OAuth. Не используйте личный ключ в общей интеграции.</p>:
    current?<div>
      <b>{current.name&&current.name!==client?current.name:clients[client]}</b> · <code>{current.id}</code>
      <small>{scope(current)} · {rights(current.scopes)} · до {date(current.expires)}</small>
      <p>Скопируйте ключ до закрытия панели или смены клиента. Храните его вне чата и файлов проекта.</p>
      <MenuButton icon={RotateCw} label="Настроить другое подключение" onClick={reset}/>
    </div>:<fieldset disabled={busy}>
      <Scope user={user} branch={branch} value={grant} change={change}/>
      <div className="mcp-row">
        <label>Имя подключения<input placeholder="Необязательно" maxLength={80} value={name} onChange={e=>setName(e.target.value)}/></label>
        <label>Срок<select aria-label="Срок" value={ttl} onChange={e=>setTtl(Number(e.target.value))}>
          {[[300,'5 минут'],[600,'10 минут'],[3600,'1 час'],[86400,'Сутки'],[2592000,'30 дней'],[7776000,'90 дней']]
            .map(([value,label])=><option key={value} value={value}>{label}</option>)}
        </select></label>
      </div>
      {client==='open-webui'&&<small>Используйте личный ключ только в собственной установке Open WebUI.</small>}
      <MenuButton icon={KeyRound} className="mcp-primary" label="Создать подключение"
        disabled={!settings.data||!listing.isSuccess} onClick={issue}/>
    </fieldset>}
    {message&&<p role="status">{message}</p>}
    {settings.data&&<Instructions key={JSON.stringify([current?.id,shared,terminal])}
      client={client} terminal={terminal} settings={settings.data} token={visible} shared={shared} current={current}/>}
    <h3>5. Управляйте доступом</h3>
    <p>Отзыв отключает ключ. Принятые задания останутся в очереди. Для повторного подключения создайте новый ключ и замените настройку клиента.</p>
    <More title={'Мои подключения ('+active.length+')'}>
      <MenuButton icon={RotateCw} label="Обновить список" disabled={listing.isFetching} onClick={()=>void listing.refetch()}/>
      <ul>{active.map(row=><li key={row.id}><div>
        <b>{clients[row.agent_id]}</b>{row.name&&row.name!==row.agent_id&&row.name!==clients[row.agent_id]?' · '+row.name:''}{row.oauth?' · OAuth':''}
        <small><code>{row.id}</code></small>
        <small>{scope(row)} · {rights(row.scopes)}</small>
        <small>До {date(row.expires)}</small>
        <small>{row.last_used?'Последнее обращение '+date(row.last_used):'Обращений пока нет'}</small>
        <Events row={row}/>
      </div><MenuButton compact icon={Unplug} label="Отозвать доступ" disabled={busy} onClick={()=>revoke(row.id)}/></li>)}</ul>
    </More>
  </>;
}

export default function AgentAccess({user,branch,space,selection}:Props){
  const [client,setClient]=useState<Client>('codex-desktop');
  return <div className={(branch?'panel-content ':'')+'agent-access mcp-setup'}>
    <label>1. Выберите клиент<select aria-label="Способ подключения" value={client} onChange={e=>setClient(e.target.value as Client)}>
      {Object.entries(clients).map(([id,name])=><option key={id} value={id}>{name}</option>)}
    </select></label>
    <Setup key={client} user={user} branch={branch} client={client}/>
    {branch&&<Context branch={branch} space={space} selection={selection}/>}
  </div>;
}
