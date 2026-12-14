import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import { projectUrl, request } from '../api.ts';
import type { Branch } from '../api.ts';
import type { Workspace } from './browser-editor.tsx';

const BrowserEditor = lazy(() => import('./browser-editor.tsx'));

type Connection = { workspace_id: string; generation: number; origin: string; url: string; isolation: string; can_stop?: boolean };
type Handoff = Connection & { ticket: string; ticket_expires: number };

export default function HostedIDE({ project, branch, graph, onVisible }: {
  project: string; branch: Branch; graph: string; onVisible: (workspace: string | null) => void;
}) {
  const [opened, setOpened] = useState<Connection | null>(null), [pending, setPending] = useState<'open'|'stop'|null>(null), [error, setError] = useState('');
  const [local, setLocal] = useState<Workspace | null>(null);
  const alive = useRef(true);
  const connecting = useRef(false), refresh = useRef<(() => Promise<void>) | null>(null);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => {
    if (!opened) return;
    const timer = setInterval(() => { void refresh.current?.(); }, 240000);
    return () => clearInterval(timer);
  }, [opened?.workspace_id, opened?.generation]);
  async function connect(renew = false) {
    if (connecting.current) return;
    connecting.current = true;
    setPending('open'); setError('');
    try {
      const workspace = opened ? { id: opened.workspace_id } : await request<Workspace>(projectUrl(project) + '/workspaces', {
        branch_id: branch.branch_id, revision: branch.revision, graph_name: graph,
      });
      if (!alive.current) return;
      if ('runtime' in workspace && workspace.runtime.state === 'NOT_CONFIGURED') {
        setLocal(workspace);
        onVisible(workspace.id);
        return;
      }
      const handoff = await request<Handoff>(projectUrl(project) + '/workspaces/' + workspace.id + '/open',
        renew && opened ? { generation: opened.generation } : {});
      const url = new URL(handoff.url), base = new URL(handoff.origin);
      if (url.origin !== base.origin || url.origin === location.origin || url.username || url.password
          || base.pathname !== '/' || base.search || base.hash
          || !(base.protocol === 'https:' || base.protocol === 'http:' && base.hostname.endsWith('.localhost')))
        throw new Error('Сервер вернул неподходящий адрес IDE.');
      if (!alive.current) return;
      const response = await fetch(base.origin + '/_aps/bootstrap', { method: 'POST', credentials: 'include',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ticket: handoff.ticket }), redirect: 'error' });
      if (!response.ok) throw new Error('Вход в IDE не подтверждён. Откройте редактор повторно.');
      const session = await fetch(base.origin + '/_aps/session', { credentials: 'include', redirect: 'error' });
      if (!session.ok) throw new Error('Браузер не подтвердил cookie IDE. Проверьте настройки сайта и сертификат.');
      const checked = await session.json();
      if (checked.workspace_id !== workspace.id || checked.generation !== handoff.generation) throw new Error('Исполнитель IDE изменился; повторите открытие.');
      if (alive.current) {
        setOpened({ workspace_id: workspace.id, generation: handoff.generation,
          origin: base.origin, url: url.toString(), isolation: handoff.isolation, can_stop: handoff.can_stop });
        onVisible(workspace.id);
      }
    } catch (error) { if (alive.current) setError(String(error)); }
    finally { connecting.current = false; if (alive.current) setPending(null); }
  }
  async function stop() {
    if (!opened || connecting.current) return;
    connecting.current = true;
    setPending('stop'); setError('');
    try {
      const result = await request<{ state: string; generation: number }>(
        projectUrl(project) + '/workspaces/' + opened.workspace_id + '/stop', { generation: opened.generation });
      if (result.state !== 'STOPPED' || result.generation !== opened.generation) throw new Error('Остановка IDE не подтверждена.');
      if (alive.current) { setOpened(null); onVisible(null); }
    } catch (error) { if (alive.current) setError(String(error)); }
    finally { connecting.current = false; if (alive.current) setPending(null); }
  }
  refresh.current = () => connect(true);
  if (local) return <section className="hosted-ide is-open" aria-label="IDE проекта">
    <Suspense fallback={<p role="status">Загрузка редактора…</p>}>
      <BrowserEditor project={project} branch={branch} initial={local}
        onClose={() => { setLocal(null); onVisible(null); }} />
    </Suspense>
  </section>;
  return <section className={'hosted-ide' + (opened ? ' is-open' : '')} aria-label="IDE проекта">
    <div className="hosted-ide-toolbar"><button disabled={!!pending || !branch.access.capabilities.includes('edit')} onClick={() => void connect()}>
      {pending === 'open' ? 'Подключение IDE…' : opened ? 'Обновить подключение IDE' : 'Открыть редактор'}</button>
      {opened && <><span>{branch.branch_id}, code-server{opened.isolation === 'TRUSTED_LOCAL_FIXTURE' ? ', локальная проверка' : ''}</span>
        <button disabled={!!pending} onClick={() => { setOpened(null); onVisible(null); }}>Закрыть панель IDE</button>
        {opened.can_stop && <button disabled={!!pending} onClick={() => void stop()}>{pending === 'stop' ? 'Остановка…' : 'Остановить IDE'}</button>}</>}
    </div>
    {error && <p role="alert">{error}</p>}
    {!opened && <p>Редактор открывается в личной рабочей области. Команды запуска APS отправляют расчёт в общую очередь.</p>}
    {opened && <iframe title="code-server проекта" src={opened.url}
      sandbox="allow-scripts allow-same-origin allow-forms allow-downloads allow-modals allow-popups"
      allow="clipboard-write" referrerPolicy="no-referrer" />}
  </section>;
}
