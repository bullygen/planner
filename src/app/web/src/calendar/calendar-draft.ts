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
