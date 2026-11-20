import { useState } from 'react';
import { createRoot } from 'react-dom/client';
import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query';
import { request, setCsrf, projectUrl } from './api.ts';
import { Workbench } from './workbench.tsx';
import '@fontsource-variable/inter/wght.css';
import '@fontsource-variable/inter/wght-italic.css';
import '@xyflow/react/dist/style.css';
import 'dockview/dist/styles/dockview.css';
import './style.css';

const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } });
type Session = { user: { user_id: string; username: string; role: string }; csrf_token: string };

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
  const projects = useQuery({ queryKey: ['projects', session.data?.user.user_id], enabled: !!session.data,
    queryFn: () => request<{ id: string; title: string }[]>('/api/v1/projects') });
  const [opened, setOpened] = useState<{ id: string; branch: string } | null>(null);
  const [title, setTitle] = useState('');
  const [branchName, setBranchName] = useState('work');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  if (session.isPending) return <p role="status">Проверка сеанса…</p>;
  if (!session.data || session.error) return <Login onLogin={() => { queries.clear(); void session.refetch(); }} />;
  const user = session.data.user;
  if (opened) return <Workbench key={opened.id + opened.branch} project={opened.id} branchName={opened.branch}
    user={user.user_id} onBack={() => setOpened(null)} />;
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
    <ul className="project-list">{projects.data?.map(project => <li key={project.id}>
      <div><strong>{project.title}</strong><small>{project.id}</small></div>
      <button onClick={() => setOpened({ id: project.id, branch: 'main' })}>Исходная версия</button>
      <button disabled={busy} onClick={() => void fork(project.id)}>Создать мой вариант</button>
      <button onClick={() => setOpened({ id: project.id, branch: branchName })}>Открыть рабочую ветвь</button>
    </li>)}</ul>
    {!projects.isPending && projects.data?.length === 0 && <p>Создайте проект, затем рабочую ветвь для своей конфигурации.</p>}
    <p><a href="/">Прежний интерфейс</a> · <a href="/reference/index.html">Руководство</a></p>
  </main>;
}

createRoot(document.getElementById('root')!).render(<QueryClientProvider client={queries}><Application /></QueryClientProvider>);
