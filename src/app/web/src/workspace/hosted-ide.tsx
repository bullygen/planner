import { lazy, Suspense, useEffect, useState } from 'react';
import { projectUrl, request, type Branch } from '../api.ts';
import type { Workspace } from './browser-editor.tsx';

const BrowserEditor = lazy(() => import('./browser-editor.tsx'));

export default function HostedIDE({ project, branch, graph, autoOpen, onVisible }: {
  project: string; branch: Branch; graph: string; autoOpen: boolean; onVisible: (workspace: string | null) => void;
}) {
  const [workspace,setWorkspace] = useState<Workspace|null>(null);
  const [error,setError] = useState('');
  const canOpen = branch.access.capabilities.includes('edit') && branch.access.read_paths.includes('');
  useEffect(() => {
    if (!autoOpen || !canOpen || workspace || error) return;
    let active = true;
    request<Workspace>(projectUrl(project)+'/workspaces', {
      branch_id: branch.branch_id, revision: branch.revision, graph_name: graph,
    }).then(value => {
      if (active) { setWorkspace(value); onVisible(value.id); }
    }).catch(reason => { if (active) setError(String(reason)); });
    return () => {active=false;};
  }, [autoOpen, canOpen, project, branch.branch_id, branch.revision, graph, workspace, error, onVisible]);
  if (!canOpen) return <p>Для правки исходников нужен доступ ко всему проекту и право редактирования.</p>;
  const loading = <p role="status">Открываем файлы проекта…</p>;
  return <section className="hosted-ide is-open" aria-label="IDE проекта">
    {error ? <p role="alert">{error} <button onClick={()=>setError('')}>Повторить</button></p> :
      workspace ? <Suspense fallback={loading}>
        <BrowserEditor project={project} branch={branch} initial={workspace}
          onClose={() => {setWorkspace(null);onVisible(null);}} />
      </Suspense> : loading}
  </section>;
}
