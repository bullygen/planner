import X from 'lucide-react/icons/x';
import {MenuButton} from './menu-button.tsx';
import Files from 'lucide-react/icons/files';
import FolderHeart from 'lucide-react/icons/folder-heart';
import FolderOpen from 'lucide-react/icons/folder-open';
import FolderPlus from 'lucide-react/icons/folder-plus';
import Folders from 'lucide-react/icons/folders';
import GitBranch from 'lucide-react/icons/git-branch';
import GitFork from 'lucide-react/icons/git-fork';
import Globe from 'lucide-react/icons/globe';
import History from 'lucide-react/icons/history';
import KeyRound from 'lucide-react/icons/key-round';
import ListPlus from 'lucide-react/icons/list-plus';
import LogIn from 'lucide-react/icons/log-in';
import LogOut from 'lucide-react/icons/log-out';
import MailOpen from 'lucide-react/icons/mail-open';
import ShieldUser from 'lucide-react/icons/shield-user';
import Trash2 from 'lucide-react/icons/trash-2';
import UserPlus from 'lucide-react/icons/user-plus';
import Users from 'lucide-react/icons/users';
import { lazy, Suspense, useDeferredValue, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { QueryClient, QueryClientProvider, useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { ApiError, request, setCsrf, projectUrl } from './api.ts';
import {requestId} from './request-id.ts';
import {AccountDialog} from './admin/account-dialog.tsx';
import {DesktopButton} from './knowledge/desktop-access.tsx';
import {ConsentScreen} from './knowledge/access-grant.tsx';
import {Display} from './knowledge/display.ts';
import {displayTarget,type DisplayTarget} from './knowledge/mcp.ts';
import ProjectHistory, { branchPattern } from './projects/project-history.tsx';
import ProjectMembers from './projects/project-members.tsx';
import ProjectInputs from './projects/project-inputs.tsx';
import ExamplePicker, { type CreatedExample } from './projects/example-picker.tsx';
import { PublicCatalogue, PublishedProject } from './projects/project-publication.tsx';
import { diagnosticText, distinctTitles, readableName } from './presentation.ts';
import type { Published } from './projects/project-publication.tsx';
import '@fontsource-variable/ibm-plex-sans/wght.css';
import '@fontsource-variable/ibm-plex-sans/wght-italic.css';
import './style.css';

const Administration = lazy(() => import('./admin/overview.tsx'));
const Workbench = lazy(() => import('./workbench.tsx').then(module => ({default: module.Workbench})));
const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } });
type Session = { user: { user_id: string; username: string; role: string }; csrf_token: string };

function Login({ onLogin }: { onLogin: (value: Session) => void }) {
  const [register, setRegister] = useState(false);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  return <main className="login"><h1>{register ? 'Регистрация в APS' : 'Вход в APS'}</h1>
    <form onSubmit={event => { event.preventDefault(); setBusy(true); setError('');
      void request<Session>(register ? '/api/session/register' : '/api/session/login', { username, password }).then(value => {
        setCsrf(value.csrf_token); setPassword(''); onLogin(value);
      }).catch(reason => setError(String(reason))).finally(() => setBusy(false)); }}>
      <label>Имя пользователя<input autoComplete="username" required maxLength={64} value={username} onChange={event => setUsername(event.target.value)} /></label>
      {register && <small>Для имени подойдут латинские буквы, цифры, точка, дефис и подчёркивание.</small>}
      <label>Пароль<input type="password" autoComplete={register ? 'new-password' : 'current-password'} minLength={register ? 12 : undefined} required value={password} onChange={event => setPassword(event.target.value)} /></label>
      {register && <small>Пароль должен содержать не менее 12 символов.</small>}
      {error && <p role="alert">{error}</p>}<MenuButton icon={register ? UserPlus : LogIn} label={register ? 'Зарегистрироваться' : 'Войти'} disabled={busy}/>
    </form>
    <MenuButton icon={register ? LogIn : UserPlus} label={register ? 'Уже есть аккаунт? Войти' : 'Создать аккаунт'} type="button" disabled={busy} onClick={() => { setRegister(!register); setError(''); setPassword(''); }}/>
  </main>;
}

function Application() {
  const session = useQuery({ queryKey: ['session'], queryFn: async () => {
    try {
      const value = await request<Session>('/api/session');
      setCsrf(value.csrf_token);
      return value;
    } catch (error) {
      if (!(error instanceof ApiError && error.status === 401)) throw error;
      setCsrf(undefined);
      return null;
    }
  }, refetchInterval: query => query.state.data ? 30000 : false,
    refetchOnWindowFocus: query => !!query.state.data });
  const [filter, setFilter] = useState('all'), [search, setSearch] = useState('');
  const term = useDeferredValue(search.trim());
  const projects = useInfiniteQuery({ queryKey: ['projects', session.data?.user.user_id, filter, term], enabled: !!session.data && filter !== 'public',
    initialPageParam: 0, queryFn: ({ pageParam }) => request<{ id: string; title: string; is_owner: boolean; can_read_inputs: boolean; source_project?: string; source_revision?: string }[]>(
      '/api/v1/projects?' + new URLSearchParams({ offset: String(pageParam), group: filter, search: term })), getNextPageParam: (page, _, offset) => page.length === 100 ? offset + 100 : undefined });
  const listed = distinctTitles(projects.data?.pages.flat() ?? []);
  const [link]=useState(()=>displayTarget(location.hash));
  const [consent]=useState(()=>{
    const params=new URLSearchParams(location.hash.slice(1));
    if(!params.has('oauth'))return;
    const id=params.get('oauth')!;
    return params.size===1&&/^[A-Za-z0-9_-]{1,128}$/.test(id)?id:null;
  });
  const [opened, open] = useState<{id:string;branch:string;target?:DisplayTarget}|null>(()=>
    link&&!consent?{id:link.project_id,branch:link.branch_id,target:link}:null);
  function setOpened(next:{id:string;branch:string}|null) {
    if(opened?.target)window.history.replaceState(null,'',location.pathname);
    open(next);
  }
  const [history, setHistory] = useState<{ id: string; title: string; is_owner: boolean } | null>(null);
  const [members, setMembers] = useState<{ id: string; title: string } | null>(null);
  const [inputProject, setInputProject] = useState('');
  const [publication, setPublication] = useState<Published | null>(null);
  const [title, setTitle] = useState('');
  const [deleting, setDeleting] = useState<string | null>(null);
  const [branchName, setBranchName] = useState('work');
  const validBranch = branchPattern.test(branchName);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [admin,setAdmin]=useState(false), [password,setPassword]=useState(false);
  const account=session.data?.user.user_id;
  useEffect(()=>{
    if (!account || !opened) return;
    const tab=requestId();
    // A separate lease per tab expires after a crash or network interruption.
    const update=(project_id:string|null)=>request('/api/session/presence',{project_id,tab}).catch(()=>undefined);
    void update(opened.id);
    const timer=setInterval(()=>void update(opened.id),30000);
    return ()=>{clearInterval(timer); void update(null);};
  },[account,opened]);
  if (session.isPending) return <p role="status">Проверка сеанса…</p>;
  if (!session.data) return <Login onLogin={value => {
    setAdmin(value.user.role==='admin' && value.user.username==='admin'); setPassword(false);
    if(!opened?.target)setOpened(null);
    setHistory(null); setMembers(null); setInputProject(''); setPublication(null);
    queries.removeQueries({predicate: query => query.queryKey[0] !== 'session'}); queries.setQueryData(['session'], value);
  }} />;
  const user = session.data.user;
  if(link===null||consent===null)return <main className="login">
    <p role="alert">{diagnosticText('2685_UI_MCP_LINK_INVALID: Ссылка на объект APS неполна. Запросите новую ссылку.')}</p>
    <a href={location.pathname}>К проектам</a></main>;
  if(consent)return <ConsentScreen key={user.user_id} id={consent} user={user}/>;
  function openModel(value: CreatedExample) {
    setFilter('own'); setSearch(''); void queries.invalidateQueries({ queryKey: ['projects'] });
    setOpened({ id: value.project_id, branch: value.branch_id });
  }
  function openCopy(id: string, branch: string) { setFilter('own'); setSearch(''); void queries.invalidateQueries({ queryKey: ['projects'] }); setPublication(null); setHistory(null); setOpened({ id, branch }); }
  if (opened) return <Suspense fallback={<p role="status">Открывается проект…</p>}>
    <Display.Provider value={opened.target}><Workbench key={opened.id + opened.branch} project={opened.id} projectTitle={listed.find(p => p.id === opened.id)?.title} branchName={opened.branch}
      user={user.user_id} onOpenModel={openModel} onCopy={openCopy} onBranch={branch=>setOpened({id:opened.id,branch})} onBack={() => setOpened(null)} />
    </Display.Provider>
  </Suspense>;
  if (history) return <ProjectHistory key={user.user_id + history.id} project={history.id} title={history.title} user={user.user_id}
    canPublish={history.is_owner} onCopy={openCopy}
    onBack={() => setHistory(null)} onOpen={branch => { setOpened({ id: history.id, branch }); setHistory(null); }} />;
  if (members) return <ProjectMembers key={user.user_id + members.id} project={members.id} title={members.title} onBack={() => setMembers(null)} />;
  if (inputProject) return <ProjectInputs key={user.user_id + inputProject} project={inputProject} onBack={() => setInputProject('')} />;
  if (publication) return <PublishedProject key={user.user_id + publication.id} info={publication} user={user.user_id} onBack={() => setPublication(null)} onCopy={openCopy} />;
  async function removeProject(id: string) {
    setBusy(true); setError('');
    try {
      await request(projectUrl(id), undefined, undefined, 'DELETE');
      await Promise.all([queries.invalidateQueries({queryKey:['projects']}), queries.invalidateQueries({queryKey:['public-projects']})]);
      setDeleting(null);
    } catch (reason) { setError(String(reason)); } finally { setBusy(false); }
  }
  async function openProject(id: string, owner: boolean) {
    setBusy(true); setError('');
    try {
      const branch = owner ? (await request<{branch_id:string}>(projectUrl(id) + '/personal-branch', {})).branch_id : 'main';
      setOpened({ id, branch });
    } catch (reason) { setError(String(reason)); } finally { setBusy(false); }
  }
  async function fork(id: string) {
    setBusy(true); setError('');
    try {
      const source = await request<{ revision: string }>(projectUrl(id) + '/branches/main');
      await request(projectUrl(id) + '/branches', { revision: source.revision, branch_id: branchName });
      setOpened({ id, branch: branchName });
    } catch (reason) { setError(String(reason)); } finally { setBusy(false); }
  }
  function signedOut() {
    setCsrf(undefined); setSearch(''); setFilter('all'); setDeleting(null); setBranchName('work'); setTitle('');
    sessionStorage.clear();
    queries.removeQueries({predicate: query => query.queryKey[0] !== 'session'});
    queries.setQueryData(['session'], null);
    for (let index = localStorage.length - 1; index >= 0; index--) {
      const key = localStorage.key(index);
      if (key?.startsWith('aps-submission:')) localStorage.removeItem(key);
    }
  }
  const inAdmin = user.role==='admin' && admin;
  const header = <header><h1>{inAdmin?'Администрирование':'Проекты APS'}</h1>
    <span>{readableName(user.username, 'Пользователь')}</span>
    {!inAdmin && <DesktopButton key={user.user_id} user={user.user_id}/>}
    {user.role==='admin' && <MenuButton icon={inAdmin ? Folders : ShieldUser} label={inAdmin?'Проекты APS':'Администрирование'} onClick={()=>setAdmin(!admin)}/>}
    <MenuButton icon={KeyRound} label="Сменить пароль" compact onClick={()=>setPassword(true)}/>
    <MenuButton icon={LogOut} label="Выйти" compact onClick={()=>void request('/api/session/logout', {}).then(signedOut)}/>
    {password && <AccountDialog action={{mode:'self'}} close={()=>setPassword(false)} done={signedOut}/>}
  </header>;
  if (inAdmin) return <main className="projects project-home">{header}
    <Suspense fallback={<p role="status">Открывается кабинет…</p>}><Administration me={user.user_id}/></Suspense>
  </main>;
  return <main className="projects project-home">{header}
    <nav aria-label="Каталоги проектов" className="project-groups">
      {([['all', 'Доступные', Folders], ['own', 'Мои', FolderHeart], ['invited', 'По приглашению', MailOpen], ['public', 'Публичные', Globe]] as const).map(([id, name, icon]) =>
        <MenuButton icon={icon} label={name} key={id} aria-pressed={filter === id} onClick={() => { setFilter(id); setError(''); }}/>)}
    </nav>
    <label>Найти проект<input type="search" maxLength={256} placeholder="Название или ID" value={search} onChange={e => setSearch(e.target.value)} /></label>
    {filter === 'public' ? <PublicCatalogue search={term} onOpen={setPublication} /> : <>
    <ExamplePicker onOpen={openModel} />
    <form onSubmit={event => { event.preventDefault(); setBusy(true); setError('');
      void request('/api/v1/projects', { title }).then(() => { setTitle(''); setSearch(''); setFilter('own'); void queries.invalidateQueries({ queryKey: ['projects'] }); })
        .catch(reason => setError(String(reason))).finally(() => setBusy(false)); }}>
      <label>Название проекта<input value={title} required onChange={event => setTitle(event.target.value)} /></label>
      <MenuButton icon={FolderPlus} label="Создать проект" disabled={busy}/>
    </form>
    <label>Рабочая ветвь<input value={branchName} required maxLength={80} pattern={branchPattern.source} onChange={event => setBranchName(event.target.value)} /></label>
    {!validBranch && <p role="alert">{diagnosticText('0165_BRANCH_INVALID: Начните имя ветви с латинской буквы или цифры. Далее можно добавить дефис или подчёркивание.')}</p>}
    {error && <p role="alert">{error}</p>}{projects.error && <p role="alert">{String(projects.error)}</p>}
    <ul className="project-list">{listed.map(project => <li key={project.id} data-project-id={project.id} data-source-revision={project.source_revision}>
      <div className="project-name"><strong>{project.title}</strong>
        {project.source_project && <small>Независимая копия проекта</small>}</div>
      <MenuButton icon={FolderOpen} label="Открыть проект" compact disabled={busy} onClick={() => void openProject(project.id, project.is_owner)}/>
      <MenuButton icon={History} label="История проекта" compact onClick={() => setHistory(project)}/>
      {project.is_owner && <MenuButton icon={Users} label="Участники и доступ" compact onClick={() => setMembers(project)}/>}
      {project.can_read_inputs && <MenuButton icon={Files} label="Входные файлы" compact onClick={() => setInputProject(project.id)}/>}
      <MenuButton icon={GitFork} label="Создать мой вариант" compact disabled={busy || !validBranch} onClick={() => void fork(project.id)}/>
      <MenuButton icon={GitBranch} label="Открыть рабочую ветвь" compact disabled={!validBranch} onClick={() => setOpened({ id: project.id, branch: branchName })}/>
      {project.is_owner && (deleting === project.id ? <div role="group" aria-label="Удаление проекта">
        <p>Удалить «{project.title}»? Участники потеряют доступ. Независимые копии сохранятся.</p>
        <MenuButton icon={X} label="Отмена" disabled={busy} onClick={() => setDeleting(null)}/>
        <MenuButton icon={Trash2} label="Удалить" disabled={busy} onClick={() => void removeProject(project.id)}/>
      </div> : <MenuButton icon={Trash2} label="Удалить проект" compact disabled={busy} onClick={() => {setError(''); setDeleting(project.id);}}/>)}
    </li>)}</ul>
    {projects.hasNextPage && <MenuButton icon={ListPlus} label="Ещё доступные проекты" onClick={() => void projects.fetchNextPage()}/>}
    {!projects.isPending && !projects.error && !listed.length && <p>{search ? 'По этому запросу проектов нет.' : 'В этой группе пока нет проектов.'}</p>}
    </>}
  </main>;
}

createRoot(document.getElementById('root')!).render(<QueryClientProvider client={queries}><Application /></QueryClientProvider>);
