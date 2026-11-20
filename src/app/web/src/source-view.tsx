import { useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { branchUrl, request } from './api.ts';
import type { Branch } from './api.ts';
import WorkspaceControls from './workspace-controls.tsx';
import HostedIDE from './hosted-ide.tsx';

type Source = { source_text: string; source_hash: string; generated: boolean; revision: string;
  source_path?: string; scope?: string; region?: string;
  opaque_ranges: { start: number[]; end: number[] }[];
  source_map: Record<string, { start: number[]; end: number[]; source_hash: string }> };

export default function SourceView({ project, branch, user, initialGraph, selected, onSelect }:
  { project: string; branch: Branch; user: string; initialGraph?: string; selected: string | null; onSelect: (graph: string, node: string) => void }) {
  const graphs = Object.values(branch.project.items ?? {}).filter(item => item.type === 'PipelineDefinition');
  const [graph, setGraph] = useState(initialGraph ?? graphs[0]?.name ?? '');
  const [node, setNode] = useState<string | null>(selected);
  const [ideVisible, setIdeVisible] = useState(false);
  useEffect(() => { setIdeVisible(false); }, [project, branch.branch_id, user]);
  const source = useQuery({ queryKey: ['workflow-source', project, branch.branch_id, branch.revision, graph, branch.access.read_paths], enabled: !!graph,
    queryFn: () => request<Source>(branchUrl(project, branch.branch_id) + '/workflow?' + new URLSearchParams({ object_name: graph, revision: branch.revision })) });
  const text = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const span = node && source.data?.source_map[node];
    if (!span || !source.data || !text.current) return;
    const lines = source.data.source_text.split('\n');
    const offset = ([line, column]: number[]) => lines.slice(0, line - 1).reduce((total, value) => total + value.length + 1, 0)
      + Array.from(lines[line - 1] ?? '').slice(0, column).join('').length;
    text.current.focus(); text.current.setSelectionRange(offset(span.start), offset(span.end));
  }, [source.data, node]);
  function download() {
    if (!source.data) return;
    const url = URL.createObjectURL(new Blob([source.data.source_text], { type: 'text/x-python;charset=utf-8' }));
    const anchor = document.createElement('a'); anchor.href = url; anchor.download = source.data.source_path?.split('/').pop() ?? 'workflow.py'; anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return <section className="source-view">
    <HostedIDE key={user + ':' + project + ':' + branch.branch_id} project={project} branch={branch} graph={graph} onVisible={setIdeVisible} />
    <details className="source-fallback" hidden={ideVisible}><summary>Просмотр принятой декларации графа</summary>
    <p>{source.data?.scope === 'selected_function_region' ? `Граф связан с участком ${source.data.region} в ${source.data.source_path}. Остальные функции сохраняются как пользовательский код.`
      : 'Это частичная проекция PipelineDefinition. Полный проект редактируется в IDE.'}</p>
    <header><label>Исходник графа<select value={graph} onChange={event => { setGraph(event.target.value); setNode(null); }}>
      {graphs.map(value => <option key={value.name}>{value.name}</option>)}</select></label>
      <button disabled={!source.data} onClick={download}>Скачать {source.data?.source_path ?? 'workflow.py'}</button>
      <span>Просмотр принятой версии</span></header>
    {!graphs.length && <p>Сохраните вычислительный граф, чтобы открыть его декларацию Python.</p>}
    {source.error && <p role="alert">{String(source.error)}</p>}
    {source.data && <><nav aria-label="Шаги в исходнике">{Object.keys(source.data.source_map).map(id =>
      <button key={id} aria-pressed={node === id} onClick={() => { setNode(id); text.current?.focus(); }}>{id}</button>)}
      <button disabled={!node || !source.data.source_map[node]} onClick={() => node && onSelect(graph, node)}>Показать блок на доске</button></nav>
      <textarea ref={text} aria-label={source.data.source_path ?? 'workflow.py'} readOnly spellCheck={false} value={source.data.source_text} />
      <small>Ревизия {source.data.revision} · SHA-256 {source.data.source_hash}</small>
      {!!source.data.opaque_ranges.length && <p>Соседний пользовательский код сохранён отдельно от проекции графа и при просмотре не выполняется.</p>}</>}
    </details>
    {!ideVisible && <WorkspaceControls key={user + ':' + project + ':' + branch.branch_id} project={project} branch={branch} graph={graph} />}
    <p>Расширение APS отдельно применяет граф или целую программу. RunScript требует настроенный контейнерный пул и выбранное окружение.</p>
  </section>;
}
