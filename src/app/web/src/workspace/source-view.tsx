import {Braces, Cable} from './editor/icons.ts';
import { requestId } from '../request-id.ts';
import {diagnosticText,downloadText, stepLabel} from '../presentation.ts';
import { useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ApiError, branchUrl, projectUrl, request } from '../api.ts';
import type { Branch } from '../api.ts';
import WorkspaceControls from './workspace-controls.tsx';
import HostedIDE from './hosted-ide.tsx';
import { editorPoint } from './source-range.ts';

type Source = { source_text: string; source_hash: string; generated: boolean; revision: string;
  source_path?: string; scope?: string; region?: string;
  generated_from_snapshot?: boolean;
  opaque_ranges: { start: number[]; end: number[] }[];
  source_map: Record<string, { start: number[]; end: number[]; source_hash: string }> };

export default function SourceView({ project, branch, user, saving, selected, onSelect, onContext }:
  { project: string; branch: Branch; user: string; saving: boolean; selected: string | null; onSelect: (node: string) => void; onContext: (selection: Record<string, unknown>) => void }) {
  const graph = branch.active_workflow ?? '';
  const [node, setNode] = useState<string | null>(selected);
  const [ideWorkspace, setIdeWorkspace] = useState<string | null>(null);
  const ideVisible = !!ideWorkspace;
  useEffect(() => { setIdeWorkspace(null); }, [project, branch.branch_id, user]);
  const source = useQuery({ queryKey: ['workflow-source', project, branch.branch_id, branch.revision, graph, branch.access.read_paths], enabled: !!graph && !saving,
    queryFn: () => request<Source>(branchUrl(project, branch.branch_id) + '/workflow?' + new URLSearchParams({ object_name: graph, revision: branch.revision })) });
  useEffect(() => {
    if (ideWorkspace) onContext({ view: 'editor', workspace_id: ideWorkspace });
    else if (!saving && source.data) onContext({ view: 'published_source', graph, file: source.data.source_path ?? 'workflow.py',
      sha256: source.data.source_hash, node: node ?? undefined, range: node ? source.data.source_map[node] : undefined });
    else onContext({});
  }, [ideWorkspace, saving, source.data, graph, node, onContext]);
  const text = useRef<HTMLTextAreaElement>(null);
  const [sendingRange, setSendingRange] = useState(false), [rangeStatus, setRangeStatus] = useState('');
  const pendingRange = useRef<{ workspace: string; key: string; body: Record<string, unknown> } | null>(null);
  async function shareRange() {
    if (!source.data || !node || sendingRange) return;
    setSendingRange(true);
    try {
      if (!pendingRange.current) {
        const accepted = source.data, span = accepted.source_map[node];
        if (!span || span.source_hash !== accepted.source_hash) throw new Error(diagnosticText('1945_UI_BLOCK_MAP_STALE: Карта выбранного блока устарела.'));
        const lines = accepted.source_text.split(/\r\n|\r|\n/);
        const workspace = await request<{ id: string; version: number }>(projectUrl(project) + '/workspaces',
          { branch_id: branch.branch_id, revision: accepted.revision, graph_name: graph });
        pendingRange.current = { workspace: workspace.id, key: requestId(),
          body: { version: workspace.version, base_revision: accepted.revision, path: accepted.source_path ?? 'workflow.py',
            sha256: accepted.source_hash, range: { start: editorPoint(lines, span.start), end: editorPoint(lines, span.end) } } };
      }
      const pending = pendingRange.current;
      const reply = await request<{ selection: { file: string } }>(projectUrl(project) + '/workspaces/' + pending.workspace + '/selection', pending.body, pending.key);
      pendingRange.current = null;
      window.dispatchEvent(new CustomEvent('aps-selection',{detail:reply.selection}));
      setRangeStatus('Выделен участок ' + reply.selection.file + '.');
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
    downloadText(source.data.source_path?.split('/').pop() ?? 'workflow.py', source.data.source_text, 'text/x-python;charset=utf-8');
  }
  const waiting = saving && !ideVisible;
  return <>{waiting && <p role="status">Сохранение проекта…</p>}
  <section className="source-view" aria-busy={waiting} inert={waiting}>
    <HostedIDE key={user + ':' + project + ':' + branch.branch_id} project={project} branch={branch} graph={graph} autoOpen={!saving} onVisible={setIdeWorkspace} />
    <div className="ide-extra" id="ide-tools" popover="auto">
    <details className="source-fallback" name="ide-info"><summary><Braces size={14}/>Принятый код вычислений</summary><div>
    <p>{source.data?.generated_from_snapshot ? 'Здесь показан код подготовленных данных. Его правки не меняют программу, которая их создала.'
      : source.data?.scope === 'selected_function_region' ? `Блоки на доске соответствуют вызовам ${source.data.region==='calculation'?'в run_experiment() из':'в участке '+source.data.region+' из'} ${source.data.source_path}. Остальные функции сохраняются без изменений.`
      : 'Здесь показана часть вычислений. Чтобы изменить весь проект, откройте его в IDE.'}</p>
    {graph ? <button disabled={!source.data} onClick={download}>Скачать {source.data?.source_path ?? 'workflow.py'}</button>
      : <p>Сохраните вычисления, чтобы открыть их код Python.</p>}
    {source.error && <p role="alert">{String(source.error)}</p>}
    {source.data && <><nav aria-label="Шаги в исходнике">{Object.keys(source.data.source_map).map((id,i) =>
      <button key={id} aria-pressed={node === id} onClick={() => { setNode(id); text.current?.focus(); }}>{stepLabel(id,'Шаг '+(i+1))}</button>)}
      <button disabled={!node || !source.data.source_map[node]} onClick={() => node && onSelect(node)}>Показать блок на доске</button>
      <button disabled={sendingRange || !node || !source.data.source_map[node] || !branch.access.capabilities.includes('edit')}
        onClick={() => void shareRange()}>{pendingRange.current ? 'Повторить передачу участка' : 'Передать участок в IDE'}</button></nav>
      {rangeStatus && <p role="status">{rangeStatus}</p>}
      <textarea ref={text} aria-label={source.data.source_path ?? 'workflow.py'} readOnly spellCheck={false} value={source.data.source_text} />

      {!!source.data.opaque_ranges.length && <p>Код за пределами выбранного участка сохраняется и при просмотре не выполняется.</p>}</>}
    </div></details>
    <details name="ide-info"><summary><Cable size={14}/>Внешний редактор</summary><div><WorkspaceControls key={user + ':' + project + ':' + branch.branch_id} project={project} branch={branch} graph={graph} /></div></details></div>
  </section></>;
}
