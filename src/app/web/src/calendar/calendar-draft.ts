import {diagnosticText} from '../../../ide_extension/presentation.cjs';
import type { CalendarAction, Interval } from './calendar-figure.tsx';

type Block = {block_name:string; block_hash:string};
type Insert = Block | {goal_id:string};
export type Member = Interval & {kind:string; resources:string[]; target_id:string|null};
export type Slot = {duration_s:number; resources:string[]; windows:number[][]} & (
  {goal_id:string; kind:string; target_id:string|null; repeat:boolean} |
  (Block & {kind:'block'; members:Member[]}));
type Change = { action_id:string; patch:Interval & { locked?:true }; insert?:Insert };
export type Patch = Change['patch'] & Pick<Change,'insert'>;

export function selectedAction<T extends Pick<CalendarAction,'id'|'locked'>>(actions:T[], selected:string):T|undefined {
  return actions.find(a=>a.id===selected) ?? actions.find(a=>!a.locked) ?? actions[0];
}

export function repairScopes(plan:{local_window:boolean; global_repair?:boolean; program_source?:string}, block?:string|null) {
  const modes = plan.local_window ? (block ? ['window','suffix'] : ['local','window','suffix']) : [];
  if (plan.global_repair !== false && (plan.local_window || !plan.program_source)) modes.push('global');
  return modes;
}

export function slotKey(slot: Insert) {
  if ('block_name' in slot) return 'block:' + slot.block_name;
  return /^(block|goal):/.test(slot.goal_id) ? 'goal:' + slot.goal_id : slot.goal_id;
}

export function changesOf(edits: Record<string,Patch>): Change[] {
  return Object.entries(edits).map(([action_id,{insert,...patch}]) =>
    insert ? {action_id,insert,patch} : {action_id,patch});
}

export function editsOf(changes: Change[]): Record<string,Patch> {
  return Object.fromEntries(changes.map(({action_id,patch,insert}) =>
    [action_id,insert ? {...patch,insert} : patch]));
}

export function nextSlotId(used: string[], edits: Record<string,Patch>) {
  const taken = new Set([...used, ...Object.keys(edits)]);
  let number = 1;
  while (taken.has('slot-' + number)) number++;
  return 'slot-' + number;
}

export function insertions(edits: Record<string,Patch>, slots: Slot[]): CalendarAction[] {
  const templates = new Map(slots.map(s => [slotKey(s), s]));
  const added: CalendarAction[] = [];
  for (const [id, {insert,start_s,duration_s}] of Object.entries(edits)) {
    if (!insert) continue;
    const slot = templates.get(slotKey(insert));
    if (!slot) continue;
    const action = {id,start_s,duration_s,start_utc:'',locked:false,
      resources:slot.resources, windows:slot.windows, kind:slot.kind};
    if ('block_name' in slot) {
      if ('block_hash' in insert && slot.block_hash === insert.block_hash && slot.duration_s === duration_s)
        added.push({...action,goal:id,block_id:id,target:slot.block_name,members:slot.members});
    } else added.push({...action,goal:slot.repeat ? id : slot.goal_id, target:slot.target_id});
  }
  return added;
}

type Axis = { _offset?:number; _length?:number; range?:number[] };
type Bar = { y:number; start:number; duration:number };
export function slotTime(plot: Record<string,Axis>, x:number, y:number, step:number, bars:Bar[], density=false) {
  function value(axis:Axis, pixel:number, vertical=false) {
    if (!axis?.range || !axis._length || axis._offset == null) return null;
    const position = (pixel - axis._offset) / axis._length;
    const fraction = vertical ? 1 - position : position;
    return fraction < 0 || fraction > 1 ? null : axis.range[0] + fraction * (axis.range[1] - axis.range[0]);
  }
  const time = value(plot.xaxis, x), lane = value(plot.yaxis, y, true);
  if (time == null || lane == null || density && lane < .5 || bars.some(bar => Math.abs(bar.y - lane) <= .21 &&
      bar.start <= time && time < bar.start + bar.duration)) return null;
  return Number((Math.round(time/step)*step).toPrecision(14));
}

export function followCalendar(mode:'manual'|'auto', editing:boolean) {
  return mode==='auto' && !editing;
}

type OutputPage = {outputs:{available?:boolean}[]; next_offset:number|null};

/** Runs arrive in reverse publication order. A successful job may only contain reports. */
export async function latestCalendar(
  runs: {id:string; status:string}[],
  read: (id:string,offset:number) => Promise<OutputPage>,
  signal?:AbortSignal
) {
  for (const run of runs) {
    if (run.status !== 'COMPLETE') continue;
    let offset:number|null = 0;
    while (offset !== null) {
      signal?.throwIfAborted();
      const page:OutputPage|null = await read(run.id,offset).catch(error=>{
        if (error?.status===404 || error?.status===410) return null;
        throw error;
      });
      if (!page) break;
      if (page.outputs.some(row=>row.available !== false)) return run.id;
      offset = page.next_offset;
    }
  }
  return null;
}

/** Strip formatting before the existing upload limit. Never round-trip numbers through JS Number. */
export async function scheduleUpload(file:Blob) {
  const maxBytes=4*1024**2;
  const compact=new Uint8Array(Math.min(file.size,maxBytes));
  let length=0, quoted=false, escaped=false, gap=false;
  for (let offset=0; offset<file.size; offset+=65536) {
    const bytes=new Uint8Array(await file.slice(offset,offset+65536).arrayBuffer());
    for (const byte of bytes) {
      if (!quoted && (byte===32 || byte===9 || byte===10 || byte===13)) {
        gap=true;
        continue;
      }
      // Whitespace inside a broken number must not turn it into a valid number.
      if (gap && length && !'[{,:'.includes(String.fromCharCode(compact[length-1]))
          && !']},:'.includes(String.fromCharCode(byte))) throw Error(diagnosticText('2148_UI_SCHEDULE_JSON_SEPARATORS: Проверьте разделители в JSON расписания.'));
      gap=false;
      if (escaped) escaped=false;
      else if (quoted && byte===92) escaped=true;
      else if (byte===34) quoted=!quoted;
      if (length>=maxBytes) throw Error(diagnosticText('2149_UI_SCHEDULE_JSON_SIZE: Выберите расписание JSON до 4 МиБ без отступов.'));
      compact[length++]=byte;
    }
  }
  return new TextDecoder('utf-8',{fatal:true}).decode(compact.subarray(0,length));
}

export function startScale(group:{start_s:number;points:{start_s:number}[]}[]) {
  const values=group.flatMap(row=>[row.start_s,...row.points.map(point=>point.start_s)]);
  const left=Math.min(...values), right=Math.max(...values);
  return {left,right,percent:(time:number)=>left===right?50:100*(time-left)/(right-left)};
}
