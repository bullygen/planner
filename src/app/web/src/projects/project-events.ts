import { useEffect, useState, useSyncExternalStore } from 'react';
import { onlineManager, useQueryClient } from '@tanstack/react-query';
import { projectUrl } from '../api.ts';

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
    const refresh = (checkAccess = false) => {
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
          'history-branches', 'project-history', 'history-snapshot', 'history-diff', 'history-runs', 'history-job', 'reviews', 'review', 'visibility']) {
          void queries.invalidateQueries({ queryKey: [key, project] });
        }
      }, 80);
    };
    source.onopen = () => { setConnected(true); refresh(true); };
    source.onerror = () => { setConnected(false); refresh(true); };
    source.addEventListener('access.changed', () => refresh(true));
    source.addEventListener('access.revoked', () => { source.close(); setConnected(false); refresh(true); });
    const refreshData = () => refresh();
    source.onmessage = refreshData;
    for (const name of ['project.created', 'branch.created', 'revision.changed', 'graph.changed', 'job.changed', 'docs.saved', 'docs.sync', 'review.changed', 'visibility.changed']) {
      source.addEventListener(name, refreshData);
    }
    return () => { source.close(); if (timer !== undefined) clearTimeout(timer); };
  }, [project, queries, online]);
  return connected;
}
