import { lazy, Suspense, useContext, useEffect, useState } from 'react';
import {Display} from '../knowledge/display.ts';
import {diagnosticText} from '../presentation.ts';
import { projectUrl, request, type Branch } from '../api.ts';
import type { Workspace } from './browser-editor.tsx';

const BrowserEditor = lazy(() => import('./browser-editor.tsx'));

export default function HostedIDE({ project, branch, graph, autoOpen, onVisible }: {
  project: string; branch: Branch; graph: string; autoOpen: boolean; onVisible: (workspace: string | null) => void;
}) {
  const [workspace,setWorkspace] = useState<Workspace|null>(null);
  const link=useContext(Display);
  const [error,setError] = useState('');
  const canOpen = (branch.access.capabilities.includes('edit') || !!link?.workspace_id) && branch.access.read_paths.includes('');
  useEffect(() => {
    if (!autoOpen || !canOpen || workspace || error) return;
    let active = true;
    const root=projectUrl(project)+'/workspaces';
    const load=link?.workspace_id ? request<Workspace&{branch_id:string}>(root+'/'+encodeURIComponent(link.workspace_id)).then(value=>{
      if(value.branch_id!==branch.branch_id || link.commit&&link.commit!==value.head_commit ||
          link.path&&!Object.hasOwn(value.files,link.path))
        throw Error(diagnosticText('2688_UI_MCP_WORKSPACE_CHANGED: Файл или состояние рабочей области изменились. Запросите актуальную ссылку в APS.'));
      return value;
    }) : request<Workspace>(root, {
      branch_id: branch.branch_id, revision: branch.revision, graph_name: graph,
    });
    load.then(value => {
      if (active) { setWorkspace(value); onVisible(value.id); }
    }).catch(reason => { if (active) setError(String(reason)); });
    return () => {active=false;};
  }, [autoOpen, canOpen, project, branch.branch_id, branch.revision, graph, workspace, error, onVisible, link]);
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
