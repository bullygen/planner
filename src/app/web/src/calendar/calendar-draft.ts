import type { CalendarAction, Interval } from './calendar-figure.tsx';

export type Slot = { goal_id:string; kind:string; target_id:string|null; resources:string[];
  duration_s:number; windows:number[][]; repeat:boolean };
type Change = { action_id:string; patch:Interval & { locked?:true }; insert?:{goal_id:string} };
export type Patch = Change['patch'] & Pick<Change,'insert'>;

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
  const templates = new Map(slots.map(s => [s.goal_id, s]));
  const added: CalendarAction[] = [];
  for (const [id, {insert,start_s,duration_s}] of Object.entries(edits)) {
    const slot = insert && templates.get(insert.goal_id);
    if (slot) added.push({id,start_s,duration_s,start_utc:'',locked:false,
      goal:slot.repeat ? id : slot.goal_id, kind:slot.kind, target:slot.target_id,
      resources:slot.resources, windows:slot.windows});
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
