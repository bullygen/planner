import X from 'lucide-react/icons/x';
import {MenuButton} from '../menu-button.tsx';
import CalendarPlus from 'lucide-react/icons/calendar-plus';
import CalendarRange from 'lucide-react/icons/calendar-range';
import Check from 'lucide-react/icons/check';
import Download from 'lucide-react/icons/download';
import FileChartColumn from 'lucide-react/icons/file-chart-column';
import ListChecks from 'lucide-react/icons/list-checks';
import ListPlus from 'lucide-react/icons/list-plus';
import Lock from 'lucide-react/icons/lock';
import RefreshCw from 'lucide-react/icons/refresh-cw';
import Save from 'lucide-react/icons/save';
import Undo from 'lucide-react/icons/undo';
import Upload from 'lucide-react/icons/upload';
import Wrench from 'lucide-react/icons/wrench';
import { requestId } from '../request-id.ts';
import { Activity, useContext, useEffect, useMemo, useRef, useState } from 'react';
import {Display} from '../knowledge/display.ts';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiError, branchUrl, projectUrl, request, useBranchRuns } from '../api.ts';
import type { Branch, Job } from '../api.ts';
import { budgetErrors, environmentError } from '../workflow/submission.ts';
import type { Budget, EnvironmentChoice, RunOptions } from '../workflow/submission.ts';
import type { RJSFSchema } from '@rjsf/utils';
import { solverField } from '../../generated/validators.ts';
import { diagnosticText, distinctTitles, downloadText, inputFilename, planStatus, runTitle, schedulerTitle, searchStop, stepLabel, readableName, when, shownJson, solverTitles } from '../presentation.ts';
import CalendarFigure from './calendar-figure.tsx';
import {SpatialPanels} from './calendar-spatial.tsx';
import type { AxisTicks, CalendarAction, DensityBin, PickedActivity } from './calendar-figure.tsx';
import { changesOf, editsOf, followCalendar, insertions, latestCalendar, nextSlotId, repairScopes, scheduleUpload, selectedAction, type Patch, type Slot } from './calendar-draft.ts';
import SlotForm, { BlockMembers } from './calendar-slots.tsx';
import {activityStyle,actionTitles,basisLabels,type DriveInterval} from './calendar-lanes.ts';
import {SlotOrigin,StartComparison,PlanDifference} from './calendar-solver.tsx';
import type {SolverOrigin} from './calendar-solver.tsx';
import ObservationReport from '../world/catalogue/observation-report.tsx';
import BenchmarkResult from '../workflow/benchmark-result.tsx';

type Plan = { resource_labels?:Record<string,string>; drive_intervals?:DriveInterval[]; solver_origin:SolverOrigin; time_axis:AxisTicks; clock_ticks_s:number[]; clock_ticks_utc:string[]; source: { plan: string; revision: string; plan_fingerprint: string }; epoch_utc: string;
  time_scale: string; scheduler_id?:string; program_source?: string; local_window:boolean; global_repair:boolean; horizon_s: number; quantum_s:number; density:DensityBin[]; matched:number; status: string; actions: CalendarAction[]; next_offset: number | null;
  diagnostics: {engine?:{name:string};gds_grid_cells?:number;planning_quantum_s?:number;search_window_s?:number[];
    stop_reason?:string;solver_methods?:string[];solver_calls?:string[];gds_counters?:Record<string,unknown>;
    physical_checks?:number;last_candidate_violation_count?:number;
    last_candidate_violations?:{code:string;message:string;activity_ids?:string[];observed?:unknown}[]}; recalculate?:{step:string;operation:string;name:string;job:string}[]; entry_states:{action_id:string;station_id?:string;time_s?:number;entry_state:unknown}[];
  violations: { code: string; message: string; activity_ids: string[] }[]; violation_count: number; repair_receipt?: unknown };
type Props = { progress?:boolean; project: string; branch: Branch; user: string; spatial:boolean; editable: boolean; budget: Budget | null;
  openResult: (job:string)=>void;
  environment: EnvironmentChoice; solverField?: RJSFSchema | boolean; schedulers?: Record<string,{solver_methods?:string[];local_window?:boolean;global_repair?:boolean}>; options?: RunOptions; onRevision: () => void };
type Mode = 'save' | 'check' | 'repair' | 'evaluate';
type Intent = { key: string; mode: Mode; body: { base_revision: string; job: string; step: string | null; variant?: string; name: string;
  movable?: string[]; changes?: ReturnType<typeof changesOf>; content?: string }; attributes: Record<string, unknown>; environment: EnvironmentChoice };
type Draft = { movable?:string[]; previous?:{id:string; patch?:Patch; movable?:string[]}; edits: Record<string, Patch>; name: string; base: string; pending?: Intent };
const planName=()=> 'План ' + new Date().toLocaleString('ru-RU').replaceAll(':','-');
const stageLabels: Record<string,string> = {schedule:'После планирования', check:'После проверки', repair:'После перепланирования'};
const repairLabels: Record<string,string> = {local:'Только выбранное действие',window:'Незакреплённые действия в окне',suffix:'От выбранного времени до конца',global:'Весь план'};
const number = (value: string) => value.trim() === '' ? NaN : Number(value);

function CandidateObservation({value}:{value:unknown}) {
  if (!value || typeof value!=='object' || !('products' in value) || !Array.isArray(value.products) ||
      !('deadline_s' in value) || typeof value.deadline_s!=='number' ||
      !value.products.every(p=>p && typeof p.observation_id==='string' && typeof p.band==='string' && typeof p.status==='string'))
    return <pre>{shownJson(value)}</pre>;
  const deadline=value.deadline_s;
  return <>
    <p>Срок доставки {deadline} с{'receiver_id' in value && typeof value.receiver_id==='string' && ', получатель '+value.receiver_id}
      {'sent_bytes' in value && typeof value.sent_bytes==='number' && ', передано '+value.sent_bytes+' байт'}</p>
    <ul>{value.products.map((product,i)=><li key={i}>{product.observation_id}, {product.band}, {product.status}
      {typeof product.received_at_s==='number' && ', поступление '+(product.time_is_upper_bound?'≤ ':'')+product.received_at_s+' с'}</li>)}</ul>
  </>;
}

function Editor({ props, job, step, variant, onJob, onEditing }: { onEditing:(value:boolean)=>void; props: Props; job: string; step: string | null; variant?: string; onJob: (id: string) => void }) {
  const { project, branch, user, editable, budget, environment, options } = props;
  const root = branchUrl(project, branch.branch_id), address = projectUrl(project) + '/jobs/' + job + '/calendar';
  const storage = JSON.stringify(['aps-calendar', user, project, branch.branch_id, job, step, variant]);
  const [draft, setDraft] = useState<Draft>(() => {
    try { const raw = sessionStorage.getItem(storage); if (raw) return JSON.parse(raw); } catch { /* no saved draft */ }
    return { name: planName(), edits: {}, base: branch.revision };
  });
  const [detailsOpen,setDetailsOpen]=useState(false);
  const [selected, select] = useState(''), [zone, setZone] = useState('UTC');
  const [station,setStation]=useState('');
  const [track,setTrack]=useState('');
  const [activity,setActivity]=useState<PickedActivity|null>(null);
  const [cursor,setCursor]=useState<number|null>(null);
  const [range, setRange] = useState<[number, number] | null>(null), [offset, setOffset] = useState(0);
  const [left, setLeft] = useState(''), [right, setRight] = useState('');
  const [method, setMethod] = useState('');
  const [requestedScope, setScope] = useState('local'), [repairStart, setRepairStart] = useState(''), [repairEnd, setRepairEnd] = useState('');
  const [error, setError] = useState(''), [message, setMessage] = useState(''), [busy, setBusy] = useState(false);
  const chooser = useRef<HTMLInputElement>(null);
  const [upload, setUpload] = useState<File|null>(null);
  const [inserting, setInserting] = useState(false);
  const [slotStart, setSlotStart] = useState<string|null>(null);
  const inserted = Object.values(draft.edits).filter(edit => edit.insert);
  const hasInsertions = inserted.length>0;
  const slots = useQuery({ queryKey:['calendar-slots',address,branch.branch_id,branch.revision,step,variant],
    enabled:inserting || hasInsertions, retry:false, staleTime:Infinity, placeholderData:previous=>previous, queryFn:()=>{
      const params = new URLSearchParams({branch:branch.branch_id});
      if(step!==null)params.set('step',step);
      if(variant!==undefined)params.set('variant',variant);
      return request<{slots:Slot[];used_ids:string[]}>(address+'/slots?'+params);
    } });
  const query = useQuery({ queryKey: ['calendar', project, job, step, variant, range, offset], queryFn: () => {
    const params = new URLSearchParams({ offset: String(offset) });
    if (step !== null) params.set('step', step);
    if (variant !== undefined) params.set('variant', variant);
    if (range) { params.set('start_s', String(range[0])); params.set('end_s', String(range[1])); }
    return request<Plan>(address + '?' + params);
  }, placeholderData: previous => previous, staleTime: Infinity });
  function retain(next: Draft) { sessionStorage.setItem(storage, JSON.stringify(next)); setDraft(next); }
  const plan = query.data;
  const actions = useMemo(() => [...(plan?.actions ?? []), ...insertions(draft.edits, slots.data?.slots ?? [])],
    [plan,draft.edits,slots.data]);
  const action = selectedAction(actions,selected);
  const scheduler = props.schedulers?.[plan?.scheduler_id ?? ''];
  const scopes = plan ? repairScopes({program_source:plan.program_source,
    global_repair:scheduler?.global_repair ?? plan.global_repair,
    local_window:scheduler ? scheduler.local_window === true : plan.local_window}, action?.block_id) : [];
  const scope = scopes.includes(requestedScope) ? requestedScope : scopes[0];
  const id = action?.id ?? '', interval = draft.edits[id] ?? action;
  function pickTime(t:number){
    setCursor(t);
    const matches=actions.filter(a=>{
      const v=draft.edits[a.id] ?? a;
      return v.start_s<=t && t<v.start_s+v.duration_s;
    });
    if(matches.length===1)select(matches[0].id);
  }
  function pickAction(key:string){
    setActivity(null);select(key);setDetailsOpen(true);
    const placement=draft.edits[key] ?? actions.find(a=>a.id===key);
    if(placement) setCursor(placement.start_s);
  }
  const [start, setStart] = useState(''), [duration, setDuration] = useState('');
  useEffect(() => {
    setStart(String(interval?.start_s ?? '')); setDuration(String(interval?.duration_s ?? ''));
  }, [id, interval?.start_s, interval?.duration_s]);
  const [windowStart=0, windowEnd=plan?.horizon_s] =
    action?.windows.find(w => w[0] <= action.start_s && action.start_s < w[1]) ?? action?.windows[0] ?? [];
  useEffect(() => {
    setRepairStart(String(windowStart)); setRepairEnd(String(windowEnd ?? ''));
  }, [id, windowStart, windowEnd]);
  function edit(key: string, patch: Patch) {
    setActivity(null);
    if (!editable || busy || draft.pending) return;
    if (!Number.isFinite(patch.start_s) || !Number.isFinite(patch.duration_s) || patch.duration_s <= 0) {
      setError(diagnosticText('2150_UI_SCHEDULE_SLOT_INVALID: Укажите конечное начало и положительную длительность.')); return;
    }
    try {
      retain({ ...draft, previous:{id:key,patch:draft.edits[key],movable:draft.movable}, movable:draft.movable?.filter(k=>k!==key),
        edits:{...draft.edits,[key]:{...draft.edits[key],...patch}} });
      setInserting(false);
      pickAction(key);setCursor(patch.start_s);setError('');setMessage('Черновик сохранён в этой вкладке.');
    }
    catch (reason) { setError(String(reason)); }
  }
  function undo(){
    if(!draft.previous)return;
    const {id:key,patch}=draft.previous, edits={...draft.edits};
    if(patch)edits[key]=patch; else delete edits[key];
    retain({...draft,edits,movable:draft.previous.movable,previous:undefined});
    const inserted = !patch && draft.edits[key]?.insert;
    select(inserted?'':key);setActivity(null);setCursor(patch?.start_s ?? plan?.actions.find(a=>a.id===key)?.start_s ?? null);
    setMessage(inserted?'Вставка отменена.':'Перенос отменён.');setError('');
  }
  async function download() {
    setBusy(true);setError('');setMessage('');
    try {
      const {content} = await request<{content:string}>(address+'/file', {
        branch:branch.branch_id,step,variant,readable:true,changes:changesOf(draft.edits),movable:draft.movable ?? []});
      downloadText('Расписание.json',content,'application/json');
    } catch (reason) {setError(String(reason));} finally {setBusy(false);}
  }
  async function submit(mode: Mode, file?: File) {
    if (!plan || busy) return;
    setBusy(true); setError(''); setMessage('');
    try {
      let pending = draft.pending;
      if (!pending) {
        const attributes: Record<string, unknown> = { compute_budget: budget };
        if (mode === 'repair' && method) attributes.solver_method = method;
        if (mode === 'repair' && scope !== 'global') {
          const a = number(repairStart), b = scope === 'suffix' ? plan.horizon_s : number(repairEnd);
          if (!Number.isFinite(a) || !Number.isFinite(b) || a >= b) throw Error(diagnosticText('2154_UI_SEARCH_INTERVAL_INVALID: Укажите начало и конец окна поиска в секундах.'));
          attributes.window_s = [a,b];
          if (scope === 'local' && action) attributes.goal_ids = [action.goal];
        }
        pending = { key: requestId(), mode, environment, attributes, body: { base_revision: draft.base,
          job, step, ...(variant !== undefined ? { variant } : {}), name: draft.name,
          ...(file ? {content:await scheduleUpload(file)}
            : {changes:changesOf(draft.edits), ...(plan.program_source && Object.keys(draft.edits).length ? {movable:draft.movable ?? []} : {})}) } };
        retain({ ...draft, pending });
      }
      const version = await request<{ revision: string; kind: 'program' | 'schedule';
        changes:ReturnType<typeof changesOf>; movable?:string[] }>(root + '/calendar', pending.body, pending.key);
      if (pending.mode !== 'save') {
        const accepted = await request<{ job_id: string }>(root + '/jobs', { revision: version.revision, operation: version.kind === 'program' ? 'run_task' : pending.mode,
          object_name: pending.body.name, attributes: version.kind === 'program'
            ? { ...pending.attributes, task: 'evaluate_experiment_system', repair_limit: 0 } : pending.attributes,
          ...(pending.environment ? { environment: { id: pending.environment.id, revision: pending.environment.revision } } : {}) }, pending.key);
        onJob(accepted.job_id);
      }
      if (pending.body.content !== undefined) {
        const edits = editsOf(version.changes);
        retain({base:version.revision,name:planName()+' (правка)',edits,movable:version.movable ?? []});
        setUpload(null);setActivity(null);setCursor(null);setDetailsOpen(true);
        select(version.changes.find(row=>row.insert)?.action_id ?? version.changes[0]?.action_id ?? '');
      } else retain({ base: version.revision, name: planName(), edits: {} });
      setMessage('План «'+draft.name+'» сохранён.'); props.onRevision();
    } catch (reason) {
      setError(String(reason));
      if (reason instanceof ApiError && reason.status >= 400 && reason.status < 500) {
        // Preserve coordinates. The user can bind them to a newer branch head explicitly.
        retain({ ...draft, pending: undefined }); props.onRevision();
      }
    } finally { setBusy(false); }
  }
  const typed={start_s:number(start),duration_s:action?.members ? action.duration_s : number(duration)};
  const unapplied=editable && !!interval && (typed.start_s!==interval.start_s || typed.duration_s!==interval.duration_s);
  const editing=unapplied || inserting || busy || !!upload || !!draft.pending || Object.keys(draft.edits).length>0;
  useEffect(()=>onEditing(editing),[editing,onEditing]);
  if (query.isPending) return <p>Загрузка интервалов…</p>;
  if (!plan || query.error) return <p role="alert">{String(query.error)}</p>;
  const ready = editable && !busy && !draft.pending && !query.isPlaceholderData;
  const canEdit = ready && !inserting && !upload, canRun = !!options && !!budget &&
    branch.access.capabilities.includes('run') && !budgetErrors(budget, options.budget.limits.worker).length && !environmentError(environment, options);
  const missingSlots=slots.isPlaceholderData || actions.length < plan.actions.length+inserted.length;
  const actionLabels=new Map(actionTitles(actions,draft.edits).map(a=>[a.id,a.title]));
  const actionTitle=(key:string)=>actionLabels.get(key) ?? readableName(key,'Действие');
  const canSave=canEdit && !missingSlots && !unapplied && !!draft.name.trim();
  const programEdit=!!plan.program_source && Object.keys(draft.edits).length>0;
  const undoInsert=draft.previous && !draft.previous.patch && draft.edits[draft.previous.id]?.insert;
  function beginSlot(time?:number) {
    setSlotStart(time===undefined ? null : String(time));setInserting(true);
    setError('');setMessage('');setActivity(null);
    if(time!==undefined)setCursor(time);
  }
  const methods = scheduler?.solver_methods ?? plan.diagnostics.solver_methods ?? [];
  const titles = solverTitles([...methods, ...plan.solver_origin.methods, ...(plan.diagnostics.solver_calls ?? [])], props.solverField ?? solverField);
  const visible: [number,number] = range ?? [0,plan.horizon_s];
  function visit(next:[number,number]){
    if(!plan) return;
    const length=Math.min(plan.horizon_s,Math.max(0.01,next[1]-next[0]));
    const a=Math.max(0,Math.min(next[0],plan.horizon_s-length));
    const b=a+length;
    setRange([a,b]);setLeft(String(a));setRight(String(b));setOffset(0);
  }
  return <>
    {props.spatial && (query.isPlaceholderData ? <p role="status">Загрузка интервала…</p> :
      <SpatialPanels address={address} step={step} variant={variant} range={visible}
        time={cursor ?? action?.start_s ?? visible[0]} station={station} onStation={setStation} track={track} onTrack={setTrack}
        onTime={pickTime} onScan={(key,t)=>{
          select(key);setActivity(null);setCursor(t);
          if(!plan.actions.some(a=>a.id===key) || t<visible[0] || t>=visible[1])visit([t,t+visible[1]-visible[0]]);
        }}/>)}
    <Activity mode={props.spatial?'hidden':'visible'}>
    <div className="calendar-summary">
    <p><strong>{planStatus(plan.status)}</strong>　{plan.epoch_utc} ({plan.time_scale})</p>
    <SlotOrigin origin={plan.solver_origin} titles={titles} draft={Object.keys(draft.edits).length>0}/>
    <div className="calendar-options"><details><summary>Источник плана</summary><p>{readableName(plan.source.plan,'Расписание')}</p></details>
    <details><summary>Период отображения</summary><label>Часовой пояс<select value={zone} onChange={e => setZone(e.target.value)}>
      <option>UTC</option><option>Местное время</option></select></label>
      <label>От, с<input type="number" value={left} onChange={e => setLeft(e.target.value)} /></label>
      <label>До, с<input type="number" value={right} onChange={e => setRight(e.target.value)} /></label>
      <MenuButton icon={CalendarRange} label="Показать период" onClick={() => { const a=number(left), b=number(right); if (Number.isFinite(a) && a<b && Number.isFinite(b)) {
        visit([a,b]); } else setError(diagnosticText('1951_UI_CALENDAR_PERIOD_INVALID: Проверьте границы периода.')); }}/></details></div>
    {!!plan.diagnostics.last_candidate_violations?.length && <details><summary>Почему последний вариант не подошёл ({plan.diagnostics.last_candidate_violation_count})</summary>
      {plan.diagnostics.last_candidate_violations.length!==(plan.diagnostics.last_candidate_violation_count ?? 0) &&
        <p>Показаны первые {plan.diagnostics.last_candidate_violations.length} нарушений.</p>}
      {plan.diagnostics.stop_reason==='physical_check_budget' && <p>{searchStop(plan.diagnostics.stop_reason)}{plan.diagnostics.physical_checks!=null && ', '+plan.diagnostics.physical_checks}.</p>}
      {plan.diagnostics.last_candidate_violations.map((v,i)=><details key={i}><summary>{v.code}, {v.activity_ids?.join(', ')}, {v.message}</summary>
        {v.observed!=null && <CandidateObservation value={v.observed}/>}</details>)}
    </details>}
    <div className="calendar-controls" role="group" aria-label="Действия с расписанием">
      {editable && <MenuButton icon={CalendarPlus} label="Добавить действие" aria-expanded={inserting} disabled={!canEdit || unapplied} onClick={()=>beginSlot()}/>}
      <MenuButton icon={Download} label="Скачать расписание" disabled={busy || !!draft.pending || unapplied || inserting} onClick={download}/>
      {editable && <><MenuButton icon={Upload} label="Загрузить расписание" disabled={!canEdit || unapplied} onClick={()=>chooser.current?.click()}/>
        <input ref={chooser} hidden type="file" accept=".json,application/json" aria-label="Файл расписания"
          onChange={event=>{setUpload(event.target.files?.[0] ?? null);event.target.value='';setError('');setMessage('');}}/></>}
    </div>
    </div>
    {upload && !draft.pending && <section className="slot-form" aria-label="Загрузка расписания">
      <p>{inputFilename(upload.name)}. Будет создан отдельный план.</p>
      {!!Object.keys(draft.edits).length && <p><strong>Правки в этой вкладке будут заменены.</strong> Скачайте черновик, если хотите его сохранить.</p>}
      <div className="calendar-controls">
        <label>Название нового плана<input value={draft.name} disabled={!ready} onChange={e=>retain({...draft,name:e.target.value})}/></label>
        <MenuButton icon={Save} label="Сохранить из файла" disabled={!ready || !draft.name.trim()} onClick={()=>void submit('save',upload)}/>
        <MenuButton icon={X} label="Отменить загрузку" disabled={busy} onClick={()=>setUpload(null)}/>
      </div>
    </section>}
    {inserting && <section className="slot-form" aria-label="Новое действие">
      <MenuButton icon={X} label="Отменить добавление" onClick={()=>setInserting(false)}/>
      {slots.data && ready && <SlotForm quantum={plan.quantum_s} horizon={plan.horizon_s} labels={plan.resource_labels ?? {}}
        start={slotStart} setStart={setSlotStart}
        slots={slots.data.slots.filter(s=>'block_name' in s || s.repeat ||
          !inserted.some(({insert})=>insert && 'goal_id' in insert && insert.goal_id===s.goal_id))}
        add={patch=>edit(nextSlotId(slots.data.used_ids,draft.edits),patch)}/>}
      {slots.isPending && <p role="status">Загрузка целей…</p>}
    </section>}
    {slots.error && (inserting || hasInsertions) && <p role="alert">{String(slots.error)}
      <button onClick={()=>void slots.refetch()}>Повторить загрузку целей</button></p>}
    {slots.isSuccess && missingSlots && <p role="alert">{diagnosticText('1974_UI_DRAFT_SLOT_UNAVAILABLE: Состав доступных заявок изменился. В разделе «Изменения в черновике» удалите недоступное действие и выберите другое.')}</p>}
    <div className="calendar-controls" role="group" aria-label="Масштаб расписания">
      <span id="calendar-gestures">{editable && <>Нажмите на свободное место для вставки или перетащите действие с шагом {plan.quantum_s} с. </>}Масштаб — колесо, выделение — Shift и мышь.</span>
    </div>
    {query.isPlaceholderData && <small role="status">Загрузка действий выбранного интервала…</small>}
    {activity && <p className="selected-activity" role="status" aria-label="Выбранная операция">
      <strong>{readableName(plan.resource_labels?.[activity.actor] ?? activity.actor,'Участник')}, {activityStyle(activity.mode).label}</strong>
      {', '+activity.target+', '+activity.start_s.toLocaleString('ru-RU',{maximumFractionDigits:2})+'–'+(activity.start_s+activity.duration_s).toLocaleString('ru-RU',{maximumFractionDigits:2})+' с, '+(basisLabels[activity.basis] ?? activity.basis)}</p>}
    <CalendarFigure address={address} step={step} variant={variant} preferences={storage} station={station} onStation={setStation}
      networkAvailable={plan.solver_origin.network_available} selectedGoal={action?.goal ?? ''}
      actions={actions} driveIntervals={plan.drive_intervals ?? []} resourceLabels={plan.resource_labels ?? {}} density={plan.density}
      edits={draft.edits} clockUtc={plan.clock_ticks_utc} ticks={plan.time_axis} clockTicks={plan.clock_ticks_s}
      range={visible} quantum={plan.quantum_s} horizon={plan.horizon_s} zone={zone} editable={canEdit} selected={id} cursor={cursor}
      onWindow={visit} onActivity={part=>{
        if(part.derived){select(part.parent);setCursor(part.start_s);setDetailsOpen(false);}
        else pickAction(part.parent);
        setActivity(part);
      }} onEdit={edit} onPickTime={pickTime} onInsert={ready && !unapplied && !upload ? beginSlot : undefined}/>
    {(offset>0 || plan.next_offset !== null) && <p>Действия {offset+1}–{offset+plan.actions.length} из {plan.matched}. Выделите участок для подробностей. <button disabled={!offset} onClick={() => setOffset(Math.max(0,offset-100))}>Предыдущие действия</button>
      <button disabled={plan.next_offset === null} onClick={() => setOffset(plan.next_offset ?? offset)}>Следующие действия</button></p>}
    {plan.violation_count>0 && <section aria-label="Нарушения расписания"><h3>Нарушения ({plan.violation_count})</h3>
      {plan.violations.map((v,i)=><p key={i}><strong>{v.code}</strong> {v.activity_ids.join(', ')} — {v.message}</p>)}</section>}
    <details open={detailsOpen} onToggle={e=>{if(e.target===e.currentTarget)setDetailsOpen(e.currentTarget.open);}}><summary>{editable?'Правка и проверка':'Сведения о скане'}</summary>
    {action?.activities && <details><summary>Операции участников</summary><ul aria-label="Операции участников">{action.activities.map(part=>
      <li key={part.actor}><strong>{readableName(plan.resource_labels?.[part.actor] ?? part.actor,'Участник')}</strong>, {activityStyle(part.mode).label}, {basisLabels[draft.edits[action.id]?'draft':part.basis]}</li>)}</ul></details>}
    {action && <div className="calendar-controls"><label>Действие<select value={id} onChange={e => pickAction(e.target.value)}>
      {actions.map(a => <option key={a.id} value={a.id}>{actionTitle(a.id)}</option>)}</select></label><span>{readableName(action.target_label ?? action.target ?? action.goal,'Цель')}</span>
      <label>Начало, с<input type="number" step={plan.quantum_s} disabled={!canEdit || action.locked} value={start} onChange={e => setStart(e.target.value)} /></label>
      <label>Длительность, с<input type="number" step="any" disabled={!canEdit || action.locked || !!action.block_id} value={duration} onChange={e => setDuration(e.target.value)} /></label>
      <MenuButton icon={action.locked ? Lock : Check} label={action.locked ? 'Закреплено' : 'Применить к черновику'} disabled={!canEdit || action.locked} onClick={() => edit(id,typed)}/>
      {unapplied && interval && <button onClick={()=>{setStart(String(interval.start_s));setDuration(String(interval.duration_s));setCursor(interval.start_s);}}>Вернуть время</button>}
      {draft.previous && <MenuButton icon={Undo} label={undoInsert?'Отменить вставку':'Отменить перенос'} disabled={!canEdit} onClick={undo}/>}
      {!plan.program_source && !action.locked && !action.block_id && interval && <label><input type="checkbox" disabled={!canEdit} checked={!!draft.edits[id]?.locked} onChange={e=>{
        if(e.target.checked) edit(id,{...typed,locked:true});
        else { const {locked: _, ...timing}=draft.edits[id]; const edits={...draft.edits};
          if(!timing.insert && timing.start_s===action.start_s && timing.duration_s===action.duration_s) delete edits[id]; else edits[id]=timing;
          retain({...draft,edits}); }
      }} />Закрепить в изменённом плане</label>}</div>}
    {!inserting && action?.members && <BlockMembers members={action.members} start={typed.start_s} labels={plan.resource_labels ?? {}}/>}
    {action?.locked && action.block_id && <p>Действие закреплено в составе блока.</p>}
    {detailsOpen && canEdit && !missingSlots && action && !action.locked && Number.isFinite(typed.start_s) && Number.isFinite(typed.duration_s) && typed.duration_s>0 &&
      <StartComparison address={address} actionTitle={actionTitle} start={typed.start_s} body={{branch:branch.branch_id,step,variant,action_id:id,
        changes:changesOf({...draft.edits,[id]:{...draft.edits[id],...typed}})}}
        choose={time=>{setStart(String(time));setCursor(time);}} movable={draft.movable ?? []} allow={movable=>retain({...draft,movable})}/>}
    {unapplied && <p>Примените время к черновику или верните прежнее значение.</p>}
    {Object.keys(draft.edits).length>0 && <p>Изменено действий: {Object.keys(draft.edits).length}. Графики, диагностика и оценки L1–L4 относятся к исходному расчёту.
      <MenuButton icon={Undo} label="Сбросить правки" disabled={!canEdit} onClick={() => retain({...draft, edits:{}, previous:undefined, movable:[]})}/></p>}
    {Object.keys(draft.edits).length>0 && <details><summary>Изменения в черновике</summary>
      {Object.entries(draft.edits).map(([key,v])=><p key={key}>{v.insert && 'block_name' in v.insert ? 'Блок «'+readableName(v.insert.block_name,'Сеанс')+'»' : actionTitle(key)}
        {v.insert && !actions.some(a=>a.id===key) && slots.isSuccess && ' (недоступен)'}, начало {v.start_s} с, длительность {v.duration_s} с{v.locked && ', закреплено'}{' '}
        <button disabled={!canEdit} onClick={()=>{
          const edits={...draft.edits};delete edits[key];
          retain({...draft,edits,previous:undefined,movable:Object.keys(edits).length?draft.movable:[]});
        }}>{v.insert?'Удалить действие':'Вернуть исходное время'}</button></p>)}
    </details>}
    {!!plan.recalculate?.length && <details><summary>Требуют пересчёта — {plan.recalculate.length}</summary>
      <ul>{plan.recalculate.map(row=><li key={row.job+row.step}>{stepLabel(row.step)} — {readableName(row.operation,'Обработка')} — {readableName(row.name,'значение шага')}</li>)}</ul></details>}
    {Object.keys(plan.diagnostics).length>0 && <details><summary>Как рассчитано расписание (L2)</summary>
      {plan.diagnostics.engine && <p>Планировщик — {schedulerTitle(plan.diagnostics.engine.name)}</p>}
      {plan.diagnostics.search_window_s && <p>Область поиска, с — {plan.diagnostics.search_window_s.join(' … ')}</p>}
      {plan.diagnostics.gds_grid_cells !== undefined && <p>Ячеек GDS — {plan.diagnostics.gds_grid_cells}</p>}
      {plan.diagnostics.solver_calls && <p>Выполненные алгоритмы — {plan.diagnostics.solver_calls.map(key=>titles.get(key)).join(', ')}</p>}
      {plan.diagnostics.stop_reason && <p>{searchStop(plan.diagnostics.stop_reason)}</p>}
      {plan.diagnostics.gds_counters && <details><summary>Счётчики GDS</summary><pre>{shownJson(plan.diagnostics.gds_counters)}</pre></details>}
      {plan.entry_states.filter(row=>row.action_id===id).map((row,i)=><details key={i}><summary>Входное состояние — {readableName(row.station_id ?? row.action_id,'Участник')}</summary>
        <pre>{shownJson(row.entry_state)}</pre></details>)}</details>}
    {plan.repair_receipt != null && <details><summary>Результат перепланирования</summary><pre>{'Результат относится к проверенному исходному плану.'}</pre></details>}
    {plan.program_source && <p>Исходная программа — {readableName(plan.program_source,'программа опыта')}. Правка задаёт точное время заявки. Остальные заявки сохраняют начало, пока вы не разрешите их перенос.</p>}
    {editable && <><div className="calendar-controls"><label>Название плана<input value={draft.name} disabled={!canEdit}
      onChange={e => retain({...draft,name:e.target.value})} /></label>
      <MenuButton icon={Save} label="Сохранить план" disabled={!canSave} onClick={() => void submit('save')}/>
      <MenuButton icon={ListChecks} label={programEdit ? 'Пересобрать и проверить программу' : 'Проверить в очереди'} disabled={!canSave || !canRun} onClick={() => void submit('check')}/>
      {!programEdit && <MenuButton icon={RefreshCw} label="Проверить и пересчитать" disabled={!canSave || !canRun} onClick={() => void submit('evaluate')}
        title="Проверить выбранные времена, повторить исполнение L3 и доступные измерения L4"/>}</div>
      {!programEdit && plan.program_source && !scopes.length && <p>Для изменения программы выберите заявку, укажите её начало и примените правку к черновику.</p>}
      {!programEdit && !!scopes.length && <details><summary>Подобрать новое время</summary><div className="calendar-controls">
        {methods.length>0 && <label>Метод поиска<select value={method} onChange={e=>setMethod(e.target.value)}>
          <option value="">Автоматически</option>{methods.map(key=><option value={key} key={key}>{titles.get(key)}</option>)}</select></label>}
        <label>Какие действия переносить<select value={scope} onChange={e => setScope(e.target.value)}>
          {scopes.map(key=><option key={key} value={key}>{repairLabels[key]}</option>)}</select></label>
        {scope !== 'global' && <label>Начало окна поиска, с<input type="number" value={repairStart} onChange={e => setRepairStart(e.target.value)} /></label>}
        {(scope === 'local' || scope === 'window') && <label>Конец окна поиска, с<input type="number" value={repairEnd} onChange={e => setRepairEnd(e.target.value)} /></label>}
        {scope==='local' && (action?.locked || draft.edits[id]?.locked) && <p>Выбранное действие закреплено. Для переноса соседей выберите «Незакреплённые действия в окне».</p>}
        <MenuButton icon={Wrench} label="Запустить подбор времени" disabled={!canSave || !canRun || scope==='local' && (!action || action.locked || draft.edits[id]?.locked)} onClick={() => void submit('repair')}/></div></details>}
      {draft.base !== branch.revision && !draft.pending && <button onClick={() => retain({...draft,base:branch.revision})}>Использовать текущие данные ветви</button>}
      {draft.pending && <button disabled={busy} onClick={() => void submit(draft.pending!.mode)}>Повторить неподтверждённое действие</button>}</>}
    </details>{error && <p role="alert">{error}</p>}{message && <p role="status">{message}</p>}
    </Activity></>;
}

export default function Calendar(props: Props) {
  const { project, branch, user } = props, root = projectUrl(project);
  const storage = JSON.stringify(['aps-calendar-source', user, project, branch.branch_id]);
  const cache=useQueryClient();
  const link=useContext(Display);
  const [target,setTarget]=useState(!props.progress&&link?.view==='gantt'?link:undefined);
  const [job,setJob]=useState(()=>target?.run_id??(props.progress ? sessionStorage.getItem(storage)??'' : ''));
  const [mode,setMode]=useState<'manual'|'auto'>(target?'manual':'auto');
  const [editing,setEditing]=useState(false);
  const [lookup,setLookup]=useState(true);
  // Activity reconnects effects when returning to the board. Map and calendar share one Activity.
  useEffect(()=>{setLookup(true);},[storage]);
  const [allBranches, setAllBranches] = useState(false);
  type Choice = { step: string | null; operation?:string; name: string; variant?: string; available?: boolean; objectives?: Record<string, number>; units?: Record<string,string> };
  const choiceKey = (row: Choice) => row.variant === undefined ? row.step ?? '' : JSON.stringify([row.step,row.variant]);
  const [selection, setSelection] = useState<string | null>(() => target?null:sessionStorage.getItem(storage + ':output'));
  function openJob(id:string, automatic=false) {
    setTarget(undefined);
    setJob(id);
    setMode(automatic ? 'auto' : 'manual');
    setLookup(false);
    if (!automatic || sessionStorage.getItem(storage)!==id) {
      setSelection(null);
      sessionStorage.removeItem(storage+':output');
    }
    sessionStorage.setItem(storage,id);
  }
  const jobs = useBranchRuns(branch, allBranches);
  type Outputs={outputs:Choice[]; benchmark_steps?:(string|null)[]; next_offset:number|null};
  const readOutputs = (id:string,offset:number) => cache.fetchQuery({
    queryKey:['calendar-output-page',project,id,offset], staleTime:60000, retry:false,
    queryFn:()=>request<Outputs>(root+'/jobs/'+id+'/calendar/outputs?offset='+offset)
  });
  const history=jobs.data?.pages.flatMap(page=>page.runs) ?? [];
  const automatic=lookup && !(props.progress && job) && followCalendar(mode,editing) && !allBranches && jobs.isFetchedAfterMount && !jobs.error;
  const latest=useQuery({
    queryKey:['latest-calendar',project,branch.branch_id,history.filter(row=>row.status==='COMPLETE').map(row=>row.id)],
    enabled:automatic,
    queryFn:({signal})=>latestCalendar(history,readOutputs,signal)
  });
  useEffect(()=>{
    // Select only on entry. Polling must never replace a manual choice or an open draft.
    if (!automatic || latest.isFetching || jobs.isFetching || latest.error) return;
    if (latest.data) openJob(latest.data,true);
    else if (latest.data===null && jobs.hasNextPage) void jobs.fetchNextPage();
  },[automatic,latest.data,latest.isFetching,latest.error,jobs.isFetching,jobs.hasNextPage,storage]);
  const state = useQuery({ queryKey:['calendar-job',project,job], enabled:!!job, queryFn:()=>request<Job>(root+'/jobs/'+job),
    refetchInterval:q=>['COMPLETE','FAILED','CANCELLED','INTERRUPTED','DELETED'].includes(q.state.data?.status ?? '') ? false : 1200 });
  useEffect(()=>{
    if (state.data?.status !== 'DELETED'||target) return;
    sessionStorage.removeItem(storage);sessionStorage.removeItem(storage+':output');
    setSelection(null);setJob('');setEditing(false);setLookup(true);setMode('auto');
  },[state.data?.status,storage]);
  const outputs = useInfiniteQuery({ queryKey:['calendar-outputs',project,job], enabled:state.data?.status==='COMPLETE',
    initialPageParam: 0, queryFn:({pageParam})=>readOutputs(job,pageParam),
    getNextPageParam:page=>page.next_offset ?? undefined });
  const choices=outputs.data?.pages.flatMap(page=>page.outputs) ?? [];
  const exact=target&&(target.step!==undefined||target.variant!==undefined);
  const chosen=exact ? choices.find(row=>row.available!==false&&(target.step===undefined||row.step===target.step)
    &&(target.variant===undefined||row.variant===target.variant)):choices.find(row=>row.available!==false && choiceKey(row)===selection)
    ?? choices.find(row=>row.variant===undefined && row.available!==false)
    ?? choices.find(row=>row.available!==false);
  useEffect(()=>{
    if(!chosen && outputs.hasNextPage && !outputs.isFetching && !outputs.error) void outputs.fetchNextPage();
  },[chosen,outputs.hasNextPage,outputs.isFetching,outputs.error]);
  const runs=distinctTitles(history.map(run=>({
    id:run.id, title:runTitle(run)+' ('+when(run.created_at)+')'+(allBranches?', '+readableName(run.branch_id,'ветвь'):''),
  })), 'Задание');
  const [comparison,setComparison]=useState(false);
  const [second,setSecond]=useState<string|null>(null);
  const [secondKey,setSecondKey]=useState<string|null>(null);
  const complete=new Set(history.filter(row=>row.status==='COMPLETE').map(row=>row.id));
  const alternatives=runs.filter(run=>complete.has(run.id));
  const otherJob=second && complete.has(second) ? second
    : choices.filter(row=>row.available!==false).length>1 ? job : alternatives.find(run=>run.id!==job)?.id ?? job;
  const other=useInfiniteQuery({queryKey:['calendar-outputs',project,otherJob],
    enabled:!!otherJob && comparison && !props.spatial && !!chosen && otherJob!==job,
    initialPageParam:0,queryFn:({pageParam})=>readOutputs(otherJob,pageParam),
    getNextPageParam:page=>page.next_offset ?? undefined});
  const publications=otherJob===job?outputs:other;
  const otherChoices=publications.data?.pages.flatMap(page=>page.outputs) ?? [];
  const usable=otherChoices.filter(row=>row.available!==false && !(chosen && otherJob===job && choiceKey(row)===choiceKey(chosen)));
  const comparisonPlan=usable.find(row=>choiceKey(row)===secondKey) ?? usable[0];
  const compareParams=new URLSearchParams({other_job:otherJob});
  if(chosen?.step!=null) compareParams.set('step',chosen.step);
  if(chosen?.variant!=null) compareParams.set('variant',chosen.variant);
  if(comparisonPlan?.step!=null) compareParams.set('other_step',comparisonPlan.step);
  if(comparisonPlan?.variant!=null) compareParams.set('other_variant',comparisonPlan.variant);
  const compareUrl=root+'/jobs/'+job+'/calendar/compare?'+compareParams;
  const choiceTitle=(row:Choice,list:Choice[])=>row.variant!==undefined
    ? 'Вариант '+(list.indexOf(row)+1)+(row.available===false?' (план недоступен)':'')
    : (stageLabels[row.operation ?? row.step ?? ''] ?? stepLabel(row.step ?? row.name,'Расписание'));
  return <div className="calendar-pane" role="region" aria-labelledby={props.progress?'progress-title':'calendar-title'}>
    <header><h2 id={props.progress?'progress-title':'calendar-title'}>{props.progress?'Исполнение по опубликованному расписанию':props.spatial?'Карта и орбита':'Расписание'}</h2></header>
    <div className="calendar-controls"><label>{allBranches ? 'Задание проекта' : 'Задание ветви'}<select value={job} onChange={e=>openJob(e.target.value)}>
      <option value="">Выберите задание</option>{job && !runs.some(r=>r.id===job) && <option value={job}>Открытое задание</option>}
      {runs.map(r=><option key={r.id} value={r.id}>{r.title}</option>)}</select></label>
      <button aria-pressed={allBranches} onClick={()=>{
        setAllBranches(!allBranches);
        if(allBranches) {setMode('auto');setLookup(true);setEditing(false);setJob('');}
      }}>Все ветви</button>
      {jobs.hasNextPage && <MenuButton icon={ListPlus} label="Ещё задания" onClick={()=>void jobs.fetchNextPage()}/>}
      {job && state.data?.status==='COMPLETE' &&
        <MenuButton icon={FileChartColumn} label="Открыть результат" onClick={()=>props.openResult(job)}/>}
      {(choices.length>1 || choices.some(row=>row.variant!==undefined)) && <label>Этап расчёта<select aria-label="Этап расчёта"
        value={chosen ? choiceKey(chosen) : ''} onChange={e=>{ setTarget(undefined); setSelection(e.target.value); sessionStorage.setItem(storage+':output',e.target.value); }}>
        {!chosen && <option value="">Выберите вариант L1</option>}
        {choices.map(row=><option key={choiceKey(row)} value={choiceKey(row)} disabled={row.available===false}>
          {choiceTitle(row,choices)}</option>)}</select></label>}
      {outputs.hasNextPage && <MenuButton icon={ListPlus} label="Ещё варианты" onClick={()=>void outputs.fetchNextPage()}/>}
      {chosen && !props.progress && !props.spatial && <button aria-pressed={comparison} onClick={()=>setComparison(!comparison)}>Сравнить планы</button>}
    </div>
    {chosen && comparison && !props.spatial && <section className="plan-comparison" aria-label="Сравнение расписаний">
      <div className="calendar-controls">
        <label>Второй расчёт<select value={otherJob} onChange={event=>{setSecond(event.target.value);setSecondKey(null);}}>
          {alternatives.map(run=><option key={run.id} value={run.id}>{run.title}</option>)}
        </select></label>
        {comparisonPlan && <label>Второй этап<select value={choiceKey(comparisonPlan)} onChange={event=>setSecondKey(event.target.value)}>
          {usable.map(row=><option key={choiceKey(row)} value={choiceKey(row)}>{choiceTitle(row,otherChoices)}</option>)}
        </select></label>}
        {publications.hasNextPage && <button onClick={()=>void publications.fetchNextPage()}>Ещё планы</button>}
      </div>
      {publications.error?<p role="alert">{String(publications.error)}</p>
        :comparisonPlan?<PlanDifference key={compareUrl} url={compareUrl}/>
        :<p>{publications.isFetching?'Загрузка планов…':'Выберите другой завершённый расчёт или этап с расписанием.'}</p>}
    </section>}
    {chosen?.objectives && <p>Исходный вариант L1 — {Object.entries(chosen.objectives).map(([k,v])=>readableName(k,'Оценка')+' '+v.toLocaleString('ru-RU',{maximumSignificantDigits:7})+' '+(chosen.units?.[k] ?? '')).join(', ')}</p>}
    {automatic && latest.error && <p role="alert">{String(latest.error)}</p>}
    {job && state.data && state.data.status!=='COMPLETE' && <p role="status">{state.data.status}</p>}
    {state.data?.error != null && <pre role="alert">{shownJson(state.data.error)}</pre>}
    {(jobs.error || state.error || outputs.error) && <p role="alert">{String(jobs.error ?? state.error ?? outputs.error)}</p>}
    {outputs.data && !choices.length && <p>В этом результате нет отдельного расписания.</p>}
    {exact&&outputs.data&&!chosen&&!outputs.hasNextPage&&<p role="alert">{diagnosticText('2687_UI_MCP_SCHEDULE_UNAVAILABLE: Указанный в ссылке этап или вариант недоступен.')}</p>}
    {props.progress && !job && !jobs.isFetching && !latest.isFetching && <p>Выберите завершённый расчёт с расписанием.</p>}
    {props.progress && chosen && !state.error && !outputs.error &&
      <ObservationReport key={job+':'+choiceKey(chosen)} url={root+'/jobs/'+job+'/calendar/catalogue?'+
        new URLSearchParams({...(chosen.step?{step:chosen.step}:{}),...(chosen.variant?{variant:chosen.variant}:{})})}/>}
    {!props.progress && chosen && !state.error && !outputs.error && <Editor key={job+':'+choiceKey(chosen)} props={props} job={job} step={chosen.step} variant={chosen.variant} onJob={openJob} onEditing={setEditing} />}
    {!props.progress && !props.spatial && outputs.data?.pages[0]?.benchmark_steps?.map(step=><BenchmarkResult key={job+':'+step} jobUrl={root+'/jobs/'+job} step={step}/>)}
  </div>;
}
