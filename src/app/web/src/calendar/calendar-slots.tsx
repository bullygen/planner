import { useState } from 'react';
import { distinctTitles, readableName } from '../presentation.ts';
import { activityStyle } from './calendar-lanes.ts';
import type { Patch, Slot } from './calendar-draft.ts';

type Props = {
  slots: Slot[]; labels: Record<string,string>; quantum: number; horizon: number;
  start: string | null; setStart: (value:string) => void; add: (value:Patch) => void;
};

function slotTitle(slot:Slot) {
  const kind = slot.kind === 'science_scan' ? 'Наблюдение' : activityStyle(slot.kind).label;
  return [kind, readableName(slot.target_id,''), readableName(slot.goal_id,'Заявка')].filter(Boolean).join(', ');
}

export default function SlotForm({slots,labels,quantum,horizon,start,setStart,add}:Props) {
  const [goal, setGoal] = useState('');
  const [duration, setDuration] = useState<string|null>(null);
  const slot = slots.find(s => s.goal_id === goal) ?? slots[0];
  if (!slot) return <p>Нет доступных слотов. Выберите другое расписание или измените время существующего действия.</p>;
  const times = slot.windows.length ? slot.windows : [[0,horizon]];
  const begin = start ?? String(times[0][0]);
  const length = duration ?? String(slot.duration_s);
  const targets = distinctTitles(slots.map(s => ({id:s.goal_id,title:slotTitle(s)})), 'Заявка');
  return <form onSubmit={event => {
    event.preventDefault();
    add({ insert:{goal_id:slot.goal_id}, start_s:Number(begin), duration_s:Number(length) });
  }}>
    <div className="calendar-controls">
      <label>Вид слота и цель<select value={slot.goal_id} onChange={event => {
        setGoal(event.target.value); setDuration(null);
      }}>{targets.map(({id,title}) => <option key={id} value={id}>{title}</option>)}</select></label>
      <label>Начало слота, с<input type="number" required min={0} max={horizon} step={quantum}
        value={begin} onChange={event=>setStart(event.target.value)}/></label>
      <label>Длительность слота, с<input type="number" required min={0} max={horizon} step="any"
        value={length} onChange={event=>setDuration(event.target.value)}/></label>
      <button disabled={Number(length)<=0}>Вставить в черновик</button>
    </div>
    <p>{slot.repeat ? 'Повторное наблюдение' : 'Свободная цель'}.
      {' Участники — '+(slot.resources.map(id=>readableName(labels[id] ?? id,'Участник')).join(', ') || 'не указаны')}.
      {' Допустимое время — '+times.map(([a,b])=>a+'–'+b+' с').join(', ')}.</p>
  </form>;
}
