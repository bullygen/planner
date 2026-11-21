import { useState } from 'react';
import { createRoot } from 'react-dom/client';
import { QueryClient, QueryClientProvider, useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { request, setCsrf, projectUrl } from './api.ts';
import { Workbench } from './workbench.tsx';
import ProjectHistory from './project-history.tsx';
import ProjectMembers from './project-members.tsx';
import ProjectInputs from './project-inputs.tsx';
import { PublicCatalogue, PublishedProject } from './project-publication.tsx';
import type { Published } from './project-publication.tsx';
import '@fontsource-variable/inter/wght.css';
import '@fontsource-variable/inter/wght-italic.css';
import '@xyflow/react/dist/style.css';
import 'dockview/dist/styles/dockview.css';
import './style.css';

const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } });
type Session = { user: { user_id: string; username: string; role: string }; csrf_token: string; auth_required?: boolean };

function Login({ onLogin }: { onLogin: () => void }) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  return <main className="login"><h1>APS</h1><p>Проекты и вычислительные эксперименты</p>
    <form onSubmit={event => { event.preventDefault(); setBusy(true); setError('');
      void request<Session>('/api/session/login', { username, password }).then(value => {
        setCsrf(value.csrf_token); setPassword(''); onLogin();
      }).catch(reason => setError(String(reason))).finally(() => setBusy(false)); }}>
      <label>Имя пользователя<input autoComplete="username" required value={username} onChange={event => setUsername(event.target.value)} /></label>
      <label>Пароль<input type="password" autoComplete="current-password" required value={password} onChange={event => setPassword(event.target.value)} /></label>
      {error && <p role="alert">{error}</p>}<button disabled={busy}>Войти</button>
    </form>
  </main>;
}

function Application() {
  const session = useQuery({ queryKey: ['session'], queryFn: async () => {
    const value = await request<Session>('/api/session'); setCsrf(value.csrf_token); return value;
  }, refetchInterval: 30000 });
  const projects = useInfiniteQuery({ queryKey: ['projects', session.data?.user.user_id], enabled: !!session.data,
    initialPageParam: 0, queryFn: ({ pageParam }) => request<{ id: string; title: string; is_owner: boolean; can_read_inputs: boolean; source_project?: string; source_revision?: string }[]>(
      pageParam ? '/api/v1/projects?offset=' + pageParam : '/api/v1/projects'), getNextPageParam: (page, _, offset) => page.length === 100 ? offset + 100 : undefined });
  const listed = projects.data?.pages.flat() ?? [];
  const [opened, setOpened] = useState<{ id: string; branch: string } | null>(null);
  const [history, setHistory] = useState<{ id: string; title: string; is_owner: boolean } | null>(null);
  const [filter, setFilter] = useState('all');
  const [members, setMembers] = useState<{ id: string; title: string } | null>(null);
  const [inputProject, setInputProject] = useState('');
  const [showPublic, setShowPublic] = useState(false), [publication, setPublication] = useState<Published | null>(null);
  const [title, setTitle] = useState('');
  const [branchName, setBranchName] = useState('work');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  if (session.isPending) return <p role="status">Проверка сеанса…</p>;
  if (!session.data || session.error) return <Login onLogin={() => { queries.clear(); void session.refetch(); }} />;
  const user = session.data.user;
  function openCopy(id: string) { setPublication(null); setHistory(null); setOpened({ id, branch: 'main' }); }
  if (opened) return <Workbench key={opened.id + opened.branch} project={opened.id} branchName={opened.branch}
    user={user.user_id} onBack={() => setOpened(null)} />;
  if (history) return <ProjectHistory key={user.user_id + history.id} project={history.id} title={history.title} user={user.user_id}
    canPublish={history.is_owner && session.data.auth_required !== false} onCopy={openCopy}
    onBack={() => setHistory(null)} onOpen={branch => { setOpened({ id: history.id, branch }); setHistory(null); }} />;
  if (members) return <ProjectMembers key={user.user_id + members.id} project={members.id} title={members.title} onBack={() => setMembers(null)} />;
  if (inputProject) return <ProjectInputs key={user.user_id + inputProject} project={inputProject} csrf={session.data.csrf_token} onBack={() => setInputProject('')} />;
  if (publication) return <PublishedProject key={user.user_id + publication.id} info={publication} user={user.user_id} onBack={() => setPublication(null)} onCopy={openCopy} />;
  async function fork(id: string) {
    setBusy(true); setError('');
    try {
      const source = await request<{ revision: string }>(projectUrl(id) + '/branches/main');
      await request(projectUrl(id) + '/branches', { revision: source.revision, branch_id: branchName });
      setOpened({ id, branch: branchName });
    } catch (reason) { setError(String(reason)); } finally { setBusy(false); }
  }
  return <main className="projects"><header><h1>Проекты APS</h1><span>{user.username}</span>
    <button onClick={() => { void request('/api/session/logout', {}).then(() => {
      setCsrf(undefined); sessionStorage.clear(); queries.clear(); void session.refetch();
      for (let index = localStorage.length - 1; index >= 0; index--) {
        const key = localStorage.key(index);
        if (key?.startsWith('aps-submission:')) localStorage.removeItem(key);
      }
    }); }}>Выйти</button></header>
    <form onSubmit={event => { event.preventDefault(); setBusy(true); setError('');
      void request('/api/v1/projects', { title }).then(() => { setTitle(''); void projects.refetch(); })
        .catch(reason => setError(String(reason))).finally(() => setBusy(false)); }}>
      <label>Название проекта<input value={title} required onChange={event => setTitle(event.target.value)} /></label>
      <button disabled={busy}>Создать проект</button>
    </form>
    <label>Рабочая ветвь<input value={branchName} pattern="[A-Za-z0-9][A-Za-z0-9_-]{0,79}" onChange={event => setBranchName(event.target.value)} /></label>
    {error && <p role="alert">{error}</p>}{projects.error && <p role="alert">{String(projects.error)}</p>}
    <label>Список проектов<select value={filter} onChange={e => setFilter(e.target.value)}>
      <option value="all">Все мои проекты и приглашения</option><option value="own">Мои проекты</option>
      <option value="invited">По приглашению</option></select></label>
    <ul className="project-list">{listed.filter(p => filter === 'all' || p.is_owner === (filter === 'own')).map(project => <li key={project.id}>
      <div><strong>{project.title}</strong><small>{project.id}</small>
        {project.source_project && <small>Форк · {project.source_project} · {project.source_revision}</small>}</div>
      <button onClick={() => setOpened({ id: project.id, branch: 'main' })}>Исходная версия</button>
      <button onClick={() => setHistory(project)}>История проекта</button>
      {project.is_owner && <button onClick={() => setMembers(project)}>Участники и доступ</button>}
      {project.can_read_inputs && <button onClick={() => setInputProject(project.id)}>Входные файлы</button>}
      <button disabled={busy} onClick={() => void fork(project.id)}>Создать мой вариант</button>
      <button onClick={() => setOpened({ id: project.id, branch: branchName })}>Открыть рабочую ветвь</button>
    </li>)}</ul>
    {projects.hasNextPage && <button onClick={() => void projects.fetchNextPage()}>Ещё доступные проекты</button>}
    {!projects.isPending && !listed.length && <p>Создайте проект, затем рабочую ветвь для своей конфигурации.</p>}
    {session.data.auth_required !== false && <><button aria-expanded={showPublic} onClick={() => setShowPublic(!showPublic)}>Каталог публичных проектов</button>
      {showPublic && <PublicCatalogue onOpen={setPublication} />}</>}
    <p><a href="/reference/index.html">Руководство</a></p>
  </main>;
}

createRoot(document.getElementById('root')!).render(<QueryClientProvider client={queries}><Application /></QueryClientProvider>);
