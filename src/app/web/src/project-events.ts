import { useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { projectUrl } from './api.ts';

export type GraphChange={branch_id:string;revision:string;entity_ref:string;payload:{previous_graph?:string}};

export function useProjectEvents(project: string, onGraph?: (event:GraphChange)=>void) {
  const queries = useQueryClient();
  const listener=useRef(onGraph); listener.current=onGraph;
  const [connected, setConnected] = useState(false);
  useEffect(() => {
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
    source.addEventListener('graph.changed', event=>{
      if (listener.current) listener.current(JSON.parse((event as MessageEvent).data) as GraphChange);
    });
    for (const name of ['project.created', 'branch.created', 'revision.changed', 'graph.changed', 'job.changed', 'docs.saved', 'docs.sync', 'review.changed', 'visibility.changed']) {
      source.addEventListener(name, refreshData);
    }
    return () => { source.close(); if (timer !== undefined) clearTimeout(timer); };
  }, [project, queries]);
  return connected;
}
