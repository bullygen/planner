import {diagnosticText} from '../../../ide_extension/presentation.cjs';
import { requestId } from '../request-id.ts';
import { useRef, useState } from 'react';
import { ApiError, projectUrl, request } from '../api.ts';
import type { DomainContext } from '../forms/domain-fields.tsx';
import ContractForm from '../forms/contract-forms.tsx';

type Parameter = { value: unknown; title?: string; unit?: string; targets?: {path:unknown[]}[]; overrides?:unknown; source_map: { path: string; start: number[] } };
type Collection = { parameter_id: string; row_id: string; base_hash: string | null; value: Record<string, unknown> | null; id_field: string };
type State = { version: number; parameters: Record<string, Parameter>; collection?: Collection };
type CollectionSelection = { parameterId: string; rowId: string; formId?: string };

function editableParameter(row:Parameter) {
  return !row.overrides && !row.targets?.some(target=>target.path.length === 1 && target.path[0] === 'name');
}

export default function SourceParameters({ context, name, collection, editable = true }: {
  context: DomainContext; name: string; collection?: CollectionSelection; editable?: boolean;
}) {
  const [workspace, setWorkspace] = useState(''), [state, setState] = useState<State | null>(null);
  const [texts, setTexts] = useState<Record<string, string>>({}), [older, setOlder] = useState<Record<string, string> | null>(null);
  const [busy, setBusy] = useState(false), [message, setMessage] = useState('');
  const latestTexts = useRef<Record<string, string>>({});
  const pending = useRef<{ body: Record<string, unknown>; key: string; texts: Record<string, string> } | null>(null);
  const base = projectUrl(context.projectId);
  const key = (id: string) => 'aps-generator:' + id + ':' + context.branchId + ':' + name
    + (collection ? ':collection:' + JSON.stringify([collection.parameterId, collection.rowId]) : '');
  async function open() {
    setBusy(true); setMessage('');
    try {
      const ws = await request<{ id: string }>(base + '/workspaces', { branch_id: context.branchId, revision: context.revision,
        graph_name: '', prepared_object: name });
      const value = await request<State>(base + '/workspaces/' + ws.id + '/parameters?' + new URLSearchParams({ base_revision: context.revision, object_name: name,
        ...(collection ? { collection_id: collection.parameterId, row_id: collection.rowId } : {}) }));
      setWorkspace(ws.id); setState(value);
      const actual = Object.fromEntries(Object.entries(value.parameters).map(([id, row]) => [id,
        typeof row.value === 'string' ? row.value : JSON.stringify(row.value)]));
      if (collection) actual[collection.parameterId] = JSON.stringify(value.collection!.value, null, 2);
      try {
        const saved = JSON.parse(sessionStorage.getItem(key(ws.id)) ?? 'null');
        pending.current = saved?.pending ?? null;
        if (saved?.version === value.version) Object.assign(actual, saved.texts);
        else setOlder(saved?.texts ?? null);
      } catch { /* A corrupt browser draft does not replace server code. */ }
      latestTexts.current = actual; setTexts(actual);
    } catch (error) { setMessage(String(error)); } finally { setBusy(false); }
  }
  function edit(id: string, text: string) {
    const next = { ...latestTexts.current, [id]: text }; latestTexts.current = next; setTexts(next);
    try { sessionStorage.setItem(key(workspace), JSON.stringify({ version: state!.version, texts: next, pending: pending.current })); }
    catch { setMessage(diagnosticText('2129_UI_PREPARATION_DRAFT_NOT_SAVED: Не удалось сохранить черновик вкладки; оставьте окно открытым до сохранения кода.')); }
  }
  async function save() {
    if (!state) return;
    setBusy(true); setMessage('');
    try {
      if (!pending.current) {
        const values: Record<string, unknown> = {};
        if (collection && state.collection) {
          const row = state.collection, value = JSON.parse(latestTexts.current[collection.parameterId]);
          if (JSON.stringify(value) !== JSON.stringify(row.value)) {
            const edits = state.parameters[collection.parameterId].value as { id: string; base: string | null; value: unknown }[];
            values[collection.parameterId] = [...edits.filter(edit => edit.id !== row.row_id),
              ...(!row.base_hash && value === null ? [] : [{ id: row.row_id, base: row.base_hash, value }])];
          }
        } else for (const [id, row] of Object.entries(state.parameters)) {
          if (!editableParameter(row)) continue;
          const value = typeof row.value === 'string' ? latestTexts.current[id] : JSON.parse(latestTexts.current[id]);
          if (JSON.stringify(value) !== JSON.stringify(row.value)) values[id] = value;
        }
        if (!Object.keys(values).length) { setMessage('Параметры не изменились.'); return; }
        pending.current = { body: { version: state.version, base_revision: context.revision, object_name: name, values, auto_names: true },
          key: requestId(), texts: { ...latestTexts.current } };
        sessionStorage.setItem(key(workspace), JSON.stringify({ version: state.version, texts: latestTexts.current, pending: pending.current }));
      }
      const sent = pending.current;
      const saved = await request<State>(base + '/workspaces/' + workspace + '/parameters', sent.body, sent.key);
      setState({ ...saved, collection: state.collection && collection ? { ...state.collection,
        value: JSON.parse(sent.texts[collection.parameterId]) } : undefined }); pending.current = null;
      if (JSON.stringify(latestTexts.current) !== JSON.stringify(sent.texts)) {
        sessionStorage.setItem(key(workspace), JSON.stringify({ version: saved.version, texts: latestTexts.current }));
        setMessage('Предыдущее сохранение подтверждено. Более новый текст оставлен черновиком.');
      } else {
        sessionStorage.removeItem(key(workspace));
        setMessage('Параметры сохранены в личном коде. Принятый мир не изменён: выполните подготовку и примите новый снимок.');
      }
    } catch (error) {
      if (error instanceof ApiError && error.status >= 400 && error.status < 500) {
        pending.current = null;
        sessionStorage.setItem(key(workspace), JSON.stringify({ version: state.version, texts: latestTexts.current }));
      }
      setMessage(String(error));
    } finally { setBusy(false); }
  }
  let record: Record<string, unknown> | null = null;
  if (collection) {
    try { const value = JSON.parse(texts[collection.parameterId]);
      if (value && typeof value === 'object' && !Array.isArray(value)) record = value;
    } catch { /* An invalid recovered draft stays editable as text. */ }
  }
  return <section className="source-parameters" aria-label="Параметры генератора">
    <button disabled={busy} onClick={() => void open()}>{state ? 'Перечитать параметры кода' : collection ? 'Переопределить строку в коде' : 'Параметры генератора'}</button>
    {state && <>
      <p>Литералы из личного кода. Правка требует новой подготовки; опубликованные объекты сохраняются.</p>
      {older && <button onClick={() => { const next = { ...texts, ...older }; latestTexts.current = next; setTexts(next); setOlder(null); }}>Вернуть предыдущий черновик для сравнения</button>}
      {collection && state.collection ? <>
        <p>Строка {collection.rowId}. Правка закреплена за исходной строкой генератора; её изменение потребует согласования.</p>
        {collection.formId && context.forms[collection.formId] && record
          ? <ContractForm id={collection.formId} descriptor={context.forms[collection.formId]} data={record}
            context={context} disabled={!editable} readOnlyFields={[state.collection.id_field]}
            onChange={value => edit(collection.parameterId, JSON.stringify(value, null, 2))} />
          : <label>Переопределение строки<textarea disabled={!editable} value={texts[collection.parameterId] ?? ''}
            onChange={event => edit(collection.parameterId, event.target.value)} /></label>}
      </> : Object.entries(state.parameters).filter(([,row])=>editableParameter(row)).map(([id, row]) => <label key={id}>{row.title ?? id}{row.unit ? ', ' + row.unit : ''}
        {row.value !== null && typeof row.value === 'object'
          ? <textarea disabled={!editable} aria-label={row.title ?? id} value={texts[id] ?? ''} onChange={event => edit(id, event.target.value)} />
          : <input disabled={!editable} aria-label={row.title ?? id} value={texts[id] ?? ''} onChange={event => edit(id, event.target.value)} />}
        <small>{row.source_map.path}:{row.source_map.start[0]}</small>
      </label>)}
      <button disabled={busy || !editable} onClick={() => void save()}>Сохранить параметры в код</button>
    </>}
    {message && <p role="status">{message}</p>}
  </section>;
}
