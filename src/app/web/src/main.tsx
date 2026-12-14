import { lazy, Suspense, useDeferredValue, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { QueryClient, QueryClientProvider, useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { ApiError, request, setCsrf, projectUrl } from './api.ts';
import {requestId} from './request-id.ts';
import {AccountDialog} from './admin/account-dialog.tsx';
import ProjectHistory, { branchPattern } from './projects/project-history.tsx';
import ProjectMembers from './projects/project-members.tsx';
import ProjectInputs from './projects/project-inputs.tsx';
import ScenarioPicker, { type CreatedScenario } from './projects/scenario-picker.tsx';
import { PublicCatalogue, PublishedProject } from './projects/project-publication.tsx';
import { distinctTitles, readableName } from './presentation.ts';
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
      {error && <p role="alert">{error}</p>}<button disabled={busy}>{register ? 'Зарегистрироваться' : 'Войти'}</button>
    </form>
    <button type="button" disabled={busy} onClick={() => { setRegister(!register); setError(''); setPassword(''); }}>
      {register ? 'Уже есть аккаунт? Войти' : 'Создать аккаунт'}
    </button>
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
  const [opened, setOpened] = useState<{ id: string; branch: string } | null>(null);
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
    setOpened(null); setHistory(null); setMembers(null); setInputProject(''); setPublication(null);
    queries.removeQueries({predicate: query => query.queryKey[0] !== 'session'}); queries.setQueryData(['session'], value);
  }} />;
  const user = session.data.user;
  function openScenario(value: CreatedScenario) {
    setFilter('own'); setSearch(''); void queries.invalidateQueries({ queryKey: ['projects'] });
    setOpened({ id: value.project_id, branch: value.branch_id });
  }
  function openCopy(id: string) { setFilter('own'); setSearch(''); void queries.invalidateQueries({ queryKey: ['projects'] }); setPublication(null); setHistory(null); setOpened({ id, branch: 'main' }); }
  if (opened) return <Suspense fallback={<p role="status">Открывается проект…</p>}>
    <Workbench key={opened.id + opened.branch} project={opened.id} projectTitle={listed.find(p => p.id === opened.id)?.title} branchName={opened.branch}
      user={user.user_id} onOpenScenario={openScenario} onBack={() => setOpened(null)} />
  </Suspense>;
  if (history) return <ProjectHistory key={user.user_id + history.id} project={history.id} title={history.title} user={user.user_id}
    canPublish={history.is_owner} onCopy={openCopy}
    onBack={() => setHistory(null)} onOpen={branch => { setOpened({ id: history.id, branch }); setHistory(null); }} />;
  if (members) return <ProjectMembers key={user.user_id + members.id} project={members.id} title={members.title} onBack={() => setMembers(null)} />;
  if (inputProject) return <ProjectInputs key={user.user_id + inputProject} project={inputProject} csrf={session.data.csrf_token} onBack={() => setInputProject('')} />;
  if (publication) return <PublishedProject key={user.user_id + publication.id} info={publication} user={user.user_id} onBack={() => setPublication(null)} onCopy={openCopy} />;
  async function removeProject(id: string) {
    setBusy(true); setError('');
    try {
      await request(projectUrl(id), undefined, undefined, 'DELETE');
      await Promise.all([queries.invalidateQueries({queryKey:['projects']}), queries.invalidateQueries({queryKey:['public-projects']})]);
      setDeleting(null);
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
    {user.role==='admin' && <button onClick={()=>setAdmin(!admin)}>{inAdmin?'Проекты APS':'Администрирование'}</button>}
    <button onClick={()=>setPassword(true)}>Сменить пароль</button>
    <button onClick={()=>void request('/api/session/logout', {}).then(signedOut)}>Выйти</button>
    {password && <AccountDialog action={{mode:'self'}} close={()=>setPassword(false)} done={signedOut}/>}
  </header>;
  if (inAdmin) return <main className="projects project-home">{header}
    <Suspense fallback={<p role="status">Открывается кабинет…</p>}><Administration me={user.user_id}/></Suspense>
  </main>;
  return <main className="projects project-home">{header}
    <nav aria-label="Каталоги проектов" className="project-groups">
      {[['all', 'Доступные'], ['own', 'Мои'], ['invited', 'По приглашению'], ['public', 'Публичные']].map(([id, name]) =>
        <button key={id} aria-pressed={filter === id} onClick={() => { setFilter(id); setError(''); }}>{name}</button>)}
    </nav>
    <label>Найти проект<input type="search" maxLength={256} placeholder="Название или ID" value={search} onChange={e => setSearch(e.target.value)} /></label>
    {filter === 'public' ? <PublicCatalogue search={term} onOpen={setPublication} /> : <>
    <ScenarioPicker onOpen={openScenario} />
    <form onSubmit={event => { event.preventDefault(); setBusy(true); setError('');
      void request('/api/v1/projects', { title }).then(() => { setTitle(''); setSearch(''); setFilter('own'); void queries.invalidateQueries({ queryKey: ['projects'] }); })
        .catch(reason => setError(String(reason))).finally(() => setBusy(false)); }}>
      <label>Название проекта<input value={title} required onChange={event => setTitle(event.target.value)} /></label>
      <button disabled={busy}>Создать проект</button>
    </form>
    <label>Рабочая ветвь<input value={branchName} required maxLength={80} pattern={branchPattern.source} onChange={event => setBranchName(event.target.value)} /></label>
    {!validBranch && <p role="alert">Начните имя ветви с латинской буквы или цифры. Далее можно добавить дефис или подчёркивание.</p>}
    {error && <p role="alert">{error}</p>}{projects.error && <p role="alert">{String(projects.error)}</p>}
    <ul className="project-list">{listed.map(project => <li key={project.id} data-project-id={project.id} data-source-revision={project.source_revision}>
      <div><strong>{project.title}</strong>
        {project.source_project && <small>Независимая копия проекта</small>}</div>
      <button onClick={() => setOpened({ id: project.id, branch: 'main' })}>Открыть проект</button>
      <button onClick={() => setHistory(project)}>История проекта</button>
      {project.is_owner && <button onClick={() => setMembers(project)}>Участники и доступ</button>}
      {project.can_read_inputs && <button onClick={() => setInputProject(project.id)}>Входные файлы</button>}
      <button disabled={busy || !validBranch} onClick={() => void fork(project.id)}>Создать мой вариант</button>
      <button disabled={!validBranch} onClick={() => setOpened({ id: project.id, branch: branchName })}>Открыть рабочую ветвь</button>
      {project.is_owner && (deleting === project.id ? <div role="group" aria-label="Удаление проекта">
        <p>Удалить «{project.title}»? Участники потеряют доступ. Независимые копии сохранятся.</p>
        <button disabled={busy} onClick={() => setDeleting(null)}>Отмена</button>
        <button disabled={busy} onClick={() => void removeProject(project.id)}>Удалить</button>
      </div> : <button disabled={busy} onClick={() => {setError(''); setDeleting(project.id);}}>Удалить проект</button>)}
    </li>)}</ul>
    {projects.hasNextPage && <button onClick={() => void projects.fetchNextPage()}>Ещё доступные проекты</button>}
    {!projects.isPending && !projects.error && !listed.length && <p>{search ? 'По этому запросу проектов нет.' : 'В этой группе пока нет проектов.'}</p>}
    </>}
  </main>;
}

createRoot(document.getElementById('root')!).render(<QueryClientProvider client={queries}><Application /></QueryClientProvider>);
