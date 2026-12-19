import { useEffect, useState, useSyncExternalStore } from 'react';
import { type QueryClient, onlineManager, useQueryClient } from '@tanstack/react-query';
import { projectUrl } from '../api.ts';

export function refreshRemoved(queries:QueryClient, project:string, job:string) {
  const workspace=projectUrl(project)+'/workspaces/';
  for(const name of ['job','calendar-job']){
    const key=[name,project,job];
    if(queries.getQueryData(key)) queries.setQueryData(key,{id:job,status:'DELETED',phase:'DELETED'});
  }
  queries.removeQueries({predicate:({queryKey:[kind,base,...rest]})=>
    (base===project || String(base).startsWith(workspace)) && rest.includes(job) &&
    ['result','editor-result','script-outputs','history-job','project-run-context',
      'calendar-outputs','calendar-output-page','calendar','calendar-slots','calendar-compare','start-comparison'].includes(String(kind))});
  void queries.invalidateQueries({predicate:({queryKey:[kind,base]})=>
    (base===project || String(base).startsWith(workspace)) &&
    ['calendar-runs','latest-calendar','project-runs','history-runs','script-inputs','editor-jobs','editor-job','training-results'].includes(String(kind))});
}

export function useProjectEvents(project: string) {
  const queries = useQueryClient();
  const online = useSyncExternalStore(onlineManager.subscribe, () => onlineManager.isOnline());
  const [connected, setConnected] = useState(false);
  useEffect(() => {
    if (!online) {
      setConnected(false);
      return;
    }
    const source = new EventSource(projectUrl(project) + '/events/stream');
    let timer: ReturnType<typeof setTimeout> | undefined;
    let accessChanged = false;
    let refreshHistory = false;
    const refresh = (checkAccess = false, history = true) => {
      refreshHistory ||= history;
      accessChanged ||= checkAccess;
      if (timer !== undefined) return;
      timer = setTimeout(() => {
        timer = undefined;
        if (accessChanged) {
          accessChanged = false;
          void queries.invalidateQueries({ queryKey: ['projects'] });
          void queries.invalidateQueries({ queryKey: ['project-inputs', project] });
        }
        for (const key of ['branch', 'docs', 'job', 'result', 'reference-search', 'reference-document', 'project-runs', 'project-run-context', 'workflow-source',
          'history-runs', 'history-job',
          ...(refreshHistory ? ['history-branches', 'project-history', 'history-snapshot', 'history-diff', 'reviews', 'review', 'visibility'] : [])]) {
          void queries.invalidateQueries({ queryKey: [key, project] });
        }
        refreshHistory = false;
      }, 80);
    };
    source.onopen = () => { setConnected(true); refresh(true); };
    source.onerror = () => { setConnected(false); refresh(true); };
    source.addEventListener('access.changed', () => refresh(true));
    source.addEventListener('access.revoked', () => { source.close(); setConnected(false); refresh(true); });
    const refreshData = () => refresh();
    source.onmessage = refreshData;
    source.addEventListener('job.changed', event => {
      // Progress changes the run, not the revision or its immutable diff.
      refresh(false, false);
      const row = JSON.parse(event.data);
      if (row.payload?.status === 'DELETED') refreshRemoved(queries,project,row.run_id);
    });
    for (const name of ['project.created', 'branch.created', 'revision.changed', 'graph.changed', 'docs.saved', 'docs.sync', 'review.changed', 'visibility.changed']) {
      source.addEventListener(name, refreshData);
    }
    return () => { source.close(); if (timer !== undefined) clearTimeout(timer); };
  }, [project, queries, online]);
  return connected;
}
