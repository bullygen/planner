import { useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ApiError, branchUrl, projectUrl, request } from './api.ts';
import type { Branch } from './api.ts';
import WorkspaceControls from './workspace-controls.tsx';
import HostedIDE from './hosted-ide.tsx';
import { editorPoint } from './source-range.ts';

type Source = { source_text: string; source_hash: string; generated: boolean; revision: string;
  source_path?: string; scope?: string; region?: string;
  generated_from_snapshot?: boolean;
  opaque_ranges: { start: number[]; end: number[] }[];
  source_map: Record<string, { start: number[]; end: number[]; source_hash: string }> };

export default function SourceView({ project, branch, user, initialGraph, selected, onSelect, onContext }:
  { project: string; branch: Branch; user: string; initialGraph?: string; selected: string | null; onSelect: (graph: string, node: string) => void; onContext: (selection: Record<string, unknown>) => void }) {
  const graphs = Object.values(branch.project.items ?? {}).filter(item => item.type === 'PipelineDefinition');
  const [graph, setGraph] = useState(initialGraph ?? graphs[0]?.name ?? '');
  const [node, setNode] = useState<string | null>(selected);
  const [ideWorkspace, setIdeWorkspace] = useState<string | null>(null);
  const ideVisible = !!ideWorkspace;
  useEffect(() => { setIdeWorkspace(null); }, [project, branch.branch_id, user]);
  const source = useQuery({ queryKey: ['workflow-source', project, branch.branch_id, branch.revision, graph, branch.access.read_paths], enabled: !!graph,
    queryFn: () => request<Source>(branchUrl(project, branch.branch_id) + '/workflow?' + new URLSearchParams({ object_name: graph, revision: branch.revision })) });
  useEffect(() => {
    if (ideWorkspace) onContext({ view: 'code-server', workspace_id: ideWorkspace });
    else if (source.data) onContext({ view: 'published_source', graph, file: source.data.source_path ?? 'workflow.py',
      sha256: source.data.source_hash, node: node ?? undefined, range: node ? source.data.source_map[node] : undefined });
    else onContext({});
  }, [ideWorkspace, source.data, graph, node, onContext]);
  const text = useRef<HTMLTextAreaElement>(null);
  const [sendingRange, setSendingRange] = useState(false), [rangeStatus, setRangeStatus] = useState('');
  const pendingRange = useRef<{ workspace: string; key: string; body: Record<string, unknown> } | null>(null);
  async function shareRange() {
    if (!source.data || !node || sendingRange) return;
    setSendingRange(true);
    try {
      if (!pendingRange.current) {
        const accepted = source.data, span = accepted.source_map[node];
        if (!span || span.source_hash !== accepted.source_hash) throw new Error('Карта выбранного блока устарела.');
        const lines = accepted.source_text.split(/\r\n|\r|\n/);
        const workspace = await request<{ id: string; version: number }>(projectUrl(project) + '/workspaces',
          { branch_id: branch.branch_id, revision: accepted.revision, graph_name: graph });
        pendingRange.current = { workspace: workspace.id, key: crypto.randomUUID(),
          body: { version: workspace.version, base_revision: accepted.revision, path: accepted.source_path ?? 'workflow.py',
            sha256: accepted.source_hash, range: { start: editorPoint(lines, span.start), end: editorPoint(lines, span.end) } } };
      }
      const pending = pendingRange.current;
      const reply = await request<{ selection: { file: string } }>(projectUrl(project) + '/workspaces/' + pending.workspace + '/selection', pending.body, pending.key);
      pendingRange.current = null;
      setRangeStatus('Передан участок ' + reply.selection.file + '. В редакторе выполните «APS: Открыть переданное выделение».');
    } catch (error) {
      if (error instanceof ApiError && error.status >= 400 && error.status < 500) pendingRange.current = null;
      setRangeStatus(String(error));
    } finally { setSendingRange(false); }
  }
  useEffect(() => {
    const span = node && source.data?.source_map[node];
    if (!span || !source.data || !text.current) return;
    const lines = source.data.source_text.split(/\r\n|\r|\n/);
    const offset = (coordinates: number[]) => {
      const point = editorPoint(lines, coordinates);
      return lines.slice(0, point.line).reduce((total, value) => total + value.length + 1, point.character);
    };
    text.current.focus(); text.current.setSelectionRange(offset(span.start), offset(span.end));
  }, [source.data, node]);
  function download() {
    if (!source.data) return;
    const url = URL.createObjectURL(new Blob([source.data.source_text], { type: 'text/x-python;charset=utf-8' }));
    const anchor = document.createElement('a'); anchor.href = url; anchor.download = source.data.source_path?.split('/').pop() ?? 'workflow.py'; anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return <section className="source-view">
    <HostedIDE key={user + ':' + project + ':' + branch.branch_id} project={project} branch={branch} graph={graph} onVisible={setIdeWorkspace} />
    <details className="source-fallback" hidden={ideVisible}><summary>Просмотр принятой декларации графа</summary>
    <p>{source.data?.generated_from_snapshot ? 'Это декларация подготовленного снимка. Её правки не переписывают исходный пользовательский генератор.'
      : source.data?.scope === 'selected_function_region' ? `Граф связан с участком ${source.data.region} в ${source.data.source_path}. Остальные функции сохраняются как пользовательский код.`
      : 'Это частичная проекция PipelineDefinition. Полный проект редактируется в IDE.'}</p>
    <header><label>Исходник графа<select value={graph} onChange={event => { setGraph(event.target.value); setNode(null); }}>
      {graphs.map(value => <option key={value.name}>{value.name}</option>)}</select></label>
      <button disabled={!source.data} onClick={download}>Скачать {source.data?.source_path ?? 'workflow.py'}</button>
      <span>Просмотр принятой версии</span></header>
    {!graphs.length && <p>Сохраните вычислительный граф, чтобы открыть его декларацию Python.</p>}
    {source.error && <p role="alert">{String(source.error)}</p>}
    {source.data && <><nav aria-label="Шаги в исходнике">{Object.keys(source.data.source_map).map(id =>
      <button key={id} aria-pressed={node === id} onClick={() => { setNode(id); text.current?.focus(); }}>{id}</button>)}
      <button disabled={!node || !source.data.source_map[node]} onClick={() => node && onSelect(graph, node)}>Показать блок на доске</button>
      <button disabled={sendingRange || !node || !source.data.source_map[node] || !branch.access.capabilities.includes('edit')}
        onClick={() => void shareRange()}>{pendingRange.current ? 'Повторить передачу участка' : 'Передать участок в IDE'}</button></nav>
      {rangeStatus && <p role="status">{rangeStatus}</p>}
      <textarea ref={text} aria-label={source.data.source_path ?? 'workflow.py'} readOnly spellCheck={false} value={source.data.source_text} />
      <small>Ревизия {source.data.revision} · SHA-256 {source.data.source_hash}</small>
      {!!source.data.opaque_ranges.length && <p>Соседний пользовательский код сохранён отдельно от проекции графа и при просмотре не выполняется.</p>}</>}
    </details>
    {!ideVisible && <WorkspaceControls key={user + ':' + project + ':' + branch.branch_id} project={project} branch={branch} graph={graph} />}
    <p>Расширение APS отдельно применяет граф или целую программу. RunScript требует настроенный контейнерный пул и выбранное окружение.</p>
  </section>;
}
