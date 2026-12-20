import {useState} from 'react';
import {useInfiniteQuery,useQuery} from '@tanstack/react-query';
import Check from 'lucide-react/icons/check';
import X from 'lucide-react/icons/x';
import {branchUrl,request,type Branch} from '../api.ts';
import {MenuButton} from '../menu-button.tsx';
import {diagnosticText,distinctTitles} from '../presentation.ts';
import {rights,scopeNames} from './mcp.ts';

export type Grant={project_id:string; scopes:string[]};
type ScopeProps={user:string; branch?:Branch; allowed?:string[]; lockedProject?:string; value:Grant; change:(value:Grant)=>void};

export function Scope({user,branch,allowed,lockedProject,value,change}:ScopeProps){
  const [preset,choose]=useState('read');
  const projects=useInfiniteQuery({queryKey:['mcp-projects',user],initialPageParam:0,
    enabled:!lockedProject,
    queryFn:({pageParam})=>request<{id:string;title:string}[]>('/api/v1/projects?limit=100&offset='+pageParam),
    getNextPageParam:(rows,_,offset)=>rows.length===100?offset+100:undefined});
  const rows=distinctTitles(projects.data?.pages.flat()??[]);
  const {project_id,scopes}=value;
  const current=project_id===branch?.project_id;
  const other=useQuery({queryKey:['mcp-access',user,project_id],enabled:!!project_id&&!current,
    queryFn:()=>request<Branch>(branchUrl(project_id,'main'))});
  const access=current?branch.access:other.data?.access;
  const actions=Object.keys(scopeNames).filter(key=>(!allowed||allowed.includes(key))&&
    (!project_id || key==='read'||(access?.capabilities.includes(key)&&(key!=='docs.edit'||access.read_paths.includes('')))));
  return <>
    <label>Область доступа<select aria-label="Область доступа" value={project_id} disabled={!!lockedProject}
      onChange={e=>{choose('read');change({project_id:e.target.value,scopes:['read']});}}>
      {!lockedProject&&<option value="">Моя учётная запись</option>}
      {project_id&&!rows.some(row=>row.id===project_id)&&<option value={project_id}>{current?'Этот проект':project_id}</option>}
      {rows.map(row=><option key={row.id} value={row.id}>{row.title}{row.id===branch?.project_id?' (открыт)':''}</option>)}
    </select></label>
    {projects.hasNextPage&&<button type="button" disabled={projects.isFetching} onClick={()=>void projects.fetchNextPage()}>Ещё проекты</button>}
    {projects.error&&<p role="alert">{String(projects.error)}</p>}
    {other.error&&<p role="alert">{String(other.error)}</p>}
    <small>{project_id?'Только выбранный проект в пределах ваших прав.':'Все ваши текущие и будущие проекты в пределах ваших прав.'}</small>
    <label>Действия<select aria-label="Действия" value={preset} onChange={e=>{
      const next=e.target.value;choose(next);change({project_id,scopes:next==='all'?actions:['read']});
    }}>
      <option value="read">Только чтение</option>
      {actions.length>1&&<><option value="custom">Выбрать действия</option><option value="all">Все доступные действия</option></>}
    </select></label>
    {preset==='custom'&&<div className="mcp-options">{actions.map(key=><label key={key}>
      <input type="checkbox" checked={scopes.includes(key)} disabled={key==='read'}
        onChange={e=>change({project_id,scopes:e.target.checked?[...scopes,key]:scopes.filter(s=>s!==key)})}/>{scopeNames[key]}</label>)}</div>}
    {preset==='all'&&<small>Разрешено {rights(scopes)}.</small>}
  </>;
}

type Consent={client_name:string;redirect_uri:string;scopes:string[];expires:number;project_id?:string};
export function ConsentScreen({id,user}:{id:string;user:{username:string;user_id:string}}){
  const path='/api/v1/oauth/requests/'+encodeURIComponent(id);
  const {data,error}=useQuery({queryKey:['oauth',user.user_id,id],queryFn:()=>request<Consent>(path),gcTime:0});
  const [grant,change]=useState<Grant>({project_id:'',scopes:['read']});
  const [busy,working]=useState(false),[message,report]=useState('');
  async function answer(allow:boolean){
    if(!data)return;
    working(true);report('');
    try{
      const {redirect_uri}=await request<{redirect_uri:string}>(path,{allow,scopes:grant.scopes,project_id:data.project_id||grant.project_id});
      const result=new URL(redirect_uri), approved=new URL(data.redirect_uri);
      if(result.origin!==approved.origin||result.pathname!==approved.pathname||result.protocol!=='https:'||result.username||result.password||result.hash)
        throw Error(diagnosticText('2686_UI_MCP_OAUTH_CALLBACK: Адрес возврата отличается от зарегистрированного в APS.'));
      window.location.replace(result.href);
    }catch(e){working(false);report(String(e));}
  }
  return <main className="login agent-access mcp-consent">
    <h1>Доступ к APS</h1>
    {error?<p role="alert">{String(error)}. Начните вход заново из внешнего клиента.</p>:!data?<p role="status">Проверяем запрос…</p>:<>
      <p>Приложение <b>{data.client_name}</b> запрашивает доступ от имени <b>{user.username}</b>.</p>
      <small>Адрес возврата <code>{data.redirect_uri}</code></small>
      <p>Запрос действителен до {new Date(data.expires*1000).toLocaleString('ru-RU')}. Доступ после подтверждения действует один час.</p>
      <fieldset disabled={busy}>
        <Scope user={user.user_id} allowed={data.scopes} lockedProject={data.project_id}
          value={data.project_id?{...grant,project_id:data.project_id}:grant} change={change}/>
        <small>Отозвать доступ можно в панели «Агент». Принятые задания останутся в очереди.</small>
        <MenuButton icon={Check} label="Разрешить доступ" disabled={!data.scopes.includes('read')} onClick={()=>void answer(true)}/>
        <MenuButton icon={X} label="Отклонить" onClick={()=>void answer(false)}/>
      </fieldset>
    </>}
    {message&&<p role="alert">{message}</p>}
    <a href={location.pathname}>Вернуться в APS</a>
  </main>;
}
