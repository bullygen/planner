import {MenuButton} from '../menu-button.tsx';
import ChevronLeft from 'lucide-react/icons/chevron-left';
import ChevronRight from 'lucide-react/icons/chevron-right';
import Folders from 'lucide-react/icons/folders';
import KeyRound from 'lucide-react/icons/key-round';
import ListPlus from 'lucide-react/icons/list-plus';
import Pencil from 'lucide-react/icons/pencil';
import Trash2 from 'lucide-react/icons/trash-2';
import UserPlus from 'lucide-react/icons/user-plus';
import Users from 'lucide-react/icons/users';
import {useState} from 'react';
import {useQuery, useInfiniteQuery} from '@tanstack/react-query';
import {flexRender, getCoreRowModel, getFilteredRowModel, getPaginationRowModel, getSortedRowModel,
  useReactTable, type ColumnDef} from '@tanstack/react-table';
import {request} from '../api.ts';
import {distinctTitles} from '../presentation.ts';
import {AccountDialog, roles, type Account, type Action} from './account-dialog.tsx';
import './overview.css';

type Project = {id:string; title:string; owner:string; created:number; source_project:string|null};
type Overview = {signed_in:number; users:Account[]; projects:Project[]};
type Revision = {created:number; author:string; action:string};
const date = new Intl.DateTimeFormat('ru-RU',{dateStyle:'medium',timeStyle:'short'});
const when = (seconds:number) => date.format(seconds*1000);

function Directory<T>({rows, columns, label}:{rows:T[];columns:ColumnDef<T>[];label:string}) {
  const [search,setSearch]=useState('');
  const table=useReactTable({data:rows,columns, state:{globalFilter:search}, autoResetPageIndex:false,
    getCoreRowModel:getCoreRowModel(),getSortedRowModel:getSortedRowModel(),
    getFilteredRowModel:getFilteredRowModel(),getPaginationRowModel:getPaginationRowModel()});
  return <section className="directory">
    <input type="search" aria-label={label} placeholder={label} value={search}
      onChange={e=>{setSearch(e.target.value);table.firstPage();}}/>
    <table><thead>{table.getHeaderGroups().map(group=><tr key={group.id}>{group.headers.map(header=>{
      const column=header.column, order=column.getIsSorted();
      const text=flexRender(column.columnDef.header,header.getContext());
      return <th key={header.id} aria-sort={order==='asc'?'ascending':order==='desc'?'descending':undefined}>
        {column.getCanSort()?<button onClick={column.getToggleSortingHandler()}>{text}</button>:text}</th>;
    })}</tr>)}</thead>
    <tbody>{table.getRowModel().rows.map(row=><tr key={row.id}>{row.getVisibleCells().map(cell=>
      <td key={cell.id}>{flexRender(cell.column.columnDef.cell,cell.getContext())}</td>)}</tr>)}</tbody></table>
    {!table.getRowModel().rows.length && <p>Нет записей на этой странице.</p>}
    {(table.getPageCount()>1||table.getCanPreviousPage())&& <footer>
      <MenuButton icon={ChevronLeft} label="Назад" disabled={!table.getCanPreviousPage()} onClick={()=>table.previousPage()}/>
      {table.getState().pagination.pageIndex+1} из {table.getPageCount()}
      <MenuButton icon={ChevronRight} label="Далее" disabled={!table.getCanNextPage()} onClick={()=>table.nextPage()}/>
    </footer>}
  </section>;
}

function Changes({project,author}:{project:Project;author:(id:string)=>string}) {
  const history=useInfiniteQuery({queryKey:['admin-history',project.id],initialPageParam:0,
    queryFn:({pageParam})=>request<Revision[]>('/api/admin/projects/'+encodeURIComponent(project.id)+'/history?offset='+pageParam),
    getNextPageParam:(page,_,offset)=>page.length===100?offset+100:undefined,refetchInterval:15000});
  return <section aria-label="Изменения проекта">
    <h3>История изменений</h3>
    {history.isPending&&<p role="status">Загружаем историю…</p>}
    {history.error&&<p role="alert">{history.error.message}</p>}
    <ol>{history.data?.pages.flat().map((entry,index)=><li key={index}><small>{when(entry.created)}</small>
      <strong>{author(entry.author)}</strong> · {entry.action}</li>)}</ol>
    {history.hasNextPage&&<MenuButton icon={ListPlus} label="Показать ещё" disabled={history.isFetching} onClick={()=>void history.fetchNextPage()}/>}
  </section>;
}

export default function Administration({me}:{me:string}) {
  const [tab,setTab]=useState<'accounts'|'projects'>('accounts');
  const [action,setAction]=useState<Action|null>(null);
  const [selected,select]=useState('');
  const [online,setOnline]=useState(false);
  const overview=useQuery({queryKey:['admin-overview',me],queryFn:()=>request<Overview>('/api/admin/overview'),refetchInterval:8000});
  const data=overview.data;
  if (!data) return overview.error?<p role="alert">{overview.error.message}</p>:<p role="status">Загружаем данные…</p>;
  const projects=distinctTitles(data.projects);
  const users=data.users.filter(user=>!user.deleted);
  const byId=new Map(projects.map(p=>[p.id,p]));
  const names=new Map(data.users.map(u=>[u.user_id,u.username+(u.deleted?' (удалён)':'')]));
  const author=(id:string)=>names.get(id)??'Автор неизвестен';
  const title=(id:string)=>byId.get(id)?.title??'Недоступный проект';
  const chosen=byId.get(selected);
  const copies=projects.filter(p=>p.source_project===selected);
  const link=(id:string)=><button key={id} className="text-link" disabled={!byId.has(id)}
    onClick={()=>{select(id);setTab('projects');}}>{title(id)}</button>;
  return <div className="admin">
    <div className="totals">
      <div>Пользователи<strong>{users.length}</strong></div>
      <div>Вошли в систему<strong>{data.signed_in}</strong></div>
      <div>Проекты<strong>{projects.length}</strong></div>
      <div>Независимые копии<strong>{projects.filter(p=>p.source_project).length}</strong></div>
    </div>
    <nav aria-label="Кабинет администратора">
      <MenuButton icon={Users} label="Пользователи" aria-pressed={tab==='accounts'} onClick={()=>setTab('accounts')}/>
      <MenuButton icon={Folders} label="Проекты" aria-pressed={tab==='projects'} onClick={()=>setTab('projects')}/>
      {tab==='accounts' && <><label><input type="checkbox" checked={online} onChange={e=>setOnline(e.target.checked)}/>Только вошедшие</label>
        <MenuButton icon={UserPlus} label="Добавить пользователя" className="primary" onClick={()=>setAction({mode:'create'})}/></>}
    </nav>
    {overview.error&& <p role="alert">Не удалось обновить данные. {overview.error.message}</p>}
    {tab==='accounts'?<>
      <Directory key="accounts" label="Поиск по имени, роли или открытому проекту" rows={users.filter(u=>!online||u.sessions)}
        columns={[
          {header:'Пользователь',accessorKey:'username',cell:({row:{original:u}})=><><strong>{u.username}</strong><small>{u.user_id===me?'Это вы':when(u.created)}</small></>},
          {header:'Роль',accessorFn:u=>roles[u.role]??u.role},
          {header:'Сеансы',accessorKey:'sessions',cell:({row:{original:u}})=><span className={u.sessions?'online':''}>{u.active?u.sessions:'Заблокирован'}</span>},
          {header:'Открытые проекты',accessorFn:u=>u.open_projects.map(title).join(' '),cell:({row:{original:u}})=>u.open_projects.length?u.open_projects.map(link):'Нет'},
          {header:'Действия',cell:({row:{original:u}})=>
            u.user_id===me?<small>Свой пароль можно сменить в шапке.</small>:<div className="actions">
              <MenuButton icon={Pencil} label="Переименовать" compact onClick={()=>setAction({mode:'rename',user:u})}/>
              <MenuButton icon={KeyRound} label="Сбросить пароль" compact onClick={()=>setAction({mode:'reset',user:u})}/>
              <MenuButton icon={Trash2} label="Удалить" compact onClick={()=>setAction({mode:'delete',user:u})}/></div>}
        ]}/>
      <small>Учитываются действующие сеансы. После закрытия вкладки отметка проекта исчезает в течение 90 секунд.</small>
    </>:<div className="project-audit">
      <Directory key="projects" label="Поиск по проекту, владельцу или источнику" rows={projects} columns={[
        {header:'Название',accessorKey:'title',cell:({row})=>link(row.original.id)},
        {header:'Владелец',accessorFn:p=>author(p.owner)},
        {header:'Источник',accessorFn:p=>p.source_project?title(p.source_project):'Оригинал',
          cell:({row:{original:p}})=>p.source_project?<>{link(p.source_project)}<small>{author(byId.get(p.source_project)?.owner??'')}</small></>:'Оригинал'},
        {header:'Создан',accessorKey:'created',cell:({row})=>when(row.original.created)}
      ]}/>
      <aside>{chosen?<><h2>{chosen.title}</h2><p>Владелец · {author(chosen.owner)}</p>
        {chosen.source_project&&<div>Исходный проект {link(chosen.source_project)}</div>}
        {copies.length>0&&<><h3>Независимые копии</h3>{copies.map(p=><div key={p.id}>{link(p.id)} {author(p.owner)}</div>)}</>}
        <Changes project={chosen} author={author}/></>:<p>Выберите проект, чтобы увидеть его историю и копии.</p>}</aside>
    </div>}
    {action&&<AccountDialog action={action} close={()=>setAction(null)} done={()=>{setAction(null);void overview.refetch();}}/>}
  </div>;
}
