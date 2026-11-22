import { useEffect, useRef, useState } from 'react';
import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { ApiError, branchUrl, projectUrl, request } from './api.ts';
import type { Branch, Job } from './api.ts';
import { budgetErrors, environmentError } from './submission.ts';
import type { Budget, EnvironmentChoice, RunOptions } from './submission.ts';
import { readableName, when, shownJson } from './presentation.ts';
import CalendarFigure from './calendar-figure.tsx';
import type { AxisTicks, CalendarAction, DensityBin, DomainBand, Interval, PickedActivity } from './calendar-figure.tsx';
import {activityStyle,basisLabels,type DriveInterval} from './calendar-lanes.ts';
import {SlotOrigin} from './calendar-solver.tsx';
import type {SolverOrigin} from './calendar-solver.tsx';
import BenchmarkResult from './benchmark-result.tsx';

type Plan = { resource_labels?:Record<string,string>; drive_intervals?:DriveInterval[]; solver_origin:SolverOrigin; domain_bands:DomainBand[]; time_axis:AxisTicks; clock_ticks_s:number[]; clock_ticks_utc:string[]; source: { plan: string; revision: string; plan_fingerprint: string }; epoch_utc: string;
  time_scale: string; scheduler_id?:string; program_source?: string; horizon_s: number; density:DensityBin[]; matched:number; status: string; actions: CalendarAction[]; next_offset: number | null;
  diagnostics: {engine?:{name:string;plugin_version?:string};gds_grid_cells?:number;planning_quantum_s?:number;search_window_s?:number[];
    stop_reason?:string;solver_methods?:string[];solver_calls?:string[];gds_counters?:Record<string,unknown>;
    physical_checks?:number;last_candidate_violation_count?:number;
    last_candidate_violations?:{code:string;message:string;activity_ids?:string[];observed?:unknown}[]}; recalculate?:{step:string;operation:string;name:string;job:string}[]; entry_states:{action_id:string;station_id?:string;time_s?:number;entry_state:unknown}[];
  violations: { code: string; message: string; activity_ids: string[] }[]; violation_count: number; repair_receipt?: unknown };
type Props = { project: string; branch: Branch; user: string; editable: boolean; budget: Budget | null;
  environment: EnvironmentChoice; schedulerMethods?: Record<string,string[]>; options?: RunOptions; onClose: () => void; onRevision: () => void };
type Mode = 'save' | 'check' | 'repair';
type Intent = { key: string; mode: Mode; body: { base_revision: string; job: string; step: string | null; variant?: string; name: string;
  changes: { action_id: string; patch: Patch }[] }; attributes: Record<string, unknown>; environment: EnvironmentChoice };
type Patch = Interval & { locked?: true };
type Draft = { edits: Record<string, Patch>; name: string; base: string; pending?: Intent };
const methodNames: Record<string,string> = {solve_gds:'Сетевой поиск GDS',greedy:'Жадный поиск',min_conflicts:'Минимизация конфликтов'};
const number = (value: string) => value.trim() === '' ? NaN : Number(value);

function CandidateObservation({value}:{value:unknown}) {
  if (!value || typeof value!=='object' || !('products' in value) || !Array.isArray(value.products) ||
      !('deadline_s' in value) || typeof value.deadline_s!=='number' ||
      !value.products.every(p=>p && typeof p.observation_id==='string' && typeof p.band==='string' && typeof p.status==='string'))
    return <pre>{shownJson(value)}</pre>;
  const deadline=value.deadline_s;
  return <>
    <p>Срок доставки {deadline} с{'receiver_id' in value && typeof value.receiver_id==='string' && ' · получатель '+value.receiver_id}
      {'sent_bytes' in value && typeof value.sent_bytes==='number' && ' · передано '+value.sent_bytes+' байт'}</p>
    <ul>{value.products.map((product,i)=><li key={i}>{product.observation_id} · {product.band} · {product.status}
      {typeof product.received_at_s==='number' && ' · поступление '+(product.time_is_upper_bound?'≤ ':'')+product.received_at_s+' с'}</li>)}</ul>
  </>;
}

function Editor({ props, job, step, variant, onJob }: { props: Props; job: string; step: string | null; variant?: string; onJob: (id: string) => void }) {
  const { project, branch, user, editable, budget, environment, options } = props;
  const root = branchUrl(project, branch.branch_id), address = projectUrl(project) + '/jobs/' + job + '/calendar';
  const storage = JSON.stringify(['aps-calendar', user, project, branch.branch_id, job, step, variant]);
  const [draft, setDraft] = useState<Draft>(() => {
    try { const raw = sessionStorage.getItem(storage); if (raw) return JSON.parse(raw); } catch { /* no saved draft */ }
    return { name: 'План ' + new Date().toLocaleString('ru-RU').replaceAll(':','-'), edits: {}, base: branch.revision };
  });
  const [detailsOpen,setDetailsOpen]=useState(false);
  const [selected, select] = useState(''), [zone, setZone] = useState('UTC');
  const [station,setStation]=useState('');
  const [activity,setActivity]=useState<PickedActivity|null>(null);
  const [cursor,setCursor]=useState<number|null>(null);
  const [range, setRange] = useState<[number, number] | null>(null), [offset, setOffset] = useState(0);
  const [left, setLeft] = useState(''), [right, setRight] = useState('');
  const [method, setMethod] = useState('');
  const [scope, setScope] = useState('local'), [repairStart, setRepairStart] = useState(''), [repairEnd, setRepairEnd] = useState('');
  const [error, setError] = useState(''), [message, setMessage] = useState(''), [busy, setBusy] = useState(false);
  const query = useQuery({ queryKey: ['calendar', project, job, step, variant, range, offset], queryFn: () => {
    const params = new URLSearchParams({ offset: String(offset) });
    if (step !== null) params.set('step', step);
    if (variant !== undefined) params.set('variant', variant);
    if (range) { params.set('start_s', String(range[0])); params.set('end_s', String(range[1])); }
    return request<Plan>(address + '?' + params);
  }, placeholderData: previous => previous, staleTime: Infinity });
  function retain(next: Draft) { sessionStorage.setItem(storage, JSON.stringify(next)); setDraft(next); }
  const plan = query.data;
  const action = plan?.actions.find(a => a.id === selected) ?? plan?.actions[0];
  const id = action?.id ?? '', interval = draft.edits[id] ?? action;
  function pickTime(t:number){
    setCursor(t);
    const matches=plan?.actions.filter(a=>a.start_s<=t && t<a.start_s+a.duration_s) ?? [];
    if(matches.length===1)select(matches[0].id);
  }
  function pickAction(key:string){
    setActivity(null);select(key);setDetailsOpen(true);
    const placement=draft.edits[key] ?? plan?.actions.find(a=>a.id===key);
    if(placement) setCursor(placement.start_s);
  }
  const [start, setStart] = useState(''), [duration, setDuration] = useState('');
  useEffect(() => {
    setStart(String(interval?.start_s ?? '')); setDuration(String(interval?.duration_s ?? ''));
  }, [id, interval?.start_s, interval?.duration_s]);
  useEffect(() => {
    const win = action?.windows.find(w => w[0] <= action.start_s && action.start_s < w[1]) ?? action?.windows[0];
    setRepairStart(String(win?.[0] ?? 0)); setRepairEnd(String(win?.[1] ?? plan?.horizon_s ?? ''));
  }, [id, plan, action]);
  function edit(key: string, patch: Patch) {
    setActivity(null);
    if (!editable || busy || draft.pending) return;
    if (!Number.isFinite(patch.start_s) || !Number.isFinite(patch.duration_s) || patch.duration_s <= 0) {
      setError('Укажите конечное начало и положительную длительность.'); return;
    }
    try { retain({ ...draft, edits: { ...draft.edits, [key]: { ...draft.edits[key], ...patch } } }); select(key); setError(''); setMessage('Черновик сохранён в этой вкладке.'); }
    catch (reason) { setError(String(reason)); }
  }
  async function submit(mode: Mode) {
    if (!plan || busy) return;
    setBusy(true); setError(''); setMessage('');
    try {
      let pending = draft.pending;
      if (!pending) {
        const attributes: Record<string, unknown> = { compute_budget: budget };
        if (mode === 'repair' && method) attributes.solver_method = method;
        if (mode === 'repair' && scope !== 'global') {
          const a = number(repairStart), b = scope === 'suffix' ? plan.horizon_s : number(repairEnd);
          if (!Number.isFinite(a) || !Number.isFinite(b) || a >= b) throw Error('Проверьте область ремонта в секундах.');
          attributes.window_s = [a,b];
          if (scope === 'local' && action) attributes.goal_ids = [action.goal];
        }
        pending = { key: crypto.randomUUID(), mode, environment, attributes, body: { base_revision: draft.base,
          job, step, ...(variant !== undefined ? { variant } : {}), name: draft.name, changes: Object.entries(draft.edits).map(([action_id, patch]) => ({ action_id, patch })) } };
        retain({ ...draft, pending });
      }
      const version = await request<{ revision: string; kind: 'program' | 'schedule' }>(root + '/calendar', pending.body, pending.key);
      if (pending.mode !== 'save') {
        const accepted = await request<{ job_id: string }>(root + '/jobs', { revision: version.revision, operation: version.kind === 'program' ? 'run_task' : pending.mode,
          object_name: pending.body.name, attributes: version.kind === 'program'
            ? { ...pending.attributes, task: 'evaluate_experiment_system', repair_limit: 0 } : pending.attributes,
          ...(pending.environment ? { environment: { id: pending.environment.id, revision: pending.environment.revision } } : {}) }, pending.key);
        onJob(accepted.job_id);
      }
      retain({ base: version.revision, name: 'План ' + new Date().toLocaleString('ru-RU').replaceAll(':','-'), edits: {} });
      setMessage('Версия ' + pending.body.name + ' сохранена.'); props.onRevision();
    } catch (reason) {
      setError(String(reason));
      if (reason instanceof ApiError && reason.status >= 400 && reason.status < 500) {
        // Preserve coordinates. The user can bind them to a newer branch head explicitly.
        retain({ ...draft, pending: undefined }); props.onRevision();
      }
    } finally { setBusy(false); }
  }
  if (query.isPending) return <p>Загрузка интервалов…</p>;
  if (!plan || query.error) return <p role="alert">{String(query.error)}</p>;
  const canEdit = editable && !busy && !draft.pending && !query.isPlaceholderData, canRun = !!options && !!budget &&
    branch.access.capabilities.includes('run') && !budgetErrors(budget, options.budget.limits.worker).length && !environmentError(environment, options);
  const methods = props.schedulerMethods?.[plan.scheduler_id ?? ''] ?? plan.diagnostics.solver_methods ?? [];
  const visible: [number,number] = range ?? [0,plan.horizon_s];
  function visit(next:[number,number]){
    if(!plan) return;
    const length=Math.min(plan.horizon_s,Math.max(0.01,next[1]-next[0]));
    const a=Math.max(0,Math.min(next[0],plan.horizon_s-length));
    const b=a+length;
    setRange([a,b]);setLeft(String(a));setRight(String(b));setOffset(0);
  }
  return <><p><strong>{plan.status}</strong>　{plan.epoch_utc} ({plan.time_scale})</p>
    <SlotOrigin origin={plan.solver_origin} draft={Object.keys(draft.edits).length>0}/>
    <div className="calendar-options"><details><summary>Источник плана</summary><p>{readableName(plan.source.plan,'Расписание')}</p></details>
    <details><summary>Период отображения</summary><label>Часовой пояс<select value={zone} onChange={e => setZone(e.target.value)}>
      <option>UTC</option><option>Местное время</option></select></label>
      <label>От, с<input type="number" value={left} onChange={e => setLeft(e.target.value)} /></label>
      <label>До, с<input type="number" value={right} onChange={e => setRight(e.target.value)} /></label>
      <button onClick={() => { const a=number(left), b=number(right); if (Number.isFinite(a) && a<b && Number.isFinite(b)) {
        visit([a,b]); } else setError('Проверьте границы периода.'); }}>Показать период</button></details></div>
    {!!plan.diagnostics.last_candidate_violations?.length && <details><summary>Нарушения последнего кандидата ({plan.diagnostics.last_candidate_violation_count})</summary>
      {plan.diagnostics.last_candidate_violations.length!==(plan.diagnostics.last_candidate_violation_count ?? 0) &&
        <p>Показаны первые {plan.diagnostics.last_candidate_violations.length} нарушений.</p>}
      {plan.diagnostics.stop_reason==='physical_check_budget' && <p>Исчерпан бюджет физических проверок{plan.diagnostics.physical_checks!=null && ' · '+plan.diagnostics.physical_checks}.</p>}
      {plan.diagnostics.last_candidate_violations.map((v,i)=><details key={i}><summary>{v.code} · {v.activity_ids?.join(', ')} · {v.message}</summary>
        {v.observed!=null && <CandidateObservation value={v.observed}/>}</details>)}
    </details>}
    <p className="calendar-key"><span className="goal-window">Окно цели (сверху)</span>{plan.solver_origin.compiled && <span className="gds-starts">Старты GDS (снизу){plan.diagnostics.planning_quantum_s!=null && ', шаг '+plan.diagnostics.planning_quantum_s+' с'}</span>}
      {[...new Set([...plan.actions.flatMap(a=>a.activities?.map(part=>part.mode) ?? [a.kind]), ...(plan.drive_intervals ?? []).map(p=>p.mode)])].map(mode=>
        <span className="action-kind" key={mode} style={{'--action-color':activityStyle(mode).color} as import('react').CSSProperties}>{activityStyle(mode).label}</span>)}
      {!!Object.keys(draft.edits).length && <span className="draft">Черновик</span>}</p>
    <div className="calendar-controls" role="group" aria-label="Масштаб расписания">
      <span id="calendar-gestures">Сдвиг — перетащить, масштаб — колесо, выделение — Shift и мышь.</span>
    </div>
    {query.isPlaceholderData && <small role="status">Загрузка действий выбранного интервала…</small>}
    {activity && <p className="selected-activity" role="status" aria-label="Выбранная операция">
      <strong>{plan.resource_labels?.[activity.actor] ?? activity.actor} · {activityStyle(activity.mode).label}</strong>
      {' · '+activity.target+' · '+activity.start_s.toLocaleString('ru-RU',{maximumFractionDigits:2})+'–'+(activity.start_s+activity.duration_s).toLocaleString('ru-RU',{maximumFractionDigits:2})+' с · '+(basisLabels[activity.basis] ?? activity.basis)}</p>}
    <CalendarFigure address={address} step={step} variant={variant} preferences={storage} station={station} onStation={setStation} onScan={(key,t)=>{
        select(key);setCursor(t);if(!plan.actions.some(a=>a.id===key))visit([t,t+(visible[1]-visible[0])]);
      }} networkAvailable={plan.solver_origin.network_available} selectedGoal={action?.goal ?? ''}
      actions={plan.actions} driveIntervals={plan.drive_intervals ?? []} resourceLabels={plan.resource_labels ?? {}} density={plan.density} domains={plan.domain_bands} quantum={plan.diagnostics.planning_quantum_s ?? 0}
      edits={draft.edits} clockUtc={plan.clock_ticks_utc} ticks={plan.time_axis} clockTicks={plan.clock_ticks_s}
      range={visible} horizon={plan.horizon_s} zone={zone} editable={canEdit} selected={id} cursor={cursor}
      onWindow={visit} onActivity={part=>{
        if(part.derived){select(part.parent);setCursor(part.start_s);setDetailsOpen(false);}
        else pickAction(part.parent);
        setActivity(part);
      }} onEdit={edit} onPickTime={pickTime}/>
    {(offset>0 || plan.next_offset !== null) && <p>Действия {offset+1}–{offset+plan.actions.length} из {plan.matched}. Выделите участок для подробностей. <button disabled={!offset} onClick={() => setOffset(Math.max(0,offset-100))}>Предыдущие действия</button>
      <button disabled={plan.next_offset === null} onClick={() => setOffset(plan.next_offset ?? offset)}>Следующие действия</button></p>}
    {plan.violation_count>0 && <section aria-label="Нарушения расписания"><h3>Нарушения ({plan.violation_count})</h3>
      {plan.violations.map((v,i)=><p key={i}><strong>{v.code}</strong> {v.activity_ids.join(', ')} — {v.message}</p>)}</section>}
    <details open={detailsOpen} onToggle={e=>{if(e.target===e.currentTarget)setDetailsOpen(e.currentTarget.open);}}><summary>{editable?'Правка и проверка':'Сведения о скане'}</summary>
    {action?.activities && <ul aria-label="Операции участников">{action.activities.map(part=>
      <li key={part.actor}><strong>{plan.resource_labels?.[part.actor] ?? part.actor}</strong> · {activityStyle(part.mode).label} · {basisLabels[draft.edits[action.id]?'draft':part.basis]}</li>)}</ul>}
    {action && <div className="calendar-controls"><label>Действие<select value={id} onChange={e => pickAction(e.target.value)}>
      {plan.actions.map(a => <option key={a.id} value={a.id}>{readableName(a.id,'Действие')}</option>)}</select></label><span>{action.target ?? action.goal}</span>
      <label>Начало, с<input type="number" step="any" value={start} onChange={e => setStart(e.target.value)} /></label>
      <label>Длительность, с<input type="number" step="any" value={duration} onChange={e => setDuration(e.target.value)} /></label>
      <button disabled={!canEdit || action.locked} onClick={() => edit(id, { start_s:number(start), duration_s:number(duration) })}>{action.locked ? 'Закреплено' : 'Применить к черновику'}</button>
      {!action.locked && interval && <label><input type="checkbox" disabled={!canEdit} checked={!!draft.edits[id]?.locked} onChange={e=>{
        if(e.target.checked) edit(id,{start_s:interval.start_s,duration_s:interval.duration_s,locked:true});
        else { const {locked: _, ...timing}=draft.edits[id]; const edits={...draft.edits};
          if(timing.start_s===action.start_s && timing.duration_s===action.duration_s) delete edits[id]; else edits[id]=timing;
          retain({...draft,edits}); }
      }} />Закрепить в новой версии</label>}</div>}
    {Object.keys(draft.edits).length>0 && <p>Изменено действий: {Object.keys(draft.edits).length}. Требуется новый расчёт L2 и зависимых результатов L3–L5.
      <button disabled={!canEdit} onClick={() => retain({...draft, edits:{}})}>Сбросить правки</button></p>}
    {!!plan.recalculate?.length && <details><summary>Требуют пересчёта — {plan.recalculate.length}</summary>
      <ul>{plan.recalculate.map(row=><li key={row.job+row.step}>{row.step} — {row.operation} — {row.name ?? 'значение шага'}</li>)}</ul></details>}
    {Object.keys(plan.diagnostics).length>0 && <details><summary>Диагностика L2</summary>
      {plan.diagnostics.engine && <p>Планировщик — {plan.diagnostics.engine.name} {plan.diagnostics.engine.plugin_version}</p>}
      {plan.diagnostics.search_window_s && <p>Область поиска, с — {plan.diagnostics.search_window_s.join(' … ')}</p>}
      {plan.diagnostics.gds_grid_cells !== undefined && <p>Ячеек GDS — {plan.diagnostics.gds_grid_cells}</p>}
      {plan.diagnostics.solver_calls && <p>Выполненные алгоритмы — {plan.diagnostics.solver_calls.map(key=>methodNames[key] ?? key).join(' → ')}</p>}
      {plan.diagnostics.stop_reason && <p>{plan.diagnostics.stop_reason}</p>}
      {plan.diagnostics.gds_counters && <details><summary>Счётчики GDS</summary><pre>{shownJson(plan.diagnostics.gds_counters)}</pre></details>}
      {plan.entry_states.filter(row=>row.action_id===id).map((row,i)=><details key={i}><summary>Входное состояние — {row.station_id ?? row.action_id}</summary>
        <pre>{shownJson(row.entry_state)}</pre></details>)}</details>}
    {plan.repair_receipt != null && <details><summary>Квитанция ремонта</summary><pre>{'Результат связан с проверенной исходной версией.'}</pre></details>}
    {plan.program_source && <p>Исходная программа — {plan.program_source}. При правке времени будут пересобраны цели наблюдений и передач.</p>}
    {editable && <><div className="calendar-controls"><label>Имя версии плана<input value={draft.name} disabled={!canEdit}
      onChange={e => retain({...draft,name:e.target.value})} /></label>
      <button disabled={!canEdit || !draft.name.trim()} onClick={() => void submit('save')}>Сохранить версию</button>
      <button disabled={!canEdit || !canRun || !draft.name.trim()} onClick={() => void submit('check')}>{plan.program_source && Object.keys(draft.edits).length ? 'Пересобрать и проверить программу' : 'Проверить в очереди'}</button></div>
      <details><summary>Ремонт расписания</summary><div className="calendar-controls">
        {methods.length>0 && <label>Алгоритм ремонта<select value={method} onChange={e=>setMethod(e.target.value)}>
          <option value="">Автоматически</option>{methods.map(key=><option value={key} key={key}>{methodNames[key] ?? key}</option>)}</select></label>}
        <label>Область ремонта<select value={scope} onChange={e => setScope(e.target.value)}><option value="local">Окно выбранной цели</option>
          <option value="suffix">Окно и суффикс</option><option value="global">Весь план</option></select></label>
        {scope !== 'global' && <label>Начало ремонта, с<input type="number" value={repairStart} onChange={e => setRepairStart(e.target.value)} /></label>}
        {scope === 'local' && <label>Конец ремонта, с<input type="number" value={repairEnd} onChange={e => setRepairEnd(e.target.value)} /></label>}
        <button disabled={!canEdit || !canRun || !draft.name.trim() || !!plan.program_source && Object.keys(draft.edits).length > 0} onClick={() => void submit('repair')}>Ремонт в очереди</button></div></details>
      {draft.base !== branch.revision && !draft.pending && <button onClick={() => retain({...draft,base:branch.revision})}>Использовать текущую ревизию ветви</button>}
      {draft.pending && <button disabled={busy} onClick={() => void submit(draft.pending!.mode)}>Повторить неподтверждённое действие</button>}</>}
    </details>{error && <p role="alert">{error}</p>}{message && <p role="status">{message}</p>}</>;
}

export default function Calendar(props: Props) {
  const { project, branch, user } = props, root = projectUrl(project);
  const dialog = useRef<HTMLDialogElement>(null);
  const storage = JSON.stringify(['aps-calendar-source', user, project, branch.branch_id]);
  const [job, setJob] = useState(() => sessionStorage.getItem(storage) ?? ''), [other, setOther] = useState('');
  type Choice = { step: string | null; name: string; variant?: string; available?: boolean; objectives?: Record<string, number>; units?: Record<string,string> };
  const choiceKey = (row: Choice) => row.variant === undefined ? row.step ?? '' : JSON.stringify([row.step,row.variant]);
  const [selection, setSelection] = useState<string | null>(() => sessionStorage.getItem(storage + ':output'));
  function openJob(id: string) { setOther(''); setJob(id); setSelection(null); sessionStorage.removeItem(storage + ':output'); sessionStorage.setItem(storage,id); }
  useEffect(() => { const element=dialog.current; element?.showModal(); return () => element?.close(); }, []);
  const jobs = useInfiniteQuery({ queryKey: ['calendar-runs', project, branch.branch_id], initialPageParam:0,
    queryFn: ({pageParam}) => request<{runs:{id:string;operation:string;object_name:string;status:string;created_at?:string}[]}>(branchUrl(project, branch.branch_id) + '/runs?limit=20&offset=' + pageParam),
    getNextPageParam:(page,_,offset) => page.runs.length===20 ? offset+20 : undefined, refetchInterval:4000 });
  const state = useQuery({ queryKey:['calendar-job',project,job], enabled:!!job, queryFn:()=>request<Job>(root+'/jobs/'+job),
    refetchInterval:q=>['COMPLETE','FAILED','CANCELLED','INTERRUPTED'].includes(q.state.data?.status ?? '') ? false : 1200 });
  const outputs = useInfiniteQuery({ queryKey:['calendar-outputs',project,job], enabled:state.data?.status==='COMPLETE',
    initialPageParam: 0, queryFn:({pageParam})=>request<{outputs:Choice[]; benchmark_steps?:(string|null)[]; next_offset:number | null}>(root+'/jobs/'+job+'/calendar/outputs?offset='+pageParam),
    getNextPageParam:page=>page.next_offset ?? undefined });
  const choices=outputs.data?.pages.flatMap(page=>page.outputs) ?? [];
  const chosen=choices.find(row=>choiceKey(row)===selection) ?? choices.find(row=>row.variant===undefined);
  const runs=jobs.data?.pages.flatMap(page=>page.runs) ?? [];
  return <dialog className="calendar-dialog" ref={dialog} aria-labelledby="calendar-title" onCancel={props.onClose}>
    <header><h2 id="calendar-title">Календарь расписания</h2><button onClick={props.onClose}>Закрыть календарь</button></header>
    <div className="calendar-controls"><label>Задание ветви<select value={job} onChange={e=>openJob(e.target.value)}>
      <option value="">Выберите задание</option>{job && !runs.some(r=>r.id===job) && <option value={job}>Открытое задание</option>}
      {runs.map(r=><option key={r.id} value={r.id}>{readableName(r.object_name)} ({when(r.created_at)})</option>)}</select></label>
      {jobs.hasNextPage && <button onClick={()=>void jobs.fetchNextPage()}>Ещё задания</button>}
      {(choices.length>1 || choices.some(row=>row.variant!==undefined)) && <label>Выход расписания<select aria-label="Выход расписания"
        value={chosen ? choiceKey(chosen) : ''} onChange={e=>{ setSelection(e.target.value); sessionStorage.setItem(storage+':output',e.target.value); }}>
        {!chosen && <option value="">Выберите вариант L1</option>}
        {choices.map(row=><option key={choiceKey(row)} value={choiceKey(row)} disabled={row.available===false}>
          {row.variant ? 'Вариант '+(choices.indexOf(row)+1) + (row.available===false ? ' (план недоступен)' : '') : row.step==='check'?'После проверки':row.step==='schedule'?'После планирования':row.step==='repair'?'После ремонта':readableName(row.step ?? row.name,'Расписание')}</option>)}</select></label>}
      {outputs.hasNextPage && <button onClick={()=>void outputs.fetchNextPage()}>Ещё варианты</button>}</div>
    {chosen?.objectives && <p>Исходный вариант L1 — {Object.entries(chosen.objectives).map(([k,v])=>k+' '+v+' '+(chosen.units?.[k] ?? '')).join(', ')}</p>}
    <details><summary>Задание из другой ветви</summary><label>ID задания<input value={other} onChange={e=>setOther(e.target.value)} /></label>
      <button disabled={!/^[a-f0-9]{32}$/.test(other)} onClick={e=>{ openJob(other); e.currentTarget.closest('details')?.removeAttribute('open'); }}>Открыть задание</button></details>
    {job && state.data && state.data.status!=='COMPLETE' && <p role="status">{state.data.status}</p>}
    {state.data?.error != null && <pre role="alert">{JSON.stringify(state.data.error,null,2)}</pre>}
    {(jobs.error || state.error || outputs.error) && <p role="alert">{String(jobs.error ?? state.error ?? outputs.error)}</p>}
    {outputs.data && !choices.length && <p>В этом результате нет отдельного расписания.</p>}
    {chosen && <Editor key={job+':'+choiceKey(chosen)} props={props} job={job} step={chosen.step} variant={chosen.variant} onJob={openJob} />}
    {outputs.data?.pages[0]?.benchmark_steps?.map(step=><BenchmarkResult key={job+':'+step} jobUrl={root+'/jobs/'+job} step={step}/>)}
  </dialog>;
}
