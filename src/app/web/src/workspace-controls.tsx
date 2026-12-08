import { useState } from 'react';
import { projectUrl, request } from './api.ts';
import type { Branch } from './api.ts';

type Workspace = { id: string; version: number; graph_name: string; head_commit: string;
  runtime: { state: string; code: string } };

export default function WorkspaceControls({ project, branch, graph }: { project: string; branch: Branch; graph: string }) {
  const [workspace, setWorkspace] = useState<Workspace | null>(null);
  const [token, setToken] = useState<{ token: string; expires: number } | null>(null);
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  async function open() {
    setBusy(true); setError('');
    try { setWorkspace(await request<Workspace>(projectUrl(project) + '/workspaces', {
      branch_id: branch.branch_id, revision: branch.revision, graph_name: graph,
    })); } catch (error) { setError(String(error)); } finally { setBusy(false); }
  }
  async function credential() {
    if (!workspace) return;
    setBusy(true); setError('');
    try { setToken(await request<{ token: string; expires: number }>(projectUrl(project) + '/workspaces/' + workspace.id + '/credential', {})); }
    catch (error) { setError(String(error)); } finally { setBusy(false); }
  }
  const connection = token && workspace ? JSON.stringify({
    origin: location.origin, project, workspace: workspace.id, token: token.token,
  }) : '';
  return <details className="workspace-controls"><summary>Рабочая область и Git</summary>
    <p>Личные файлы сохраняются в Git. Примените граф, чтобы сохранить изменения. Запуск поставит его в общую очередь.</p>
    <div className="workspace-toolbar"><button disabled={busy || !branch.access.read_paths.includes('')} onClick={() => void open()}>Создать или открыть рабочую область</button>
      {workspace && <><a href={projectUrl(project) + '/workspaces/' + workspace.id + '/archive'}>Скачать рабочие файлы</a>
        <button disabled={busy} onClick={() => void credential()}>Подключить редактор</button></>}
    </div>
    {workspace && <><p>{workspace.graph_name ? 'Граф: ' + workspace.graph_name : 'Пользовательские программы'}</p>
      <p>Автоматическое открытие IDE пока недоступно. Скачайте файлы и откройте их в своём редакторе с расширением APS.</p></>}
    {token && workspace && <div className="workspace-connection"><p>В расширении APS выполните «Подключить рабочую область»:</p>
      <label>Подключение редактора<input type="password" readOnly value={connection} onFocus={event => event.target.select()} /></label>
      <button onClick={() => void navigator.clipboard.writeText(connection).catch(() =>
        setError('Выделите поле подключения и скопируйте его с клавиатуры.'))}>Скопировать подключение</button>
      <button onClick={() => setToken(null)}>Скрыть данные подключения</button>
      <small>Токен действует до {new Date(token.expires * 1000).toLocaleTimeString()}; сохраняйте его в SecretStorage редактора.</small>
    </div>}
    {error && <p role="alert">{error}</p>}
  </details>;
}
